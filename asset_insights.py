"""Daily wallet observations. Keep the old high-frequency sampling window intact."""
from datetime import datetime, timezone
import hashlib
import json
import math
import time

import report
import secret_items
import v5_state as vs
from vault import require_device
from vault_data import PublicFields


def authenticated(state, auth):
    device = state['devices'][require_device(state, auth)]
    until = device.get('until')
    vs.require(until is None or until > time.time(), 401)
    vs.upgrade(state)
    return device


def seconds(at):
    try:
        return int(datetime.fromisoformat(at.replace('Z', '+00:00')).timestamp())
    except (AttributeError, ValueError, OverflowError, OSError):
        return None


def day(t):
    return datetime.fromtimestamp(t).date().toordinal()


def number(n):
    return type(n) in (int, float) and -1e100 < n < 1e100


def observe(points, t, wallet):
    # Last reading, value, usage counter, observed spend.
    value, used = wallet.get('remaining'), wallet.get('used')
    if not t or not number(value):
        return
    used = used if number(used) else None
    cost, trace = None, []
    if points:
        last = points[-1]
        prev, amount, meter, spent = last[:4]
        if prev > t or (prev == t and (amount, meter) == (value, used)):
            return
        if day(t) - day(prev) <= 1:
            cost = used - meter if meter is not None and used is not None and used >= meter else max(0, amount - value)
        if day(t) == day(prev):
            points.pop()
            cost = (spent or 0) + cost
            # Keep a bounded intra-day trace to merge interleaved readings from sibling keys.
            trace = last[4]
            if trace is not None:
                trace = trace + [last[:3]] if len(trace) < 32 else None
    points.append([t, value, used, cost, trace])


def series(row, q, now, seed=True):
    prev = row['quota_v5']
    binding = [row.get(k) for k in ('key', 'base_url', 'balance_token', 'balance_user',
                                    'balance_mode', 'balance_unit', 'balance_scale')]
    fingerprint = hashlib.sha256(json.dumps(binding, ensure_ascii=True).encode()).hexdigest()
    scope = [q.get('kind'), row.get('quota_method'), q.get('account'), fingerprint, q.get('conversion')]
    old = row.get('asset_days', {})
    if q.get('state') == 'available' and q.get('unit') not in ('USD', 'CNY'):
        return dict(scope=scope, values={})
    if vs.site(row) == 'openrouter.ai' and scope[0] != 'spendable':
        return dict(scope=scope, values={})
    if q.get('state') != 'available' and old and old['scope'][3:4] == [fingerprint]:
        scope = old['scope']
    data = {k: list(v) for k, v in old.get('values', {}).items()} if old.get('scope') == scope else {}
    unit = q.get('unit')
    # Old OpenRouter history describes the key ceiling, not the account wallet.
    if (seed and unit in ('CNY','USD') and scope[0] != 'spendable' and not vs.obsolete(row) and
            q.get('conversion') == prev.get('conversion') and
            (prev.get('unit'), prev.get('kind')) == (unit, scope[0]) and
            (old.get('scope') == scope if old else prev.get('account') == scope[2])):
        points = data.setdefault(unit, [])
        for h in prev.get('history', []):
            when = seconds(h.get('at'))
            if when and (not points or when > points[-1][0]):
                observe(points, when, h)
    if q.get('state') == 'available':
        wallets = report.monetary(q)
        if scope[0] == 'spendable' and not q.get('details'):
            wallets = []
        if unit and not vs.wallets(q):
            data = {u: pts for u, pts in data.items() if u == unit}
        for w in wallets:
            if w.get('unit'):
                observe(data.setdefault(w['unit'], []), seconds(q.get('checked_at')), w)
    values = {u: [p for p in pts[-90:] if 0 <= day(now) - day(p[0]) < 90] for u, pts in data.items()}
    return dict(scope=scope, values={u: pts for u, pts in values.items() if pts})


def capture(row, q, seed=True):
    when = seconds(q.get('checked_at'))
    if when:
        row['asset_days'] = series(row, q, when, seed)


def bound(items):
    # Global point budget across currencies, preferentially evict the oldest dates.
    lines = [pts for row in items.values() for pts in row.get('asset_days', {}).get('values', {}).values()]
    traces = [p for line in lines for p in line if len(p) > 4 and p[4]]
    overflow = sum(len(p[4]) for p in traces) - 12000
    for p in sorted(traces, key=lambda p:p[0]):
        if overflow <= 0:
            break
        overflow -= len(p[4])
        p[4] = None
    excess = sum(map(len, lines)) - 12000
    if excess > 0:
        for _, i in sorted((p[0], i) for i, line in enumerate(lines) for p in line)[:excess]:
            lines[i].pop(0)


def estimate_days(amount, start, end, spent):
    elapsed = (end - start) / 86400
    if amount is None or elapsed < 1 or spent <= 0:
        return None
    estimate = max(0, amount) * elapsed / spent
    return round(estimate, 1) if math.isfinite(estimate) else None


def key_days(q, amount, today):
    # Only /key usage belongs to this key. A changed limit (or a sibling's
    # purchase) says nothing about its consumption. Reject meter resets.
    samples = []
    for h in q['history']:
        t, used = seconds(h.get('at')), h.get('used')
        if t is None or day(t) > today:
            return None
        if today - day(t) > 7:
            continue
        if not number(used) or used < 0:
            return None
        if samples:
            prev, meter = samples[-1]
            if t < prev or day(t)-day(prev) > 1 or used < meter or (t == prev and used != meter):
                return None
        samples.append((t, used))
    if not samples or samples[-1] != (seconds(q.get('checked_at')), q.get('used')):
        return None
    end, used = samples[-1]
    if day(end) != today:
        return None
    # Use the closing sample of the day preceding the seven daily deltas.
    start, initial = next((p for p in reversed(samples) if day(p[0]) == today-7), samples[0])
    return estimate_days(amount, start, end, used-initial)


def describe(unit, self_reported, points, today, *, wallet=None, spendable=None):
    window = [p for p in points if 0 <= today - day(p[0]) < 30]
    week = [p for p in window if today - day(p[0]) < 7]
    chart = dict(currency=unit, self_reported=self_reported,
                 points=[dict(t=p[0], value=p[1]) for p in window],
                 points_7d=[dict(t=p[0], value=p[1]) for p in week])
    if wallet is not None:
        # Keep each key's own chart, never derive a second spend from it.
        return dict(chart, **{k:wallet.get(k) for k in ('spent_today', 'spent_7d', 'days_left')})
    current = week[-1] if week and day(week[-1][0]) == today else None
    cost = current[3] if current else None
    recent = [p[3] for p in week if p[3] is not None]
    spent = round(math.fsum(recent), 10) if recent and all(p[1] is not None for p in week) else None
    conflict = window and window[-1][1] is None
    left = None
    period = week if self_reported else [p for p in window if today - day(p[0]) <= 7]
    if (current and not conflict and today - day(period[0][0]) == len(period) - 1
            and all(p[3] is not None for p in period[1:])):
        amount = current[1] if spendable is None else spendable
        left = estimate_days(amount, period[0][0], current[0], math.fsum(p[3] for p in period[1:]))
    return dict(chart,
                spent_today=round(cost, 10) if cost is not None else None, spent_7d=None if conflict else spent, days_left=left,
                **({'conflict': True} if conflict else {}))


def account_days(sources):
    if len(sources) == 1:
        return {day(p[0]):p for p in sources[0][1]}
    # Replay the union, not a sum or a choice of per-key consumption counters.
    events, incomplete, conflicts, first_values = {}, set(), {}, {}
    for basis, points in sources:
        for p in points:
            if p[4] is None:
                incomplete.add(day(p[0]))
            for t, value, used in (p[4] or []) + [p[:3]]:
                sample = (value, used, basis)
                initial = first_values.setdefault(t, value)
                if t in events and events[t] != sample:
                    incomplete.add(day(t))
                    if initial != value:
                        conflicts[day(t)] = max(t, conflicts.get(day(t), 0))
                    events[t] = None  # no observable ordering at this resolution
                else:
                    events[t] = sample
    merged, previous = [], None
    for t, sample in sorted(events.items()):
        if sample is None:
            continue
        value, used, basis = sample
        if merged and previous != basis:
            incomplete.add(day(t))
        observe(merged, t, dict(remaining=value, used=used))
        previous = basis
    for point in merged:
        if day(point[0]) in incomplete or day(point[0])-1 in incomplete:
            point[3] = None
    result = {day(p[0]):p for p in merged}
    for d, t in conflicts.items():
        if d not in result or result[d][0] <= t:
            result[d] = [t, None, None, None]
    return result


def combined(accounts):
    # Never interpret a missing wallet as zero. One reading per account and day.
    common = set.intersection(*(set(a) for a in accounts.values()))
    conflicts = {d for a in accounts.values() for d,p in a.items() if p[1] is None}
    for d in sorted(common | conflicts):
        if d in conflicts:
            yield [max(a[d][0] for a in accounts.values() if d in a), None, None, None]
            continue
        rows = [a[d] for a in accounts.values()]
        yield [max(r[0] for r in rows), round(math.fsum(r[1] for r in rows), 10), None,
               math.fsum(r[3] for r in rows) if all(r[3] is not None for r in rows) else None]


def before_expiry(points, until):
    if until is None or points[-1][0] < until:
        return points
    valid = []
    for p in points:
        if p[0] < until:
            valid.append(p)
            continue
        # Expiry can cut through a day. Never keep its unfiltered daily delta.
        trace = [sample for sample in p[4] or [] if sample[0] < until]
        if trace:
            valid.append([*trace[-1], None, trace[:-1]])
        break
    return valid


def insights(state, now=None):
    from quota.integration import quota_view, blank
    dead, projected = set(), {}
    now = int(time.time()) if now is None else now
    today = day(now)
    clock = datetime.fromtimestamp(now, timezone.utc)
    entries, groups, balances, sources, pending = {}, {}, {}, {}, {}
    history_only = set()
    limits = {}
    dup = vs.duplicate_groups(state['items'])
    privacy = PublicFields(state['items'].values())
    for row in state['items'].values():
        if not vs.watchable(row) or row.get('directory_entry') or not privacy.safe(row['id']):
            continue
        q = row['quota_v5']
        name, relay = report.vendor(row), report.self_reported(row)
        daily_data = series(row, q, now)
        data = {} if vs.obsolete(row) else daily_data['values']
        primary = q.get('unit') if q.get('unit') in data else next(iter(data), None)
        public = vs.metrics(row)
        projected[row["id"]] = quota_view(row, now)
        view = dict(row, quota=public, quota_view=projected[row["id"]], duplicate_of=dup.get(row['id']),
                    auto_probe=vs.probe_view(row, state.get('ap54_pending') or True))
        status = report.verdict(view, clock)['state']
        if status == "dead":
            dead.add(row["id"])
        accepted = {}
        if privacy.safe(name):
            accepted = report.collect(balances, view, public, name, relay, status, limits=limits, separate=True)
        scope = daily_data['scope']
        until = report.expiry(row, q)
        charts = {}
        pending[row['id']] = (primary, relay, public.get('non_monetary'), charts,
                              accepted if status != 'dead' else {})
        for unit, pts in data.items():
            account = report.account_key(row, dict(q, account=scope[2]), pts[-1][1])
            key = (name, unit, relay, account)
            charts[unit] = (key, pts)
            if not privacy.safe(name) or not privacy.safe(unit):
                continue
            valid = before_expiry(pts, until)
            if valid:
                sources.setdefault(key, []).append((scope[4], valid))
                if status != 'dead' and q.get('state') != 'available':
                    history_only.add(key)

    # Membership is decided by live wallets, not by live samples. Replay once
    # per wallet, including pre-expiry observations from every sibling.
    balances = {k:balances[k] for k in limits}
    available, locked, snapshot, _ = report.official_amounts(balances, limits)
    stats = {}
    for key, (stamp, _, ident) in balances.items():
        name, unit, relay, account = key
        daily = account_days(sources.get(key, []))
        if not (account[0] == "unattributed" and not relay and
                snapshot[name, unit]["ownership"].get("excluded_unattributed")):
            groups.setdefault(key[:3], {})[account] = daily
        points = [daily[d] for d in sorted(daily)]
        if relay and points and points[-1][0] >= stamp:
            latest = points[-1]
            balances[key] = (latest[0], latest[1], ident)
        stats[key] = describe(unit, relay, points, today)

    for ident, (primary, relay, raw, charts, accepted) in pending.items():
        wallets = {u:describe(u, relay, pts, today, wallet=stats.get(key, {}))
                   for u, (key, pts) in charts.items()}
        if not relay:
            q = state['items'][ident]['quota_v5']
            for unit, wallet in wallets.items():
                key = accepted.get(unit)
                credit = balances[key][1] if key in balances else None
                cap = report.key_limit(q, unit)
                if credit is None or cap is None:
                    wallet['days_left'] = None
                elif math.isfinite(cap):
                    wallet['days_left'] = key_days(q, min(max(0, credit), cap), today)
        entry = dict(wallets[primary]) if wallets else describe(None, relay, [], today)
        if len(wallets) > 1:
            entry['wallets'] = list(wallets.values())
        if raw is not None:
            entry['non_monetary'] = raw
        entries[ident] = entry

    router_daily, types = {}, {}
    for ident, row in state["items"].items():
        if not privacy.safe(ident):
            continue
        view = vs.clean(projected.get(ident) or quota_view(row, now), privacy)
        entry = entries.setdefault(ident, {})
        entry["quota_view"] = view
        if ident in dead:
            continue
        if vs.watchable(row) and vs.keyed(row) and not row.get("directory_entry") and privacy.safe(report.vendor(row)):
            counts = types.setdefault(report.vendor(row), dict(paid=0, free=0, unknown=0))
            counts[view["account_type"]["kind"]] += 1
        if vs.site(row) == "openrouter.ai" and vs.keyed(row) and ident in pending:
            daily = view.get("usage_daily")
            if daily is not None and daily >= 0:
                entry.update(spent_today=daily, spent_today_basis="UTC · usage_daily")
            else:
                daily = None
            key = vs.probe_cred(row)
            if key not in router_daily or router_daily[key] is None:
                router_daily[key] = daily
            elif daily is not None and daily != router_daily[key]:
                router_daily[key] = -1
    for r in [*state.get("directory_v7", []), *state.get("secrets", {}).values()]:
        if r.get("id") and privacy.safe(r["id"]):
            entries.setdefault(r["id"], {"quota_view":blank()})
    vendors, costs = [], {}
    router_cost = {}
    if any(v is not None for v in router_daily.values()):
        summed = round(math.fsum(router_daily.values()), 10) if all(v is not None and v >= 0 for v in router_daily.values()) else None
        router_cost = dict(spent_today=summed, spent_today_basis="UTC · usage_daily，按钥匙去重")
    for (name, unit, relay), accounts in groups.items():
        if relay and len(accounts) == 1:
            vendor = stats[name, unit, relay, next(iter(accounts))]
        else:
            amount = None if relay else snapshot[name, unit]['spendable']
            vendor = describe(unit, relay, combined(accounts), today, spendable=amount)
        if not relay:
            current = snapshot[name, unit]
            amount, stamp = current['spendable'], current['stamp']
            vendor = dict(vendor, **current["ownership"], spendable=amount, official_locked=current['official_locked'],
                          account_points=vendor['points'], account_points_7d=vendor['points_7d'])
            # A cap can change without any account movement. Do not splice a
            # current key-limited or asynchronous snapshot onto a credit curve.
            point = dict(t=stamp, value=amount)
            if name == 'OpenRouter' or not vendor['points'] or vendor['points'][-1] != point:
                vendor['points'] = [point] if stamp else []
                vendor['points_7d'] = [point] if stamp and 0 <= today-day(stamp) < 7 else []
            if amount is None:
                vendor.update(conflict=True, spent_today=None, spent_7d=None, days_left=None)
            if name == "OpenRouter" and unit == "USD":
                vendor.update(router_cost)
            costs.setdefault(unit, []).append(vendor['spent_today'])
        vendors.append(dict(name=name, **vendor))
    # Preserve old charts after transient query failures, not current totals.
    archived = {}
    for key in sources:
        if key in history_only and key[:3] not in groups:
            archived.setdefault(key[:3], {})[key[3]] = account_days(sources[key])
    for (name, unit, relay), accounts in archived.items():
        vendor = describe(unit, relay, combined(accounts), today, wallet={})
        if not relay:
            vendor.update(spendable=None, official_locked=None, account_points=vendor['points'],
                          account_points_7d=vendor['points_7d'])
        vendors.append(dict(name=name, **vendor))
    # A denied /credits does not invalidate a successful /key read.
    if router_cost and ("OpenRouter", "USD", False) not in groups:
        vendor = next((v for v in vendors if v["name"] == "OpenRouter" and v["currency"] == "USD"), None)
        if vendor is None:
            vendor = dict(describe("USD", False, [], today), name="OpenRouter", spendable=None, official_locked=None,
                          account_points=[], account_points_7d=[])
            vendors.append(vendor)
        vendor.update(router_cost)
        costs.setdefault("USD", []).append(router_cost["spent_today"])
    spent = {unit:round(math.fsum(values), 10) if all(number(v) for v in values) else None
             for unit, values in costs.items()}
    totals = dict(official_balance=available, official_locked=locked, self_reported_balance=report.sums(balances, True),
                  official_spent_today=spent)
    if None in available.values() or None in totals['self_reported_balance'].values():
        totals['conflict'] = True
    for vendor in vendors:
        vendor["account_types"] = types.get(vendor["name"], dict(paid=0, free=0, unknown=0))
    return dict(days=30, account_types=types, entries=entries, vendors=vendors, totals=totals)


def organize(state):
    items = state['items']
    privacy, dup = PublicFields(items.values()), vs.duplicate_groups(items)
    cc = {k: dict(item_id=None) for k in ('claude', 'codex')}
    views = [vs.item_view(r, cc, privacy, dup, True) for r in items.values() if privacy.safe(r['id'])]
    views.extend(secret_items.restricted(x) for x in secret_items.views(state, privacy))
    rows, summary = report.annotate(views)
    groups = {v['name']: dict(name=v['name'], total=v['total'], alive=v['counts']['good'],
              counts=v['counts'], account_types=v['account_types'], wallets=[], suggestions=[]) for v in summary['vendors']}
    for x in rows:
        v = x['view']
        advice = '复核重复' if v['copy'] else {'arrears': '核对充值', 'dead': '复核后可归档'}.get(v['state'])
        if advice:
            groups[v['vendor']]['suggestions'].append(dict(id=x['id'], action=advice))
    for wallet in insights(state)['vendors']:
        group = groups.get(wallet.pop('name'))
        if group:
            points = wallet.pop('points')
            wallet.pop('points_7d')
            wallet.pop('account_points', None)
            wallet.pop('account_points_7d', None)
            left = wallet['days_left']
            if points and points[-1]['value'] is not None and (points[-1]['value'] <= 0 or (left is not None and left < 7)):
                group['suggestions'].append(dict(currency=wallet['currency'], action='核对余额和充值需求'))
            group['wallets'].append(dict(wallet, last_observed=points[-1] if points else None))
    return dict(total=summary['total'], vendors=list(groups.values()))

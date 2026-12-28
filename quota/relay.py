"""Normalize relay wire shapes, not identities. No credentials or raw server text in results."""
from v5_checks import TOKEN, BILL, DASH, USAGE, DASH_USAGE, SUB, SELF, rows
from v5_checks import moment
from datetime import datetime, timezone
from . import bucket, decide, num, obj, text


def ok(d):
    return d and not d.get("error") and d.get("success") is not False and str(d.get("code")) in ("None", "True", "0", "200")


def units(panel):
    # Already parsed by v5_checks.panel_units; unknown scale means raw points, never dollars.
    info = obj(panel)
    per, rate = num(info.get("per")), num(info.get("rate"))
    unit = info.get("unit")
    if unit in ("USD", "CNY") and per and per > 0 and rate and rate > 0:
        return unit, rate / per
    return "站点额度", 1


def parse(path, reply, *, usage=None, panel=None, bound_user=None, token_stats=None, now=None):
    d = obj(reply)
    unknown = dict(decide(relay=True), family="未知")
    if not ok(d):
        return unknown
    info = obj(d.get("data"))
    unit, scale = units(panel)
    limits = []

    clock = moment(now) if now is not None else datetime.now(timezone.utc).isoformat(timespec="seconds")
    if path in (TOKEN, SUB):
        expiry = (info if path == TOKEN else d).get("expires_at")
        if (expiry not in (None, 0, -1) and (not clock or not moment(expiry) or moment(expiry) <= clock)
                or d.get("status") in ("expired", "disabled")):
            return unknown

    def points(label, left, used, expires=None):
        value, spent = num(left), num(used)
        return bucket(label, unit, value * scale if value is not None else None,
                      used=spent * scale if spent is not None else None, expires=expires)

    if path == TOKEN and info.get("object") == "token_usage":
        family = "new-api 兼容"
        expiry = info.get("expires_at")
        if info.get("unlimited_quota") is False:
            limits.append(points("钥匙", info.get("total_available"), info.get("total_used"),
                                 None if expiry in (0, -1) else expiry))
        elif info.get("unlimited_quota") is not True:
            return unknown
        wallet = obj(info.get("user_quota"))
        if info.get("user_quota") is not None:
            limits.append(points("账户", wallet.get("total_available", info["user_quota"]), wallet.get("total_used")))
    elif path in (SELF, "/api/v1/auth/me", "/api/v1/user/profile"):
        if (path == SELF and d.get("success") is not True) or not bound_user or str(info.get("id")) != str(bound_user):
            return unknown
        if path == SELF:
            family = "one/new 账户"
            limits.append(points("账户", info.get("quota"), info.get("used_quota")))
        else:
            family = "sub2api 账户"
            limits.append(bucket("账户", "USD", info.get("balance")))
    elif path in (BILL, DASH) and ok(obj(usage)):
        family = "one-api 兼容"
        cap, cents = num(d.get("hard_limit_usd")), num(usage.get("total_usage"))
        if cap is None or cents is None or cap < 0 or cents < 0 or cap >= 100000000:
            return unknown
        label = "钥匙" if token_stats is True else "账户" if token_stats is False else "范围未确认"
        # Dashboard values are already scaled by the server. Do not reapply quota_per_unit.
        limits.append(bucket(label, unit if unit != "站点额度" else "站点单位", cap - cents / 100,
                             total=cap, used=cents / 100))
    elif path == SUB and d.get("mode") in ("quota_limited", "unrestricted") and d.get("isValid") is True:
        family = "sub2api 兼容"
        q = obj(d.get("quota"))
        if d.get("mode") == "quota_limited":
            if q and q.get("unit", d.get("unit")) != "USD":
                return unknown
            if q:
                limits.append(bucket("钥匙", "USD", q.get("remaining"), used=q.get("used"), total=q.get("limit"),
                                     expires=d.get("expires_at")))
            for r in rows(d.get("rate_limits")):
                window = r.get("window")
                if window in ("5h", "1d", "7d"):
                    limits.append(bucket(window, "USD", r.get("remaining"), used=r.get("used"),
                                         total=r.get("limit"), reset=r.get("reset_at")))
        elif d.get("unit") == "USD":
            sub = obj(d.get("subscription"))
            if sub:
                for key in ("daily", "weekly", "monthly"):
                    cap, used = num(sub.get(key + "_limit_usd")), num(sub.get(key + "_usage_usd"))
                    if cap is not None and cap > 0 and used is not None and used >= 0:
                        limits.append(bucket(key, "USD", cap - used, total=cap, used=used, expires=sub.get("expires_at")))
            else:
                limits.append(bucket("账户", "USD", d.get("balance")))
    else:
        return unknown
    out = dict(decide(*limits, relay=True, now=now), family=family)
    if path == TOKEN:
        out["unlimited"] = info["unlimited_quota"]
    return out


def read(call, path, *, approved_relay=False, now=None):
    """One chosen family per tick. Never try a model key as a panel login."""
    from .strategy import strategy
    row = call.row
    if (strategy(row, approved_relay=approved_relay)["provider"] != "relay" or path not in (TOKEN, BILL, DASH, SUB, SELF)
            or bool(row.get("balance_token")) != (path == SELF) or (path == SELF and not row.get("balance_user"))):
        raise PermissionError("未绑定中转站或读取方式")
    doc = call(path)
    usage = None
    if path in (BILL, DASH) and ok(obj(doc)) and not call.limited and not call.problem:
        usage = call(USAGE if path == BILL else DASH_USAGE)
    panel = obj(row.get("panel"))
    clock = moment(now) if now is not None else datetime.now(timezone.utc).isoformat()
    if not clock or panel.get("day") != clock[:10]:
        panel = None
    return parse(path, doc, usage=usage, panel=panel, bound_user=row.get("balance_user"), now=now)


def compare(before, after, trial, tariff, *, isolated=False, settled=False):
    """Compare one ordinary uncached token charge. Only compare the same counter, not two minima."""
    a, b, sample, price = map(obj, (before, after, trial, tariff))
    unknown = dict(label="没核实", ratio=None, reason="需独占、结算完成、同一计数器、同币种公开价和完整用量")
    if (isolated is not True or settled is not True or sample.get("ok") is not True or
            not all(a.get(k) and a[k] == b.get(k) for k in ("binding", "counter", "unit", "period")) or
            a["unit"] not in ("CNY", "USD") or a["unit"] != price.get("unit") or
            not price.get("model") or price["model"] != sample.get("model") or not price.get("source") or
            price.get("plain_tokens") is not True):
        return unknown
    old, new = num(a.get("remaining")), num(b.get("remaining"))
    expected, resolution = num(price.get("multiplier")), num(price.get("resolution"))
    if None in (old, new, expected, resolution) or expected <= 0 or resolution < 0 or old - new <= resolution:
        return unknown
    cost = 0
    for side in ("input", "output"):
        tokens, rate = num(sample.get(side + "_tokens")), num(price.get(side + "_per_million"))
        if tokens is None or tokens < 0 or tokens != int(tokens) or rate is None or rate < 0:
            return unknown
        cost += tokens * rate / 1000000
    if cost <= 0 or cost * expected <= resolution:
        return unknown
    delta = old - new
    unusual = abs(delta - cost * expected) > resolution + cost * expected / 10
    return dict(label="没核实", ratio=text(delta / cost), observed=text(delta), public_cost=text(cost),
                expected=text(expected), unusual=unusual, reason="偏离约定倍率" if unusual else "本次与约定相符")


def reconcile(service, auth, ident, model, read_counter, tariff, *, confirm_paid=False,
              approved_relay=False, scheduled=False, isolated=False):
    """Trusted local callback checks live row binding on both reads. No automatic retry."""
    import model_lab
    if (confirm_paid is not True or scheduled is not False or approved_relay is not True or isolated is not True):
        raise PermissionError("需手动确认单次独占对账")
    first = obj(read_counter(ident))
    if (not first.get("binding") or not first.get("counter") or not first.get("period") or
            first.get("unit") not in ("CNY", "USD") or first.get("unit") != obj(tariff).get("unit") or
            num(first.get("remaining")) is None or not model or model != tariff.get("model") or
            num(first["remaining"]) <= 0 or not tariff.get("source") or tariff.get("plain_tokens") is not True or
            any(num(tariff.get(k)) is None or num(tariff[k]) < 0
                for k in ("resolution", "input_per_million", "output_per_million", "multiplier")) or
            not num(tariff["multiplier"]) or not (num(tariff["input_per_million"]) or num(tariff["output_per_million"]))):
        raise ValueError("缺少可比读数或公开价格")
    from types import SimpleNamespace
    import v5_state as vs
    from .strategy import strategy

    def checked_load(fd):
        vid, state = service.store.load(fd)
        row = state["items"].get(ident)
        if (strategy(row, approved_relay=True)["provider"] != "relay" or
                vs.probe_ticket(row) + ":" + vs.protocol(row) != first["binding"]):
            raise PermissionError("中转绑定失效")
        return vid, state

    store = SimpleNamespace(locked=service.store.locked, load=checked_load, save=service.store.save)
    guarded = SimpleNamespace(store=store, online=service.online, local_only=service.local_only,
                              lanes=service.lanes, send=service.send)
    with store.locked() as fd:
        _, state = checked_load(fd)
        version = vs.quota_version(state["items"][ident])
    sample = model_lab.handle(guarded, auth, ident, dict(what="availability", model=model, confirm_paid=True, version=version))
    last = obj(read_counter(ident))
    return compare(first, last, sample, tariff, isolated=True, settled=last.get("settled"))

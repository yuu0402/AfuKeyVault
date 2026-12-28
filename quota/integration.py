"""Public projections. No credentials, account IDs, URLs or upstream response bodies."""
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import time

import v5_checks as checks
import v5_state as vs
from . import estimate, num, obj, official, relay, strategy

FAMILIES = {"new": "new-api 兼容", "self": "one-api / new-api 用户接口",
            "bill": "one-api 兼容", "dashboard": "Dashboard 兼容", "sub": "sub2api 兼容"}


def balance_only(row):
    return vs.official(vs.site(row)) in ("router", "deepseek", "moonshot", "glm", "minimax")


def amount(raw):
    n = num(raw)
    return float(n) if n is not None else None


def part(name, data, **extra):
    return dict(dict(name=name, unit=data.get("unit"), reset_at=checks.moment(data.get("reset_at")),
                     expires_at=checks.moment(data.get("expires_at")),
                     **{k: amount(data.get(k)) for k in ("remaining", "used", "total")}), **extra)


def blank():
    return dict(version=None, grade="C", headline="没有可核实的用量来源", spendable=None, bound_by=None,
                account_type=dict(kind="unknown", label="账号类型未知", basis="没有可靠的档位信息", free_daily=None),
                parts=[], needs=None, estimated=False, checked_at=None, warnings=[], models=[])


def catalog(row, models):
    vs.bind_quota(row)
    signals = row.setdefault("quota_signals", {})
    import hashlib
    if len(models) > 512:
        return
    ids = sorted({hashlib.sha256(m.encode()).hexdigest()[:16] for m in models})
    previous = signals.get("catalog")
    if previous is None and obj(row.get("models_status")).get("state") == "available":
        previous = [hashlib.sha256(m.encode()).hexdigest()[:16] for m in row.get("models", [])]
    alerts = strategy.warnings(previous=previous, current=ids, both_complete=True)
    signals.update(catalog=ids, dropped=bool(alerts), count=len(ids), prior=len(previous) if previous is not None else None)


def models_view(row, bill, personal):
    trials = row.get("quota_trials", [])
    latest = {t["model"]: t for t in trials if t["what"] == "availability"}
    streams = {t["model"]: t for t in trials if t["what"] == "stream"}
    fps = {p["model"]: p for p in row.get("fingerprints", []) if p.get("engine")} if personal else {}
    steady = {p["name"]: p for p in obj(row.get("stability")).get("models", [])} if personal else {}
    listed = set(row.get("models", []))
    complete = obj(row.get("models_status")).get("state") == "available"
    exported = {m["model"]: m for m in bill.get("models", [])}
    result = []
    for model in sorted(listed | latest.keys() | exported.keys() | streams.keys() | steady.keys() | fps.keys()):
        t, exported_row = latest.get(model, {}), exported.get(model, {})
        data = strategy.model_state(listed=True if model in listed else False if complete else None,
                                    enabled=exported_row.get("enabled"), free_tokens=exported_row.get("free_tokens"), trial=t)
        data.update(free_tokens=exported_row.get("free_tokens"), model=model, checked_at=t.get("at"), cause=t.get("cause"), free_checked_at=bill.get("checked_at") if exported_row else None)
        if personal:
            data.update(first_ms=streams.get(model, {}).get("first_ms"),
                        fingerprint=strategy.fingerprint(fps[model]) if model in fps else None,
                        stability=strategy.stability(steady[model]) if model in steady else None)
        result.append(data)
    return result


def router_type(info, parts, current, clock, out):
    tier = info.get("is_free_tier")
    bought = amount(info.get("total_credits", parts[0]["total"]))
    account = out["account_type"]
    if type(tier) is bool and bought is not None and tier == bool(bought):
        account.update(label="账号类型没确认", basis="is_free_tier 与累计充值矛盾，没确认")
        out["warnings"].append(account["basis"])
        out["unconfirmed"] = True
    elif type(tier) is bool:
        account.update(kind="free" if tier else "paid", basis="is_free_tier=" + str(tier).lower())
    elif bought is not None and bought >= 0:
        account.update(kind="paid" if bought else "free", basis="total_credits={:g}".format(bought))
    if account["kind"] != "unknown":
        account["label"] = "免费账号（未充值）" if account["kind"] == "free" else "付费账号（充过值）"
    daily = parts[3]
    if current and any(daily[k] is not None for k in ("total", "remaining")):
        reset = (datetime.fromisoformat(clock).date() + timedelta(days=1)).isoformat() + "T00:00:00+00:00"
        daily["reset_at"] = reset
        account["free_daily"] = dict(limit=daily["total"], left=daily["remaining"], resets_at=reset)
        out["warnings"].append("免费次数按 UTC 换日，同账户共用，不要按钥匙相加")


def router_label(out):
    account = out["account_type"]
    wallet = out["parts"][0]["remaining"]
    state = "unknown"
    if wallet is not None and wallet < 0:
        out["warnings"].append("账户为负，免费模型也可能被拒（402）")
    if out.get("unconfirmed"):
        out["headline"] = "额度没确认，请刷新"
    elif account["kind"] == "free":
        state = "free_only"
        out["headline"] = "免费账号，只有免费模型"
    elif account["kind"] == "paid" and out["spendable"] and not out["estimated"]:
        if wallet is not None and wallet <= 0:
            state = "paid_empty"
            out["headline"] = "付费过，账户已透支，免费模型也可能被拒" if wallet < 0 else "付费过，余额为零，只能尝试免费模型"
        elif out["bound_by"] != "账户余额":
            state = "paid_limited"
            out["headline"] = "付费账户还有钱，但受" + out["bound_by"] + "限制，这把可花 {:g} USD".format(out["spendable"]["value"])
        else:
            state = "paid_funded"
            out["headline"] = "付费账号，可选付费和免费模型，" + out["headline"]
    out["access_state"] = state


def router_parts(q, bill, out, clock, local):
    info = obj(q.get("router_info"))
    details = {d["name"]: d for d in q.get("details", [])}
    account = details.get("账户里剩的充值")
    if not account and bill and info:
        account = dict(unit="USD", remaining=bill["value"])
        out["warnings"].append("账户来自手工导入，与钥匙读数可能不同步")
    key = details.get("这把 Key 的上限还剩", {})
    budget = next((p for p in info.get("constraints", []) if p["name"] == "有效预算"), {})
    daily = info.get("free_daily_utc") or details.get("今天免费模型还能用", {})
    current = (checks.moment(q.get("checked_at")) or "")[:10] == clock[:10]
    out.update(is_free_tier=info.get("is_free_tier"), usage_daily=amount(info.get("usage_daily")) if current else None,
               day_basis="UTC", include_byok_in_limit=info.get("include_byok_in_limit"))
    parts = [part("账户余额", account or {}, unit="USD"),
             part("钥匙上限", key, unit="USD", used=amount(info.get("usage")), unlimited=info.get("unlimited"),
                  reset_cycle=info.get("limit_reset"), expires_at=info.get("expires_at")),
             part("生效预算", budget, unit="USD", scope=info.get("budget_scope")),
             part("免费模型每日次数", daily if current else {}, unit="次", total=amount(daily.get("limit", daily.get("total"))), day_basis="UTC")]
    out["parts"] = parts
    router_type(info, parts, current, clock, out)
    if out["account_type"]["kind"] == "free" and any(
            (amount(source.get("value")) or 0) > 0 for source in (bill, local)):
        basis = "免费档与正额账单或充值记录矛盾，没确认"
        out["account_type"].update(kind="unknown", label="账号类型没确认", basis=basis)
        out["warnings"].append(basis)
        out["unconfirmed"] = True
    # Validate persisted details too: older snapshots have no parser flags.
    cap = parts[1]
    totals = [v for v in (cap["total"], amount(info.get("limit"))) if v is not None]
    left = [v for v in (cap["remaining"], amount(info.get("limit_remaining"))) if v is not None]
    if totals:
        cap["total"] = min(totals)
    if info.get("bad_limit") or totals and (not left or min(totals) < 0 or max(left) > min(totals)):
        cap["remaining"] = None
        out["unconfirmed"] = True
        out["warnings"].append("钥匙上限读数矛盾或不完整，没确认")
    elif left:
        cap["remaining"] = max(0, min(left))
    if not q.get("account"):
        out["warnings"].append("归属未确认，可能同一账户，不能逐把相加")
    if info.get("limit_reset") == "daily" and not current:
        parts[1]["remaining"] = None
        out["unconfirmed"] = True
        out["warnings"].append("UTC 日上限已重置，待查")
    if (info.get("bad_budget") or info.get("bad_expiry") or
            budget and not official.valid_budget(budget.get("remaining"), budget.get("total"), budget.get("used"))):
        parts[2]["remaining"] = None
        out["unconfirmed"] = True
        out["warnings"].append("预算或有效期无效，没确认")
    if out.get("unconfirmed"):
        out["invalid_router_reading"] = True
        return None, None
    if not account:
        return None, official.NEEDS["router"]
    if info and (info.get("unlimited") is None or info.get("bad_budget") or info.get("bad_expiry")):
        return None, None
    if not info:
        if q.get("state") != "available":
            return None, None
        legacy = part("钥匙或预算" if q.get("limited_by") == "key" else "账户余额", q)
        if legacy["remaining"] is None:
            return None, None
        return min((p for p in (legacy, *parts[:3]) if p["remaining"] is not None), key=lambda p:p["remaining"]), None
    return min((p for p in parts[:3] if p["remaining"] is not None), key=lambda p:p["remaining"]), None


def at_snapshot(view, now):
    # An already projected snapshot may cross a reset before the report is built.
    if not view or view.get("day_basis") != "UTC":
        return view
    clock = now.astimezone(timezone.utc).isoformat(timespec="seconds")
    parts = view["parts"]
    daily = parts[1].get("reset_cycle") == "daily" and (checks.moment(view.get("checked_at")) or "")[:10] != clock[:10]
    if daily or any(p.get(k) and p[k] <= clock for p in parts[:3] for k in ("reset_at", "expires_at")):
        return dict(view, grade="C", headline="额度已重置或过期，待查", unconfirmed=True, access_state="unknown", spendable=None, bound_by=None)
    return view


def quota_view(row, at=None):
    out = blank()
    if not vs.watchable(row) or not vs.keyed(row) or row.get("directory_entry"):
        if row.get("kind") == "account":
            out["headline"] = "个人用量读取关闭，暂无可确认归属的本机事件"
        return out
    row = dict(row)
    out["version"] = vs.bind_quota(row, writing=False)
    clock = datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="seconds") if at is not None else vs.now()
    provider = vs.official(vs.site(row))
    personal = not provider and vs.relay(row)
    q = vs.metrics(row)
    if personal and q.get("non_monetary"):
        q.update(q["non_monetary"])
    alive = obj(row.get("alive"))
    success = alive.get("at") if alive.get("ok") else obj(row.get("last_try")).get("proof")
    out.update(checked_at=q.get("checked_at"), last_success_at=success,
               limited=obj(row.get("last_try")).get("cause") == "rate_limited" if row.get("last_try") else None,
               usable=obj(row.get("usable")).get("ok"))
    notes = out["warnings"]
    inputs = obj(row.get("quota_input"))
    bill = obj(inputs.get("bill"))
    if bill and not 0 <= (datetime.fromisoformat(clock) - datetime.fromisoformat(bill["checked_at"])).total_seconds() < 86400:
        notes.append("导入账单已过期或时钟异常")
        bill = {}
    if personal or provider in strategy.CLOUD | {"glm"} or row.get("quota_trials"):
        out["models"] = models_view(row, bill, personal)
    if personal:
        signals = obj(row.get("quota_signals"))
        out.update(family=FAMILIES.get(row.get("quota_method")), reconciliation=row.get("quota_audit"),
                   previous_models=signals.get("prior"), current_models=signals.get("count"))
        notes.append("中转自报，没核实")
        if signals.get("dropped"):
            notes.append("原有模型至少一半消失")
        notes.extend(strategy.warnings(balance_was_ok=signals.get("had_balance"), balance_ok=q.get("state")=="available",
                                       outcomes=[t["ok"] for t in row.get("quota_trials", []) if t["what"] == "availability"]))
        if obj(row.get("quota_audit")).get("unusual"):
            notes.append("扣费偏离约定倍率")
    best, need = None, official.NEEDS.get(provider)
    if provider == "router":
        best, need = router_parts(q, bill, out, clock, obj(inputs.get("estimate")))
    elif q.get("state") == "available":
        default_name = {"new":"钥匙额度", "bill":"订阅额度", "dashboard":"订阅额度", "sub":"站点额度"}.get(row.get("quota_method"), "账户余额") if personal else "账户余额"
        parts = [part(d.get("name") or default_name, d) for d in [q, *q.get("details", [])]]
        out["parts"] = parts
        best = parts[0]
        if q.get("kind") == "allowance" or q.get("windows"):
            choices = [p for p in parts if "工具" not in p["name"] and p["remaining"] is not None]
            best = min(choices, key=lambda p:p["remaining"]) if len({p["unit"] for p in choices}) == 1 else None
        if len({p["unit"] for p in parts if p["unit"] in ("USD", "CNY")}) > 1:
            best = None
            notes.append("不同币种分列，不折算")
    elif bill and bill.get("value") is not None:
        best = part("导入账户余额", dict(unit=bill["unit"], remaining=bill["value"]))
        out.update(parts=[best], checked_at=bill["checked_at"])
        notes.append("用户导入的账户快照，不代表每个模型都能用")
    if bill:
        out["bill_at"] = bill["checked_at"]
    if q.get("stale") or any(p.get(k) and p[k] <= clock for p in out["parts"] for k in ("expires_at", "reset_at")) or any(
            checks.moment(v) and checks.moment(v) <= clock for v in (q.get("expires_at"), row.get("expires_at"))):
        notes.append("读数已过期或跨过重置点，请刷新")
        out["unconfirmed"] = True
        best = None
    if best and best["remaining"] is not None and best["unit"]:
        out.update(grade="D" if personal else "A", bound_by=best["name"],
                   spendable=dict(value=max(0, best["remaining"]), unit=best["unit"]))
    elif personal:
        out.update(grade="D", headline="中转自报，没核实；暂无可比额度")
    elif need:
        out.update(grade="B", headline="需要补充只读账单", needs=["在对应控制台查看：" + need,
                   "只导入同账户的数字、币种和时间，不上传管理钥匙。"])
    else:
        out.update(headline="剩余额度未知，请看最近实测结果")
    local = inputs.get("estimate")
    if local and not out["spendable"] and not out.get("unconfirmed"):
        out["parts"].append(part("本机估算", dict(unit=local["unit"], total=local["value"], used=local.get("spent"))))
        options = dict(scope=row["id"], period=local["checked_at"], unit=local["unit"])
        calc = estimate(cap=dict(options, value=local["value"]), spend=dict(options, value=local.get("spent")))
        caps = [p for p in out["parts"] if p["unit"] in ("CNY", "USD") and p["remaining"] is not None]
        if any(p["unit"] != local["unit"] for p in caps):
            notes.append("币种与已知上限不同，无法估算")
        elif calc["remaining"] is None and any(p["remaining"] <= 0 for p in caps):
            bound = min(caps, key=lambda p:p["remaining"])
            out.update(bound_by=bound["name"], spendable=dict(value=0, unit=local["unit"]))
            notes.append("已知上限用完，未推算账户余额")
        elif calc["remaining"] is not None:
            out["parts"][-1]["remaining"] = amount(calc["remaining"])
            bound = min([*caps, out["parts"][-1]], key=lambda p:p["remaining"])
            out.update(grade="D" if personal else "C", estimated=True, bound_by=bound["name"], checked_at=local["checked_at"],
                       spendable=dict(value=max(0, bound["remaining"]), unit=local["unit"]))
            notes.append("只扣手填的本机可见累计消费；其他设备及后续用量未计入")
        else:
            notes.append("没有同周期消费读数，不把充值额当余额")
    if out["spendable"]:
        money = out["spendable"]
        prefix = "中转自报（没核实）" if personal else ""
        out["headline"] = prefix + "{}还剩 {:g} {}".format(out["bound_by"], money["value"], money["unit"])
    if provider == "router":
        router_label(out)
    return out


def validated_input(row, body, privacy):
    from v5_api import checked_model
    what = body.get("what")
    allowed = {"what", "unit", "value", "version"}
    vs.require(body.get("unit") in ("USD", "CNY"))
    value = amount(body.get("value"))
    vs.require(value is not None and 0 <= value <= 10**12)
    result = dict(unit=body["unit"], value=value, checked_at=vs.now())
    if what == "estimate":
        vs.fields(body, allowed | {"spent"})
        if body.get("spent") is not None:
            spent = amount(body["spent"])
            vs.require(spent is not None and 0 <= spent <= 10**12)
            result.update(spent=spent)
    else:
        vs.require(what == "bill")
        vs.fields(body, allowed | {"same_account", "checked_at", "models", "host"})
        provider = vs.official(vs.site(row))
        vs.require(provider and body.get("host") == vs.site(row) and body.get("same_account") is True)
        vs.require(provider != "router" or body["unit"] == "USD")
        raw = body.get("checked_at")
        stamp = checks.moment(raw)
        vs.require(isinstance(raw, str) and "T" in raw and stamp and (raw.endswith("Z") or "+" in raw[11:] or "-" in raw[11:]) and 0 <= time.time()-datetime.fromisoformat(stamp).timestamp() < 86400)
        models = body.get("models", [])
        vs.require(isinstance(models, list) and len(models) <= 64)
        by_name = {}
        for entry in models:
            vs.fields(entry, {"model", "enabled", "free_tokens"})
            name = checked_model(entry.get("model"), privacy)
            vs.require(name in row["models"] and name not in by_name)
            count, enabled = entry.get("free_tokens"), entry.get("enabled")
            vs.require(count is None or type(count) is int and 0 <= count <= 10**15)
            vs.require(enabled is None or type(enabled) is bool)
            by_name[name] = dict(model=name, enabled=enabled, free_tokens=count)
        result.update(checked_at=stamp, models=list(by_name.values()))
    return result


def handle(service, auth, ident, body):
    from asset_insights import authenticated
    from vault_data import PublicFields
    from v5_api import checked_model
    from vault_upstream import RefreshGuard, RefreshExpired
    import model_lab
    store = service.store
    vs.require(service.online and not service.local_only, 409)

    def load(fd):
        vid, state = store.load(fd)
        authenticated(state, auth)
        row = state["items"].get(ident)
        vs.require(row, 404)
        vs.require(vs.testable(row) and vs.keyed(row), 409)
        privacy = PublicFields(state["items"].values(), [{"key": r["secret"]} for r in state.get("secrets", {}).values()])
        return vid, state, row, privacy

    with store.locked() as fd:
        vid, state, row, privacy = load(fd)
        if body.get("what") != "reconcile":
            vs.require_version(row, body)
            vs.bind_quota(row)
            reading = validated_input(row, body, privacy)
            row.setdefault("quota_input", {})[body["what"]] = reading
            store.save(fd, vid, state)
            return dict(quota_view=vs.clean(quota_view(row), privacy))
        vs.fields(body, {"what", "version", "model", "tariff", "isolated", "instant_settlement", "confirm_paid"})
        if body.get("confirm_paid") is not True:
            vs.fail(400, "confirm_paid", "对账会发一次付费实测，请先确认。")
        vs.require_version(row, body)
        vs.require(body.get("isolated") is True and body.get("instant_settlement") is True)
        vs.require(strategy.strategy(row, approved_relay=True)["provider"] == "relay", 409)
        method = row.get("quota_method")
        vs.require(method in FAMILIES and not row.get("cooldown_until", 0) > time.time(), 409)
        model = checked_model(body.get("model"), privacy)
        vs.require(model in row["models"] and checks.conversational(model))
        price = body.get("tariff")
        vs.fields(price, {"source", "unit", "input_per_million", "output_per_million", "resolution", "multiplier", "plain_tokens"})
        vs.require(isinstance(price.get("source"), str) and price["source"].startswith("https://") and len(price["source"]) < 512)
        price = dict(price, model=model)
        model_lab.reserve(state, row, preview=True)

    def verify(fd, metadata=()):
        current, state, live, fields = load(fd)
        vs.require_version(live, body)
        vs.require(current == vid and vs.probe_ticket(live) == vs.probe_ticket(row) and vs.protocol(live) == vs.protocol(row)
                   and all(live.get(k) == row.get(k) for k in ("auth_style", "balance_user", "balance_token", "quota_method", "panel", "watch"))
                   and all(fields.safe(str(x)) for x in metadata) and fields.safe(model), 409)
        return state, live

    @contextmanager
    def authorize(metadata):
        with store.locked() as fd:
            verify(fd, metadata)
            yield

    def counter(_):
        with store.locked() as fd:
            _, live = verify(fd)
        guard = RefreshGuard(authorize, 12)
        call = checks.Call(live, service.send, guard)
        guard.phase = "quota"
        reading = relay.read(call, checks.PATHS[method], approved_relay=True)
        if call.limited or call.problem or not all(s == 200 for s in call.status) or reading["partial"]:
            return {}
        choices = reading["constraints"]
        if not choices:
            return {}
        p = next((c for c in choices if c["name"] == "钥匙"), choices[0])
        return dict(binding=vs.probe_ticket(row)+":"+vs.protocol(row), period=(vs.now()[:10], p["reset_at"], p["expires_at"]),
                    counter=method+":"+p["name"], unit=p["unit"], remaining=p["remaining"], settled=True)

    try:
        result = relay.reconcile(service, auth, ident, model, counter, price, confirm_paid=True, approved_relay=True, isolated=True)
    except (PermissionError, ValueError, RefreshExpired):
        vs.fail(409, "unverified", "没有可比读数或绑定已改变，请检查面板和公开价，不要自动重试。")
    with store.locked() as fd:
        state, live = verify(fd)
        vs.bind_quota(live)
        live["quota_audit"] = dict(result, model=model, checked_at=vs.now())
        store.save(fd, vid, state)
        return dict(reconciliation=live["quota_audit"])

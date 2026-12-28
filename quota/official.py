"""Official wallet, plan and passive desktop observations. Never initiate authentication."""
from datetime import datetime, timezone
from v5_checks import PATHS, GLM_PLAN, deepseek, moonshot, moment, rows
from . import bucket, decide, num, obj, snapshot, text

MINI_PERCENT = "/backend/account/token_plan/remains_percent"
MINI_ADMIN = "/v1/admin/balance"
NEEDS = {
    "glm": "智谱开放平台费用中心的账户余额；编程套餐另看用量页",
    "spark": "讯飞控制台的对应模型资源包与余量",
    "bedrock": "AWS Billing 当前账号的适用产品抵扣金明细",
    "router": "组织管理员创建的调用钥匙或同组织余额导出，不交管理密钥",
    "minimax": "开放平台管理员导出的账户余额和币种",
    "xAI": "团队管理台的预付余额读数和团队标识",
    "qwen": "费用中心账户可用额度，另从百炼免费额度页取逐模型余量",
    "ark": "火山费用中心账户可用余额及方舟资源包明细",
    "hunyuan": "腾讯云费用中心余额及币种",
    "qianfan": "百度云财务余额及币种",
    "claude": "本机本人当前 Claude Code 状态栏用量",
    "codex": "本机本人当前 Codex 客户端的限额事件",
}


def data(reply):
    d = obj(reply)
    if type(d.get("code")) is bool or d.get("error") or d.get("success") is False or d.get("code") not in (None, 0, "0", 200, "200"):
        return {}
    return obj(d.get("data"))


def valid_budget(left, total, used):
    numbers = [num(n) for n in (left, total, used) if n is not None]
    if left is None or any(n is None or n < 0 for n in numbers):
        return False
    if total is None:
        return True
    return num(left) <= num(total) and (used is None or num(left) + num(used) == num(total))


def router(key, credits, *, now=None, denied=False):
    k, c = data(key), data(credits)
    bought, spent = num(c.get("total_credits")), num(c.get("total_usage"))
    wallet = bought - spent if None not in (bought, spent) and min(bought, spent) >= 0 else None
    cap, left = num(k.get("limit")), num(k.get("limit_remaining"))
    unlimited = "limit" in k and k["limit"] is None and k.get("limit_remaining") is None
    valid = unlimited or (None not in (cap, left) and cap >= 0 and left <= cap)
    constraints = [bucket("账户充值", "USD", wallet, used=spent, total=bought)]
    if not unlimited:
        constraints.append(bucket("钥匙上限", "USD", left if valid else None, total=cap))
    effective = obj(k.get("effective_budget"))
    if k.get("effective_budget") is not None:
        left_usd = effective.get("remaining_usd")
        if not valid_budget(left_usd, effective.get("limit_usd"), effective.get("spend_usd")):
            left_usd = None
        constraints.append(bucket("有效预算", "USD", left_usd,
                                  reset=effective.get("resets_at"), used=effective.get("spend_usd"),
                                  total=effective.get("limit_usd")))
    out = decide(*constraints, need=NEEDS["router"] if denied and wallet is None else None, now=now)
    expiry = moment(k.get("expires_at"))
    clock = moment(now) if now is not None else datetime.now(timezone.utc).isoformat(timespec="seconds")
    tier = k.get("is_free_tier")
    conflict = type(tier) is bool and bought is not None and tier == bool(bought)
    if conflict or out["partial"] or not valid or wallet is None or (k.get("expires_at") and (not expiry or not clock or expiry <= clock)):
        out.update(remaining=None, unit=None, binding=None, partial=True, trust="未知", grade="B" if out["need"] else "C")
    daily = obj(k.get("free_model_daily_requests"))
    counts = {name: num(daily.get(name)) for name in ("limit", "used", "remaining")}
    free = {name: int(v) if v is not None and v >= 0 and int(v) == v else None for name, v in counts.items()}
    if (None not in (free["remaining"], free["limit"]) and free["remaining"] > free["limit"] or
            None not in free.values() and free["remaining"] != max(0, free["limit"] - free["used"])):
        free["remaining"] = None
    grant, used = num(c.get("grant_credits")), num(c.get("grant_usage"))
    out.update(total_credits=text(bought) if bought is not None and bought >= 0 else None,
               account_remaining=text(wallet), limit=text(cap), limit_remaining=text(left) if valid else None,
               bad_limit=not valid and (cap is not None or left is not None),
               unlimited=unlimited if valid else None, expires_at=expiry, free_daily_utc=free,
               limit_reset=k.get("limit_reset") if k.get("limit_reset") in ("daily", "weekly", "monthly") else None,
               restricted_grants=text(grant - used) if None not in (grant, used) and grant >= used >= 0 else None)
    scope = effective.get("scope")
    out["budget_scope"] = scope if scope in ("workspace_default_member", "workspace_default_key", "member",
                                               "api_key", "workspace", "key_limit") else None
    for field in ("usage", "usage_daily", "usage_weekly", "usage_monthly", "byok_usage", "byok_usage_daily",
                  "byok_usage_weekly", "byok_usage_monthly"):
        out[field] = text(num(k.get(field)))
    for field in ("is_free_tier", "include_byok_in_limit"):
        out[field] = k.get(field) if type(k.get(field)) is bool else None
    return out


def percent(name, raw, reset):
    used = num(raw[:-1] if isinstance(raw, str) and raw.endswith("%") else raw)
    if used is not None and 0 <= used <= 100:
        return bucket(name, "%", 100 - used, total=100, used=used, reset=reset)


def mini_plan(reply, *, model="general", weekly_only=False, now=None):
    d = obj(reply)
    if str(obj(d.get("base_resp")).get("status_code")) != "0":
        return decide()
    matches = [r for r in rows(d.get("model_remains")) if r.get("model_name") == model]
    if len(matches) != 1:
        return decide()
    r = matches[0]
    limits = []
    for key, name, reset in (("interval", "5 小时", "end_time"), ("weekly", "每周", "weekly_end_time")):
        prefix = "current_" + key
        value = r.get(prefix + "_used_percent")
        state = r.get(prefix + "_status", 1)
        if state == 3 or (key == "interval" and weekly_only is True):
            continue
        valid = type(state) is int and state in (1, 2) and r.get(prefix + "_total_percent") in ("100%", "100", 100)
        limits.append(percent(name, 100 if state == 2 else value, r.get(reset)) if valid else None)
    return decide(*limits, now=now)


def glm_plan(reply, *, now=None):
    limits, tools = [], []
    for r in rows(data(reply).get("limits")):
        kind, unit = r.get("type"), r.get("unit")
        if kind == "TIME_LIMIT" and unit == 5 and r.get("number") == 1:
            tools.append(percent("每月工具", r.get("percentage"), r.get("nextResetTime")))
        elif kind == "TOKENS_LIMIT":
            label = "每周" if unit == 6 else "5 小时" if unit == 3 and r.get("number") == 5 else None
            if label:
                limits.append(percent(label, r.get("percentage"), r.get("nextResetTime")))
    return dict(decide(*limits, now=now), tools=decide(*tools, now=now)["constraints"])


def desktop(provider, event, *, enabled=False, source=None, captured_at=None, now=None):
    """Trust source ONLY from local owner-session dispatcher, never from supplied event or web body."""
    if provider not in ("claude", "codex"):
        raise ValueError("未知客户端")
    fallback = decide(need=NEEDS[provider])
    then = moment(captured_at)
    clock = moment(now) if now is not None else datetime.now(timezone.utc).isoformat(timespec="seconds")
    if enabled is not True or source != "local_active_owner" or not then or not clock:
        return fallback
    if not 0 <= (datetime.fromisoformat(clock) - datetime.fromisoformat(then)).total_seconds() <= 900:
        return fallback
    d, limits = obj(event), []
    if provider == "claude":
        rate = obj(d.get("rate_limits"))
        for key, name in (("five_hour", "5 小时"), ("seven_day", "每周")):
            w = obj(rate.get(key))
            limits.append(percent(name, w.get("used_percentage"), w.get("resets_at")))
    else:
        if d.get("method") == "account/rateLimits/updated":
            rate = obj(obj(d.get("params")).get("rateLimits"))
        else:
            rate = obj(obj(obj(d.get("result")).get("rateLimitsByLimitId")).get("codex"))
        if rate.get("limitId") != "codex":
            return fallback
        for key in ("primary", "secondary"):
            w = obj(rate.get(key))
            minutes = w.get("windowDurationMins")
            name = "5 小时" if minutes == 300 else "每周" if minutes == 10080 else None
            limits.append(percent(name, w.get("usedPercent"), w.get("resetsAt")) if name else None)
    out = decide(*limits, now=clock)
    return dict(out, captured_at=then) if out["constraints"] else fallback


def billing(provider, reply, *, currency=None, bound=False):
    """Caller verifies fresh account binding and region before passing a read-only billing response."""
    d = obj(reply)
    fallback = decide(need=NEEDS.get(provider))
    if bound is not True or d.get("error") or d.get("Error") or obj(d.get("ResponseMetadata")).get("Error"):
        return fallback
    if provider == "minimax" and moment(d.get("balance_as_of")):
        currency, value = d.get("currency"), d.get("available_amount")
    elif provider == "xAI":
        cents = num(obj(d.get("total")).get("val"))
        currency, value = "USD", -cents / 100 if cents is not None else None
    elif provider == "qwen" and d.get("Success") is True:
        info = obj(d.get("Data"))
        currency, value = info.get("Currency"), info.get("AvailableAmount")
    elif provider == "ark":
        value = obj(d.get("Result")).get("AvailableBalance")
    elif provider == "qianfan":
        value = d.get("cashBalance")
    elif provider == "hunyuan" and not obj(d.get("Response")).get("Error"):
        cents = num(obj(d.get("Response")).get("RealBalance"))
        value = cents / 100 if cents is not None else None
    else:
        return fallback
    if currency not in ("USD", "CNY") or num(value) is None:
        return fallback
    return dict(decide(bucket("账户现金" if provider == "qianfan" else "账户可用", currency, value)),
                as_of=moment(d.get("balance_as_of")), scope="account")


def read(call, *, plan=False, now=None, allow_unpublished=False, weekly_only=False):
    """Use only an existing row-bound v5 Call; no arbitrary URL, credential or transport."""
    import v5_state as vs
    from .strategy import strategy
    row = call.row
    policy = strategy(row, plan=plan)
    host, provider = vs.site(row), policy["provider"]
    if provider == "moonshot" and vs.api_prefix(row) == "/coding/v1":
        if plan is True and allow_unpublished is True and not getattr(call, "scheduled", False):
            return snapshot(moonshot(row, call), plan=True, now=now)
        return decide(need="Kimi Code 本人用量页；非公开接口，随时可能失效，默认关闭")
    if "balance" not in policy["free"]:
        return decide(need=NEEDS.get(provider), relay=provider == "relay")
    if provider == "router":
        key = call(PATHS["router"])
        if not data(key) or call.limited or call.problem or (getattr(call, "account", None) and call.account[0] != "ok"):
            return decide()
        credits = call(PATHS["credits"])
        return router(key, credits, now=now, denied=call.status[-1] == 403)
    if provider == "minimax" and plan and host in ("api.minimax.cn", "api.minimax.io"):
        return mini_plan(call(MINI_PERCENT), weekly_only=weekly_only, now=now)
    if provider == "glm" and plan:
        return glm_plan(call(GLM_PLAN), now=now)
    if provider == "deepseek":
        return snapshot(deepseek(row, call), now=now)
    if provider == "moonshot" and not plan:
        return snapshot(moonshot(row, call), plan=plan, now=now)
    return decide(need=NEEDS.get(provider))


def aws_credits(reply, *, owner, product, now=None):
    """One local Billing:GetCredits export. No sharing assumptions, IDs, sums or cash equivalence."""
    clock = moment(now) if now is not None else datetime.now(timezone.utc).isoformat(timespec="seconds")
    d = obj(reply)
    out = dict(decide(need=NEEDS["bedrock"]), credits=[])
    if (not clock or not owner or not product or d.get("Error") or not isinstance(d.get("credits"), list)
            or len(d["credits"]) > 128):
        return out
    for item in rows(d["credits"]):
        products = item.get("applicableProductNames")
        start, end = moment(item.get("startDate")), moment(item.get("endDate"))
        if (item.get("accountId") != owner or item.get("creditStatus") != "ENABLED" or not start or
                start > clock or not isinstance(products, list) or product not in products or
                (item.get("endDate") is not None and (not end or end <= clock))):
            continue
        amount = obj(item.get("remainingAmount"))
        unit, value = amount.get("currencyCode"), num(amount.get("currencyAmount"))
        if unit in ("USD", "CNY") and value is not None:
            out["credits"].append(dict(unit=unit, signed_amount=text(value), expires_at=end,
                                       shared=item.get("accountHasCreditSharingEnabled") is not False))
    if out["credits"]:
        out.update(grade="A", need=None, trust="官方抵扣金，非独享余额", scope="credit", partial=True)
    return out

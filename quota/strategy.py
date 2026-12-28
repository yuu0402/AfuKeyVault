"""Policy and budget hooks for the existing locked service, not a second scheduler."""
from copy import deepcopy
import re
from urllib.parse import urlsplit
import usable
import v5_state as vs
from . import obj, num, text

EXTRA = {"api.minimax.cn": "minimax", "api.stepfun.com": "stepfun",
         "us.api.x.ai": "xAI", "eu.api.x.ai": "xAI"}
CLOUD = {"qwen", "ark", "hunyuan", "qianfan", "bedrock"}
COST = {"availability": 1, "stream": 1, "reconcile": 1, "stability": usable.RUNS, "fingerprint": 2}


def strategy(row, *, plan=False, approved_relay=False):
    """No implicit relay fallback. approved_relay must be a trusted vault decision, not request input."""
    skip = dict(provider=None, free=(), paid=())
    if not obj(row).get("base_url") or not row.get("provider") or not vs.keyed(row):
        return skip
    try:
        u = urlsplit(row["base_url"])
        if (not u.hostname or not vs.watching(row) or u.scheme != "https" or u.username is not None or u.port not in (None, 443)
                or u.query or u.fragment or u.hostname.endswith(".")):
            return skip
    except (ValueError, TypeError):
        return skip
    host = u.hostname
    provider = vs.official(host) or EXTRA.get(host)
    if re.fullmatch(r"bedrock(?:-runtime|-mantle)?\.[a-z0-9-]+\.amazonaws\.com(?:\.cn)?", host):
        provider = "bedrock"
    if provider == "moonshot" and vs.api_prefix(row) == "/coding/v1":
        return dict(provider=provider, free=(), paid=())
    if provider == "minimax" and not plan:
        return dict(provider=provider, free=("models",), paid=())
    if provider == "bedrock":
        return dict(provider=provider, free=("model_access_export",), paid=())
    if provider in CLOUD:
        return dict(provider=provider, free=("models",), paid=("availability",))
    if (provider in ("router", "deepseek", "moonshot") or
            (plan and provider in ("minimax", "glm"))):
        return dict(provider=provider, free=("balance",), paid=())
    if provider:
        return dict(provider=provider, free=("models",), paid=("availability",))
    if approved_relay is True and vs.relay(row):
        return dict(provider="relay", free=("models", "panel"), paid=tuple(COST))
    return skip


def permitted(row, action, *, plan=False, approved_relay=False, scheduled=False,
              confirm_paid=False, verified_free=()):
    """Server dispatcher only. verified_free is the per-origin, per-route fee allowlist."""
    policy = strategy(row, plan=plan, approved_relay=approved_relay)
    if action in policy["free"]:
        return action in verified_free
    return scheduled is False and confirm_paid is True and action in policy["paid"]


def reserve_batch(state, row, action, model, *, confirm_paid=False, approved_relay=False,
                  plan=False, scheduled=False):
    """For v5 multi-probe path only. Caller must hold lock, validate model and persist BEFORE I/O.
    model_lab.handle already reserves singles; never also reserve_batch for its calls.
    """
    from model_lab import reserve
    if (not model or action not in ("fingerprint", "stability") or
            not permitted(row, action, plan=plan, approved_relay=approved_relay,
                          scheduled=scheduled, confirm_paid=confirm_paid)):
        raise PermissionError("未确认、非手动或不适用")
    staged = {"lab_meter": deepcopy(state.get("lab_meter", {}))}
    copy = dict(row)
    if action == "fingerprint":
        vs.reserve_fingerprint(copy, model)
    for _ in range(COST[action]):
        reserve(staged, copy)
    state.update(staged)
    if action == "fingerprint":
        row["fp_today"] = copy["fp_today"]
    return COST[action]


def model_state(*, listed=None, enabled=None, free_tokens=None, trial=None):
    """Evidence for a single account/region/model. A listing, free quota and successful call differ."""
    d = obj(trial)
    n = num(free_tokens)
    ok = d.get("ok")
    status = "实测成功" if ok is True else "实测失败" if ok is False else "未实测"
    if ok is False:
        status = {"limited": "限流", "rate_limit": "限流", "rate_limited": "限流", "not_enabled": "未开通",
                  "free_exhausted": "免费额度用完", "arrears": "欠费"}.get(d.get("cause"), status)
    return dict(listed=listed if type(listed) is bool else None,
                enabled=enabled if type(enabled) is bool else None,
                free_tokens=text(n) if n is not None and n == int(n) and n >= 0 else None, status=status)


def fingerprint(result):
    verdict = obj(result).get("verdict")
    labels = {"match": ("像", "短测行为与自报型号吻合"), "swapped": ("不像", "回答出现其他品牌"),
              "downgraded": ("不像", "两次回报同一其他型号"), "suspect": ("存疑", "型号回报不一致")}
    label, reason = labels.get(verdict, ("存疑", "调用失败、证据不足或短测未通过"))
    return dict(label=label, reason=reason + "；不能证明真实型号")


def stability(result, *, visible_first=False):
    d = obj(result)
    sent, ok = d.get("sent"), d.get("ok")
    if type(sent) is not int or type(ok) is not int or not 0 <= ok <= sent or not sent:
        return {"success_rate": None}
    return dict(success_rate=ok / sent, ok=ok, sent=sent,
                **{k: d[k] if type(d.get(k)) is int and d[k] >= 0 and
                   (k != "first_ms" or visible_first is True) else None
                   for k in ("first_ms", "breaks", "limited")})


def warnings(*, balance_was_ok=False, balance_ok=None, previous=None, current=None,
             both_complete=False, outcomes=()):
    alerts = []
    if balance_was_ok is True and balance_ok is False:
        alerts.append("原能读余额，现在失败")
    if both_complete is True and previous and current is not None and len(set(previous) - set(current)) * 2 >= len(set(previous)):
        alerts.append("原有模型至少一半消失")
    if len(outcomes) >= 3 and all(v is False for v in outcomes[-3:]):
        alerts.append("连续三次失败")
    return alerts


def assess(call, *, plan=False, approved_relay=False, panel_path=None, now=None,
           account=None, bound=False, currency=None, cap=None, spend=None, status=None,
           weekly_only=False):
    """One row, one verdict. Trusted dispatcher supplies validated scope/age and optional billing input.
    Never invokes a model. Desktop events are not key rows; use official.desktop separately.
    """
    from . import decide, estimate, official, relay
    policy = strategy(call.row, plan=plan, approved_relay=approved_relay)
    vendor = policy["provider"]
    if not vendor:
        return decide()
    if vendor == "relay":
        if panel_path is None:
            return decide(relay=True)
        return relay.read(call, panel_path, approved_relay=approved_relay, now=now)
    if not plan and vendor in ("qwen", "ark", "hunyuan", "qianfan", "minimax", "xAI"):
        return official.billing(vendor, account, currency=currency, bound=bound)
    result = official.read(call, plan=plan, now=now, weekly_only=weekly_only)
    if result["grade"] != "C" or vendor == "router":
        return result
    return estimate(cap=cap, spend=spend, status=status)

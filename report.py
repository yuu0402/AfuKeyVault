"""What the page and the assistant say about each entry, worked out in one place.

Input is the service's own overview items (already masked); output adds item["view"]: one state word, why, when,
the balance or why there is none, the vendor it is grouped under, and what was tested and how it went.
"""
from datetime import datetime, timezone
from urllib.parse import urlsplit

import account_usage
import asset_types
import flagship
from v5_state import login_at_home, official, wallets
from math import fsum

# state id -> words; the order is the order shown.
STATES = (("good", "能用"), ("limited", "受限"), ("unproven", "未通过实测"), ("arrears", "欠费"), ("dead", "失效"),
          ("untested", "未测出"), ("manual", "没法测"))
WORDS = dict(STATES)
VENDORS = {"glm": "智谱 GLM", "deepseek": "DeepSeek", "router": "OpenRouter", "silicon": "硅基流动",
           "moonshot": "Kimi", "qwen": "阿里百炼", "minimax": "MiniMax", "qianfan": "百度千帆", "spark": "讯飞星火",
           "ark": "火山方舟", "hunyuan": "腾讯混元", "InternAI": "书生 InternAI"}
SERVICES = asset_types.NAMES
CAUSES = {"key_invalid": "对方说钥匙无效", "revoked": "对方说钥匙已撤销", "group_revoked": "所在分组被停用",
          "paused": "对方暂停了这把钥匙", "paused_resume": "对方暂停了这把钥匙", "arrears": "对方说欠费或余额不足",
          "rate_limited": "对方说请求太频繁", "not_open": "这个模型没开通", "no_model": "没有这个模型",
          "quota_daily": "今天的额度用完了", "free_only": "免费档的钥匙，旗舰模型额度为 0（要开付费才能用）", "quota_used": "额度用完了", "quota_model": "这个模型的额度用完了",
          "temporary": "对方临时出错", "unclear": "对方返回了看不明白的错误", "source": "对方限制了来源地址",
          "group": "账号或分组权限受限", "model": "这个模型没有权限", "site_error": "站点故障", "queued_out": "对方限流",
          "login_expired": "登录过期", "too_large": "请求超过对方的大小限制", "rejected": "对方不认这个令牌",
          "region": "对方不支持当前网络出口所在的地区，和钥匙本身无关"}
VERDICTS = {"match": "和宣称的型号一致", "suspect": "可疑，像是被换过", "swapped": "型号被换了", "downgraded": "疑似降级",
            "insufficient": "只测通了，看不出真假", "verified": "能调用", "unavailable": "调不通", "unsupported": "这类测不了"}


def because(cause, fallback=""):
    return CAUSES.get(cause) or fallback or "对方没说清原因"


def when(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        return None


def latest(*values):
    found = [(t, v) for v in values for t in [when(v)] if t and t.tzinfo]
    return max(found)[1] if found else ""


def host_of(url):
    try:
        return urlsplit(url if "//" in url else "//" + url).hostname or ""
    except ValueError:
        return ""


def vendor(item):
    if item["kind"] == "password":
        return "账号密码"
    if item["kind"] == "note":
        return "备注"
    if item["kind"] == "token":
        return SERVICES.get(item.get("service"), "其他令牌")
    if item['kind'] in asset_types.TITLES:
        return SERVICES.get(item.get('service'), asset_types.TITLES[item['kind']])
    if item["kind"] == "account":
        return "订阅账号"
    host = host_of(item.get("base_url", ""))
    if not host:
        return "没填网址"
    name = official(host)
    return VENDORS.get(name, name) if name else host


def station(x):
    """A relay site rather than the vendor itself: what it says about its own balance is not proof of anything."""
    if x.get("kind") != "api_key" or not x.get("base_url"):
        return False
    mode = x.get("key_type", "auto")
    return mode == "relay" if mode != "auto" else not official(host_of(x["base_url"]))


def attempts(x):
    """Every request a model was really sent for this key: (ok, when, reason, model, cause). Reading a list is not one."""
    found = []
    probe = x.get("auto_probe") or {}
    if probe:
        found.append((probe.get("ok") is True, probe.get("at"), probe.get("reason") or because(probe.get("cause")),
                      probe.get("model") or "", probe.get("cause")))
    usable = x.get("usable") or {}
    if usable.get("sent") != 0:
        for m in usable.get("models") or []:
            found.append((True, usable.get("at"), "", m.get("name") or "", None))
    for run in x.get("runs") or []:
        found.append((bool(run.get("ok")), run.get("at"), run.get("reason") or "请求没成功", run.get("model") or "", None))
    return [f for f in found if when(f[1])]


def top_model(x, name):
    return flagship.counts(official(host_of(x.get("base_url") or "")), x.get("models"), name)


def proof(x):
    """The newest try with a flagship model, as (ok, when, reason, model, cause); a free or small model answering
    proves nothing about the ones worth paying for."""
    found = [f for f in attempts(x) if top_model(x, f[3])]
    if found and host_of(x.get("base_url") or "").rstrip(".") == "api.perplexity.ai":
        blocked = set()
        for attempt in sorted(found, key=lambda f: when(f[1]), reverse=True):
            model = flagship.norm(attempt[3])
            if not attempt[0] and attempt[2] == "这个模型没权限":
                blocked.add(model)
            elif model not in blocked:
                return attempt
    return max(found, key=lambda f: when(f[1])) if found else None


def small_only(x):
    """The smaller model that answered when no flagship ever did."""
    if (proof(x) or (False,))[0]:
        return ""
    found = [f for f in attempts(x) if f[0] and not top_model(x, f[3])]
    return max(found, key=lambda f: when(f[1]))[3] if found else ""


def shown(amount, unit):
    sign = {"CNY": "¥", "USD": "$"}.get(unit, "")
    if amount < 0:
        return "-" + shown(-amount, unit)
    text = "不到 %s0.01" % sign if 0 < amount < 0.005 else "%s%.2f" % (sign, amount)
    return text if sign else text + (unit or "")


def signin(x, now=None):
    """What a sign-in's vendor says of it (account_usage.view), or None for any other entry. The front page's figures and the
    gateway ask with the row as it is stored, where the same name holds the bare record: then it is worked out here."""
    use = x.get("account_usage")
    if isinstance(use, dict) and "state" in use:
        return use
    token = x.get("key")  # only a stored row has it
    return account_usage.view(x, token, now) if account_usage.vendor(token) and login_at_home(x) else None


def judge(x, now):
    """(state, why, when). A relay is usable only when a real request got through; an official vendor when its
    balance says there is money, or a real request got through."""
    if x["kind"] == "account":
        return "manual", "只记个名字，没有密钥", ""
    use = signin(x, now)
    if use:  # the vendor's answer about the sign-in; nothing else about it counts
        return {"ok": "good", "expired": "dead"}.get(use["state"], "untested"), use["reason"], use["checked_at"] or ""
    if x["kind"] != "api_key":
        c = x.get("check") or {"state": "manual", "reason": ""}
        reason, at = c.get("reason", ""), c.get("at") or ""
        if c["state"] == "ok":
            return "good", "官方接口认得", at
        if c["state"] == "bad":
            return ("dead" if c.get("cause") == "rejected" else "untested"), reason, at
        if c["state"] == "waiting":
            return "untested", reason, at
        return "manual", reason.replace("没法自动测（", "").replace("）", "") or "没法自动测", ""
    alive, usable, probe = x.get("alive") or {}, x.get("usable") or {}, x.get("auto_probe") or {}
    quota, health = x.get("quota") or {}, x.get("health") or {}
    last = (x.get("last_try") or {}).get("result") or ""
    at = latest(alive.get("at"), usable.get("at"), probe.get("at"), quota.get("checked_at"), health.get("checked_at"))
    dead = ("key_invalid", "revoked", "paused", "paused_resume")
    alive_cause = alive.get("cause") or "" if alive.get("ok") is False else ""
    use_cause = usable.get("cause") or "" if usable.get("ok") is False else ""
    probe_cause = probe.get("cause") or "" if probe.get("ok") is False else ""
    # Whose fault a small model's miss was says nothing about the flagship; a dead key or an empty wallet still does.
    if probe_cause and probe_cause not in ("key_invalid", "arrears") and not top_model(x, probe.get("model") or ""):
        probe_cause = ""
    expired = any(t and t.tzinfo and t <= now for t in (when(x.get("expires_at")), when(quota.get("expires_at"))))
    money = None
    if quota.get("state") == "available" and not quota.get("stale") and not quota.get("unlimited") \
            and isinstance(quota.get("remaining"), (int, float)):
        money = quota["remaining"]
    # A day's free-model calls are not a paid pack: they do not make an account in debt usable.
    pack = any(d.get("unit") in ("次", "积分", "tokens") and (d.get("remaining") or 0) > 0 and "免费" not in (d.get("name") or "")
               for d in quota.get("details") or [])
    if not x.get("base_url"):
        return "untested", "没填接口地址", ""
    if expired:
        return "dead", "已经过期", at
    if alive_cause in dead or use_cause in dead:
        return "dead", because(alive_cause if alive_cause in dead else use_cause), at
    if health.get("state") == "error" and usable.get("ok") is not True:
        return "dead", health.get("detail") or "最近检查没通过", at
    if probe_cause == "key_invalid":
        return "dead", "实测时对方说钥匙无效", at
    view = x.get("quota_view") or {}
    if view.get("unconfirmed"):
        return "untested", "额度没确认，请刷新", at
    if view.get("access_state") == "free_only":
        return "limited", "只有免费模型，次数按账户共用", at
    if view.get("access_state") == "paid_empty" and view["parts"][0]["remaining"] == 0:
        return "limited", "付费过，账户余额为零，免费模型能否使用待查", at
    if view.get("access_state") == "paid_limited" and view["spendable"]["value"] == 0:
        return "limited", view["bound_by"] + "用完了，账户里还有钱", at
    if probe_cause == "arrears":
        return "arrears", "实测时对方说欠费", at
    if not (money or 0) > 0 and "arrears" in (use_cause, alive_cause):
        return "arrears", "对方说余额不足", at
    if money is not None and money <= 0 and "上限用完" in (quota.get("reason") or ""):
        return "limited", "这把 Key 自己的上限用完了，账户里还有钱", at
    if money is not None and money <= 0 and not pack:
        return "arrears", "账户欠费" if money < 0 else "余额为 0", at
    tried = proof(x)
    passed = bool(tried and tried[0])
    if not passed and probe.get("cause") == "unconfirmed" and host_of(x["base_url"]).rstrip(".") == "api.perplexity.ai":
        return "untested", "免费验钥匙通过，旧实测原因没确认", at
    small = small_only(x)
    # Money or permission refused the flagship, or it failed where a small model still answers: not "usable".
    if tried and not passed and tried[4] == "free_only":
        return "limited", because("free_only") + ("，小模型能跑不算数" if small else ""), tried[1]
    if tried and not passed and tried[2] == "这个模型没权限":
        return "limited", "这个模型没权限：" + tried[3], tried[1]
    if tried and not passed and tried[4] in ("not_open", "no_model"):
        return "limited", "没权限用旗舰 %s" % tried[3] + ("（小模型能跑不算数）" if small else ""), tried[1]
    if tried and not passed and small:
        return "limited", "旗舰 %s 没通过（%s），小模型能跑不算数" % (tried[3], tried[2]), tried[1]
    if probe_cause.startswith("quota"):
        return "limited", because(probe_cause), at
    if quota.get("platform_available") is False:
        return "limited", "站点暂停了账户服务", at
    if not passed and (last in ("source", "group", "model", "quota_model", "quota_daily", "quota_used")
                       or last.startswith("scope")):
        return "limited", because(last, "权限或额度受限"), at
    if not passed and use_cause and use_cause != "too_large":
        return "limited", because(use_cause), at
    funded = money is not None and money > 0
    stated = funded or quota.get("state") == "available" and bool(quota.get("unlimited"))
    if station(x):
        if passed:
            return "good", "旗舰实测通过", tried[1]
        if not tried and small:
            return "unproven", "只用小模型 %s 跑通过，旗舰没测过，不算能用" % small, at
        if tried:
            return "unproven", ("站点说还有额度，但实测不通：" if stated else "实测不通：") + tried[2], tried[1]
        if stated:
            return "unproven", "站点报有额度，但还没实测过，不算能用", at
        return "untested", "只验过钥匙，还没实测过" if alive.get("ok") else "还没验过", at
    if stated:
        # The vendor's own balance is what can be spent; a test that did not get through is mentioned, not decisive.
        note = "，旗舰实测也通过" if passed else "（上次旗舰实测没成：%s）" % tried[2] if tried else ""
        return "good", "官方余额接口查到还能花" + note, at
    if tried and not passed:
        return "untested", "旗舰实测没通过：" + tried[2], tried[1]
    if passed:
        return "good", "旗舰实测通过（官方不给查余额）", tried[1]
    if small:
        return "untested", "只用小模型 %s 跑通过，不算数；旗舰还没测过" % small, at
    if last == "region" and alive.get("ok") is not True:
        return "untested", because("region"), latest((x.get("last_try") or {}).get("at"), at)
    if alive.get("ok") is True or usable.get("ok") is True:
        # A model list that answers is not a balance and not a working request.
        why = "官方不给查余额" if quota.get("state") == "unsupported" else "余额这次没查到"
        return "untested", "钥匙有效；%s，也还没发过对话" % why, at
    return "untested", "还没验过", at


def balance(x):
    """What the vendor says is left, or in plain words why nothing is shown. Never a made-up number."""
    use = signin(x)
    if use:
        return account_usage.balance(use)
    if x["kind"] != "api_key":
        rate = x.get("rate")
        if rate:
            return dict(state="ok", text=rate["text"], note="官方接口的调用次数，不是钱", at=rate.get("at") or "")
        if x["kind"] == "token":
            return dict(state="none", text="对方不给查", note="这类令牌没有免费的余额接口", at="")
        return None
    q = x.get("quota") or {}
    view = x.get("quota_view") or {}
    if view.get("unconfirmed"):
        return dict(state="stale", text="额度没确认，请刷新", note="；".join(view["warnings"]),
                    at=view.get("checked_at"), money=None, unit=None, lines=[])
    if view.get("grade") == "A" and view.get("bill_at") and q.get("state") != "available":
        return dict(state="ok", text=view["headline"], note="导入快照", at=view["bill_at"],
                    money=view["spendable"]["value"], unit=view["spendable"]["unit"], lines=[])
    at, reason, state = q.get("checked_at") or "", q.get("reason") or "", q.get("state")
    if state == "available":
        money = q.get("remaining") if not q.get("unlimited") and not q.get("stale") \
            and isinstance(q.get("remaining"), (int, float)) else None
        unit = q.get("unit") if q.get("unit") in ("CNY", "USD") else None
        if not unit:
            money = None
        parts = {d.get("name"): d for d in q.get("details") or []}
        lines, text = [], q.get("display") or "已查到"
        relayed = station(x)
        if q.get("kind") == "spendable":  # two ceilings: the account's credit and this key's own limit
            account = (parts.get("账户里剩的充值") or {}).get("remaining")
            cap = (parts.get("这把 Key 的上限还剩") or {}).get("remaining")
            if account is not None and money is not None:
                lines = [["账户余额", shown(account, unit)],
                         ["这把钥匙自己的上限还剩", "没设上限" if cap is None else shown(cap, unit)],
                         ["现在实际能花（两个取小的）", shown(max(0, money), unit)]]
                if view.get("day_basis") == "UTC" and view.get("grade") == "A":
                    budget = view["parts"][2]["remaining"]
                    money = view["spendable"]["value"]
                    if budget is not None:
                        lines.insert(2, ["生效预算", shown(budget, unit)])
                        lines[-1] = ["现在实际能花（逐层取小）", shown(money, unit)]
                text = "能花 " + shown(max(0, money), unit)
        elif money is not None and unit and not relayed:
            lines = [["账户余额", shown(money, unit)], ["这把钥匙自己的上限", "这家不单独设"],
                     ["现在实际能花", shown(max(0, money), unit)]]
            text = "能花 " + shown(max(0, money), unit)
        if relayed:
            text, note = "自报 " + text.replace("剩 ", "", 1), "这是中转站自己报的数，不能当准，实测通过才算能用。" + reason
        else:
            note = reason
        lines += [[d.get("name"), "%s %s" % (d.get("remaining"), d.get("unit") or "")] for d in q.get("details") or []
                  if d.get("name") not in ("账户里剩的充值", "这把 Key 的上限还剩")]
        return dict(state="stale" if q.get("stale") else "ok", text=text,
                    note=("这是旧数据。" if q.get("stale") else "") + note, at=at, money=money, unit=unit, lines=lines)
    if state == "unsupported":
        return dict(state="none", text="对方不给查" if station(x) else "官方不给查", note=reason, at=at)
    if state == "unchecked":
        return dict(state="wait", text="还没查", note=reason, at=at)
    return dict(state="wait", text="暂时查不到", note=reason or q.get("display") or "", at=at)


def history(x):
    """What was tested, when, and how it went; newest first."""
    out = []

    def add(at, title, ok, text=""):
        if when(at):
            out.append(dict(at=at, title=title, ok=ok, text=text))

    for e in x.get("log") or []:
        add(e.get("at"), e.get("title"), e.get("ok"), e.get("text", ""))
    if x["kind"] == "api_key":
        for r in x.get("runs") or []:
            title = {"short": "短题实测", "probe": "真伪检测", "single": "测速"}.get(r.get("kind"), "实测")
            parts = [r.get("model") or "", VERDICTS.get(r.get("verdict"), "") if r.get("kind") != "single" else "",
                     "" if r.get("ok") else r.get("reason") or "",
                     "用时 %.1f 秒" % (r["latency_ms"] / 1000) if r.get("latency_ms") else ""]
            add(r.get("at"), title, bool(r.get("ok")) and r.get("verdict") not in ("suspect", "swapped", "downgraded"),
                " · ".join(p for p in parts if p))
        probe = x.get("auto_probe") or {}
        if probe:
            add(probe.get("at"), "发一句话实测", probe.get("ok"), " · ".join(
                p for p in (probe.get("model"), "通过" if probe.get("ok") else
                            probe.get("reason") or because(probe.get("cause"))) if p))
        for f in x.get("fingerprints") or []:
            add(f.get("checked_at"), "模型真伪",
                {"match": True, "verified": True, "insufficient": None}.get(f.get("verdict"), False),
                " · ".join(p for p in (f.get("model"), VERDICTS.get(f.get("verdict"), ""), f.get("summary"),
                                      "用时 %.1f 秒" % (f["latency_ms"] / 1000) if f.get("latency_ms") else "") if p))
        usable = x.get("usable") or {}
        if usable.get("at") and usable.get("sent"):
            add(usable.get("at"), "模型试跑", usable.get("ok"),
                usable.get("detail") or usable.get("title") or because(usable.get("cause")))
        steady = x.get("stability") or {}
        if steady:
            add(steady.get("at"), "稳定性", steady.get("ok"), " · ".join(
                str(p) for p in (steady.get("title"), steady.get("rank")) if p))
        alive = x.get("alive") or {}
        add(alive.get("at"), "验钥匙（免费）", alive.get("ok"), "通过" if alive.get("ok") else because(alive.get("cause")))
        q = x.get("quota") or {}
        add(q.get("checked_at"), "查余额（免费）", True if q.get("state") == "available" else None,
            (q.get("display") if q.get("state") == "available" else q.get("reason") or q.get("display")) or "")
    else:
        c = x.get("check") or {}
        if c.get("at") and not x.get("log"):
            add(c["at"], "官方接口查验", c.get("state") == "ok", c.get("reason", ""))
    seen, kept = set(), []
    for e in sorted(out, key=lambda e: when(e["at"]), reverse=True):
        key = (e["at"][:16], e["title"], e["text"])
        if key not in seen:
            seen.add(key)
            kept.append(e)
    return kept[:40]


# Smaller comes first: proven and funded, then funded by the vendor's own balance, then proven, then the rest.
AFTER_GOOD = {"limited": 4, "unproven": 5, "arrears": 6, "untested": 7, "manual": 8, "dead": 9}


def order_of(x, state, bal):
    if state != "good":
        return AFTER_GOOD[state]
    funded = bool(bal) and (bal.get("money") or 0) > 0
    tried = proof(x) if x["kind"] == "api_key" else None
    if funded:
        return 0 if tried and tried[0] else 1
    return 2 if tried and tried[0] else 3


def verdict(x, now=None):
    """The one judgement of an entry, as the page shows it; the yaoshi command and the assistant show the same."""
    now = now or datetime.now(timezone.utc)
    state, why, at = judge(x, now)
    top = proof(x) if x["kind"] == "api_key" else None
    return dict(state=state, word=(signin(x, now) or {}).get("word") or WORDS[state], why=why, at=at,
                flagship=top[3] if state == "good" and top and top[0] else "",
                small=small_only(x) if x["kind"] == "api_key" else "")


def monetary(q):
    """Account credit, not the per-key ceiling. Include every known DeepSeek wallet."""
    if q.get('state') != 'available' or q.get('stale') or q.get('unlimited'):
        return []
    values = wallets(q) or [q]
    if q.get('kind') == 'spendable' and q.get('details'):
        values = [d for d in q['details'] if d.get('name') == '账户里剩的充值']
    return [w for w in values if w.get('unit') in ('CNY', 'USD') and
            type(w.get('remaining')) in (int, float) and -1e100 < w['remaining'] < 1e100]


def account_key(x, q, value):
    if host_of(x.get("base_url") or "") == "openrouter.ai":
        if q.get("account"):
            return ("owner", q["account"])
        return ("unattributed", value)  # wallet snapshot, never the per-key remaining
    owner = q.get('account') or x.get('balance_user') or x.get('balance_token')
    if owner:
        return ('owner', owner)
    if q.get('kind') == 'balance' or (q.get('kind') == 'spendable' and q.get('details')):
        return ('anonymous', value)  # legacy fallback for anonymous identical wallet reports
    return ('key', x.get('key') or x['id'])


def expiry(x, q):
    dates = (when(x.get('expires_at')), when(q.get('expires_at')))
    return min((t.timestamp() for t in dates if t and t.tzinfo), default=None)


def self_reported(x):
    return station(x) or not official(host_of(x.get('base_url') or ''))


def key_limit(q, unit):
    """Infinity means no ceiling. A malformed explicit ceiling is not unlimited."""
    if q.get('kind') != 'spendable':
        return float('inf')
    caps = [d.get('remaining') if d.get('unit') == unit else None
            for d in q.get('details') or [] if d.get('name') == '这把 Key 的上限还剩']
    if q.get('limited_by') == 'key' or '上限用完' in (q.get('reason') or ''):
        caps.append(q.get('remaining'))  # may include a tighter effective budget
    if any(type(c) not in (int, float) or not -1e100 < c < 1e100 for c in caps):
        return None
    return max(0, min(caps, default=float('inf')))


def collect(accounts, x, q, name, relay, state, *, limits, separate=False):
    # An unverified statement belongs only in the explicitly labelled self-report bucket.
    if (state == 'unproven' and not (separate and relay)) or x.get('duplicate_of') not in (None, x['id']):
        return {}
    view = x.get("quota_view") or {}
    if view.get("invalid_router_reading") or (view.get("unconfirmed") and q.get("router_info")):
        return {}
    if not relay and view.get("bill_at") and view.get("grade") == "A" and q.get("state") != "available":
        price = view["spendable"]
        q = dict(q, state="available", checked_at=view["bill_at"], kind="balance", unit=price["unit"],
                 remaining=price["value"], unlimited=False, stale=False)
    shared = None
    if name == "OpenRouter" and view and q.get("router_info"):
        if view.get("grade") != "A":
            return {}
        wallet, cap, budget = view["parts"][:3]
        if wallet["remaining"] is None:
            return {}
        q = dict(q, kind="balance", unit="USD", remaining=wallet["remaining"])
        shared = budget["remaining"] if budget.get("scope") not in ("api_key", "workspace_default_key", "key_limit") else None
    accepted = {}
    stamp = when(q.get('checked_at'))
    t = int(stamp.timestamp()) if stamp else 0
    if state == 'dead':
        # A pre-expiry observation can describe a still-active sibling's wallet,
        # but can never by itself qualify that wallet for the summary.
        until = expiry(x, q)
        if until is None or not t or t >= until:
            return {}
    for w in monetary(q):
        key = (name, w['unit'], relay, account_key(x, q, w['remaining']))
        if state != "dead":
            limit = key_limit(q, w["unit"])
            if name == "OpenRouter" and view and q.get("router_info"):
                limit = (view["spendable"]["value"], shared)
            limits.setdefault(key, []).append(limit)
        if key[3][0] == "unattributed" and key in accounts:
            old = accounts[key]
            accounts[key] = (max(old[0], t), min(old[1], w["remaining"]), old[2])
            accepted[w["unit"]] = key
            continue
        accepted[w['unit']] = key
        if key not in accounts or accounts[key][0] < t:
            accounts[key] = (t, w['remaining'], x['id'])
        elif accounts[key][0] == t and accounts[key][1] != w['remaining']:
            accounts[key] = (t, None, None)  # no ordering within one second
    return accepted


def sums(accounts, relay=None):
    groups = {}
    for (_, unit, reported, _), (_, value, _) in accounts.items():
        if relay is None or reported == relay:
            groups.setdefault(unit, []).append(value)
    return {k: None if None in v else round(fsum(v), 10) for k, v in groups.items()}


def official_amounts(accounts, limits):
    """One snapshot shared by overview and insights. Never feed key limits into history."""
    spendable, locked, vendors = {}, {}, {}
    for key, caps in limits.items():
        name, unit, relay, _ = key
        if relay:
            continue
        stamp, credit, ident = accounts[key]
        amount = blocked = None
        if credit is not None:
            credit = max(0, credit)  # debt in one wallet cannot consume another wallet
            # Per-key budgets cap one branch. Shared limits cap the sum only once.
            branches = [c if isinstance(c, tuple) else (c, None) for c in caps if c is not None]
            shared = [budget for _, budget in branches if budget is not None]
            if key[3][0] == "unattributed":
                ceiling = min((c for c, _ in branches), default=0)
            else:
                ceiling = fsum(c for c, _ in branches)
                if shared:
                    ceiling = min(min(shared), ceiling)
            if ceiling >= credit or None not in caps:
                amount = min(credit, ceiling)
                blocked = credit - amount
        spendable[key] = (stamp, amount, ident)
        locked[key] = (stamp, blocked, ident)
        vendors.setdefault((name, unit), []).append(key)
    by_vendor = {}
    for (name, unit), keys in vendors.items():
        anonymous = [k for k in keys if k[3][0] == "unattributed"]
        ownership = {}
        if anonymous:
            count = sum(len(limits[k]) for k in anonymous)
            mixed = len(anonymous) < len(keys)
            if mixed:
                for k in anonymous:
                    del spendable[k], locked[k]
                keys = [k for k in keys if k in spendable]
                warning = f"另有 {count} 把可能同一账户，没算进来"
            else:
                warning = "归属未确认，按不同钱包余额估算；相同余额可能同一账户，只取一次较小值，不同步可能重复"
            ownership = dict(excluded_unattributed=count if mixed else 0, ownership_estimated=not mixed,
                             unattributed_count=count, warnings=[warning])
        by_vendor[name, unit] = dict(
            spendable=sums({k:spendable[k] for k in keys})[unit],
            official_locked=sums({k:locked[k] for k in keys})[unit],
            ownership=ownership, stamp=max(accounts[k][0] for k in keys))
    priced = len({ident for _, value, ident in spendable.values() if value is not None and value > 0})
    return sums(spendable), sums(locked), by_vendor, priced


def annotate(items, now=None):
    """Drops directory lines and adds item["view"]; returns the items and the whole-vault summary."""
    now = now or datetime.now(timezone.utc)
    kept = [x for x in items if not x.get("directory_entry")]
    counts = {s: 0 for s, _ in STATES}
    vendors, newest, accounts, flagships = {}, [], {}, 0
    limits = {}
    from quota.integration import at_snapshot
    for x in kept:
        if x.get("quota_view"):
            x["quota_view"] = at_snapshot(x["quota_view"], now)
        said = verdict(x, now)
        state, at = said["state"], said["at"]
        bal = balance(x)
        name = vendor(x)
        x["view"] = dict(said, balance=bal, vendor=name, history=history(x),
                         copy=bool(x.get("duplicate_of") and x["duplicate_of"] != x["id"]))
        rank = order_of(x, state, bal)
        x["view"]["rank"] = rank
        flagships += bool(x["view"]["flagship"])
        if x['kind'] == 'api_key':
            counts[state] += 1
        group = vendors.setdefault(name, dict(name=name, total=0, counts={s: 0 for s, _ in STATES}, money={}, best=rank))
        group["best"] = min(group["best"], rank)
        group["total"] += 1
        if x['kind'] == 'api_key':
            group["counts"][state] += 1
        types = group.setdefault("account_types", dict(paid=0, free=0, unknown=0))
        if x["kind"] == "api_key" and state != "dead":
            kind = x.get("quota_view", {}).get("account_type", {}).get("kind")
            types[kind if kind in types else "unknown"] += 1
        newest.append(at)
        if x['kind'] == 'api_key' and not self_reported(x):
            collect(accounts, x, x.get('quota') or {}, name, False, state, limits=limits)
    money, _, by_vendor, priced = official_amounts(accounts, limits)
    for (name, unit), values in by_vendor.items():
        vendors[name].update(values["ownership"])
        if values['spendable'] is None:
            vendors[name]['conflict'] = True
        else:
            vendors[name]['money'][unit] = values['spendable']
    order = sorted(vendors.values(), key=lambda g: (g["best"], -g["counts"]["good"], -g["total"], g["name"]))
    return kept, dict(total=len(kept), ai_total=sum(counts.values()), counts=counts, priced=priced, vendors=order, flagships=flagships,
                      money={u:v for u,v in money.items() if v is not None},  # legacy clients call toFixed
                      states=[list(s) for s in STATES], latest=latest(*newest),
                      **({'conflict': True} if None in money.values() else {}))

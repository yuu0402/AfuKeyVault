"""Encrypted extensions to the existing v1 rows; public projections are allowlists."""
import hashlib
from datetime import datetime, timedelta, timezone
import re
import account_usage
import asset_types
import secrets
import time
from urllib.parse import urlsplit

import secret_items
from usable import normalize, plan
from vault import HttpError
from vault_data import (PROVIDERS, MAX_ITEMS, PublicFields, VaultError, api_key, base_url,
                        dedup, label, model_status, public, quota)

DEFAULTS = dict(refresh_minutes=60, low_quota_percent=20, stale_days=30, expiry_days=14,
                mac_notify=True, daily_check=True, daily_hour=9)
RANGES = dict(refresh_minutes=(30, 1440), low_quota_percent=(0, 100), stale_days=(1, 3650), expiry_days=(0, 3650), daily_hour=(0, 23))
DOMESTIC = {
    "glm": ("open.bigmodel.cn", "api.z.ai"),
    "deepseek": ("api.deepseek.com",),
    "moonshot": ("api.moonshot.cn", "api.moonshot.ai", "api.kimi.com", "api.kimi.ai"),
    "qwen": ("dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com", "dashscope-us.aliyuncs.com",
             "coding.dashscope.aliyuncs.com", "dashscope-finance.aliyuncs.com"),
    "minimax": ("api.minimax.cn", "api.minimaxi.com", "api.minimax.io", "www.minimaxi.com", "www.minimax.io", "api.minimax.chat"),
    "qianfan": ("qianfan.baidubce.com", "aip.baidubce.com", "qianfan.bce.baidu.com"),
    "spark": ("spark-api-open.xf-yun.com", "spark-api.xf-yun.com", "spark-api-open.xfyun.cn",
              "spark-api.xfyun.cn",
              "maas-api.cn-huabei-1.xf-yun.com", "maas-api.xf-yun.com",
              "maas-api.xfyun.cn", "spark-api-open.xf-yun.com.cn"),
    "ark": ("ark.cn-beijing.volces.com", "ark.cn-shanghai.volces.com", "ark.cn-beijing.volcengineapi.com"),
    "hunyuan": ("api.hunyuan.cloud.tencent.com", "hunyuan.tencentcloudapi.com", "api.lkeap.cloud.tencent.com",
                "api.tokenhub.tencent.com", "tokenhub.tencentmaas.com"),
}
SUPPLIERS = PROVIDERS | DOMESTIC.keys() | {"gemini", "openrouter"}
OFFICIAL = {host: name for name, hosts in DOMESTIC.items() for host in hosts}
OFFICIAL.update({"openrouter.ai": "router", "api.siliconflow.cn": "silicon", "api.siliconflow.com": "silicon",
                 "api.anthropic.com": "Anthropic", "api.openai.com": "OpenAI", "fofa.info": "FOFA",
                 "generativelanguage.googleapis.com": "Gemini",
                 "api.groq.com": "Groq", "integrate.api.nvidia.com": "NVIDIA",
                 # Vendors with no balance API for ordinary keys; not relay panels.
                 "api.perplexity.ai": "Perplexity", "api.mistral.ai": "Mistral", "api.x.ai": "xAI",
                 "discovery-api.intern-ai.org.cn": "InternAI"})
PREFIXES = {"openrouter.ai": "/api/v1", "open.bigmodel.cn": "/api/paas/v4",
            "api.z.ai": "/api/paas/v4", "qianfan.baidubce.com": "/v2",
            "generativelanguage.googleapis.com": "/v1beta/openai", "api.groq.com": "/openai/v1"}


OFFICIAL.update({"us.api.x.ai": "xAI", "eu.api.x.ai": "xAI", "api.stepfun.com": "stepfun"})
OFFICIAL.update(dict.fromkeys(("cn-hongkong.dashscope.aliyuncs.com", "token-plan.cn-beijing.maas.aliyuncs.com",
                               "trial.cn-beijing.maas.aliyuncs.com", "trial.ap-southeast-1.maas.aliyuncs.com",
                               "trial.cn-hongkong.maas.aliyuncs.com"), "qwen"))
for region in ("us-east-1 us-east-2 us-west-1 us-west-2 ca-central-1 ca-west-1 sa-east-1 "
               "eu-central-1 eu-central-2 eu-west-1 eu-west-2 eu-west-3 eu-north-1 eu-south-1 eu-south-2 "
               "ap-northeast-1 ap-northeast-2 ap-northeast-3 ap-south-1 ap-south-2 ap-east-1 ap-east-2 "
               "ap-southeast-1 ap-southeast-2 ap-southeast-3 ap-southeast-4 ap-southeast-5 ap-southeast-7 "
               "us-gov-east-1 us-gov-west-1 me-south-1 me-central-1 il-central-1 af-south-1 cn-north-1 cn-northwest-1").split():
    suffix = "amazonaws.com.cn" if region.startswith("cn-") else "amazonaws.com"
    for service in ("bedrock", "bedrock-runtime", "bedrock-mantle"):
        OFFICIAL[f"{service}.{region}.{suffix}"] = "bedrock"
    if suffix == "amazonaws.com":
        OFFICIAL[f"bedrock-mantle.{region}.api.aws"] = "bedrock"


def official(host):
    return OFFICIAL.get(host)


def prefixes(host):
    vendor = official(host)
    if host == "tokenhub.tencentmaas.com":
        return ("/v1", "/plan/v3", "/plan/anthropic", "/plan/anthropic/v1")
    if host == "qianfan.baidubce.com":
        return ("/v2", "/v2/coding", "/v2/tokenplan/personal", "/v2/tokenplan/team",
                "/anthropic/tokenplan/personal", "/anthropic/tokenplan/team")
    if vendor == "qwen":
        if host == "coding.dashscope.aliyuncs.com":
            return ("/v1", "/apps/anthropic")
        return ("/compatible-mode/v1", "/api/v1", "/apps/anthropic")
    if vendor == "glm":
        return ("/api/paas/v4", "/api/coding/paas/v4", "/api/anthropic")
    if vendor == "ark":
        return ("/api/v3", "/api/coding/v3", "/api/coding", "/api/plan/v3", "/api/plan")
    if host in ("api.kimi.ai", "api.kimi.com"):
        return ("/v1", "/coding", "/coding/v1")
    if vendor == "minimax":
        return ("/v1", "/anthropic")
    if vendor == "spark":
        return ("/v1", "/v2")
    return (PREFIXES.get(host, "/v1"),)


def own_prefix(path):
    """A plain API path such as /openai/v1 or /api/anthropic: a few ordinary segments ending in a version or
    /anthropic, so an ordinary web page is never taken for an API; nothing that climbs or encodes."""
    return path != "/v1" and bool(re.fullmatch(
        r"(/[A-Za-z0-9][A-Za-z0-9._-]{0,39}){0,3}/(v\d{1,2}(beta\d?)?|anthropic)", path))


def api_prefix(row):
    choices = prefixes(site(row))
    path = urlsplit(row["base_url"]).path
    prefix = path if path in choices else choices[0]
    # A site that is not a known vendor is spoken to under the path its owner wrote.
    if path not in choices and not official(site(row)) and own_prefix(path.rstrip("/")):
        prefix = path.rstrip("/")
    if site(row) == "qianfan.baidubce.com":
        return prefix + "/v1" if prefix.startswith("/anthropic/") else prefix
    if official(site(row)) == "ark" and prefix == "/api/plan":
        return prefix + "/v1"
    return prefix + "/v1" if prefix.endswith(("/coding", "/anthropic")) else prefix


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stamp(value):
    if value is None:
        return None
    if type(value) is int and 0 < value <= 253402300799:
        return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds")
    if not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)", value):
        raise ValueError
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat(timespec="seconds")


def fail(status, code, detail):
    error = HttpError(status)
    error.code, error.detail = code, detail
    raise error


def require(ok, status=400):
    if not ok:
        raise HttpError(status)


def fields(body, allowed, required=()):
    require(isinstance(body, dict) and set(required) <= body.keys() <= set(allowed))


def site(row):
    return urlsplit(row["base_url"]).hostname or ""


def relay(row):
    # Routing and key presentation only. Never override the balance host allowlist.
    host = site(row)
    if host in ("api.x.ai", "us.api.x.ai", "eu.api.x.ai", "api.mistral.ai") or (
            official(host) not in (None, "router", "silicon")):
        return False  # A display override cannot turn a known official host into a relay.
    mode = row.get("key_type", "auto")
    if mode != "auto":
        return mode == "relay"
    if host == "openrouter.ai":
        return False
    return bool(host) or row.get("provider") in ("new-api", "one-api", "openrouter")


def protocol(row):
    if site(row) == "qianfan.baidubce.com" and api_prefix(row).startswith("/anthropic/"):
        return "anthropic"
    if site(row) == "api.anthropic.com" or api_prefix(row).endswith("/anthropic/v1"):
        return "anthropic"
    return "anthropic" if row["provider"] == "anthropic" else "openai"


PERPLEXITY_PATHS = ("/chat/completions", "/v1/responses")


def perplexity_cause(row, status, doc):
    """Perplexity's status alone cannot distinguish access, authentication and billing."""
    if (status not in (401, 402) or not isinstance(doc, dict) or not row or
            not row.get("base_url") or site(row).rstrip(".") != "api.perplexity.ai"):
        return None
    error = doc.get("error")
    fields = error if isinstance(error, dict) else {}
    if status == 402:
        message = fields.get("message") or doc.get("message") or doc.get("detail") or error
        if isinstance(message, str):
            if re.search(r"\brequires?\s+(?:usage\s+)?tier\s+\d+\b", message, re.I):
                return "not_open"
            if re.search(r"\binsufficient (?:API )?credits\b", message, re.I):
                return "arrears"
    if fields.get("type") == "insufficient_quota":
        return "arrears"
    return None


def chat_route(row, model):
    """Where a chat request for this model goes, and in which dialect."""
    if site(row) == "api.perplexity.ai":
        return ("/v1/responses", "responses") if "/" in model else ("/chat/completions", "openai")
    if protocol(row) == "anthropic":
        return api_prefix(row) + "/messages", "anthropic"
    return api_prefix(row) + "/chat/completions", "openai"


def routes(row):
    """Only for a vendor whose path depends on the model name; the App copies configs from this."""
    if site(row) != "api.perplexity.ai":
        return None
    return {name: dict(zip(("path", "style"), chat_route(row, sample))) for name, sample in
            (("plain", "sonar"), ("named", "vendor/model"))}


def canon(url, provider):
    if url == "":
        return ""
    require(isinstance(url, str))
    parts = urlsplit(url)
    prefix = parts.path.rstrip("/")
    host = parts.hostname or ""
    known = prefix in prefixes(host) or not official(host) and own_prefix(prefix)
    if prefix and prefix != "/v1" and known and url.endswith((prefix, prefix + "/")):
        root = base_url(url.rstrip("/")[:-len(prefix)], "")
        return root + prefix
    return base_url(url, provider)


def identity(row):
    # Private only. Never return this tuple or a stable key hash to clients.
    if row["kind"] == "api_key" and row["base_url"]:
        return site(row), api_prefix(row), protocol(row), row["key"]
    return dedup(row)


def duplicate_groups(items):
    groups = {}
    for r in items.values():
        if watchable(r):
            groups.setdefault(identity(r), []).append(r)
    result = {}
    for group in groups.values():
        if len(group) > 1:
            first = min(group, key=lambda r: (not watching(r), not testable(r), r["created_at"], r["id"]))
            result.update({r["id"]: first["id"] for r in group})
    return result


def archive_series(row):
    q = row.get("quota_v5") or {}
    if q.get("history"):
        series = dict(scope=row.get("history_unit", [q.get("unit"), q.get("kind"), row.get("quota_method")]),
                      history=q["history"])
        row["prior_series"] = row.get("prior_series", []) + [series]


def wallets(q):
    if q.get("vendor") != "deepseek":
        return []
    return [q] + [d for d in q.get("details", []) if d["name"] == "账户可用"]


def low_balance(q, percent):
    if q["state"] != "available" or q["unlimited"]:
        return False
    money = wallets(q)
    if money:
        return all(w.get("remaining") is not None and w["remaining"] < 1 for w in money)
    left, pct = q["remaining"], q["percent_left"]
    return ((pct is not None and pct < percent) or
            (left is not None and (left <= 0 or (q["unit"] in ("USD", "CNY") and left < 1))))


def obsolete(row):
    # V16 stored implicit dollars and inferred counts without provenance.
    q = row["quota_v5"]
    return not row.get("unit_verified") and (
        (row.get("quota_method") == "sub" and q.get("unit") == "USD") or
        (q.get("vendor") == "minimax" and q.get("unit") == "次"))


def blank_quota(state="unchecked", reason="还没有查询额度"):
    return dict(state=state, display={"unchecked": "未查询", "unsupported": "不支持查询",
                "unknown": "暂时查不到"}.get(state, ""), kind=None, unit=None, remaining=None,
                used=None, total=None, percent_left=None, unlimited=False, checked_at=None,
                expires_at=None, reason=reason, history=[])


def blank_probe():
    return dict(verdict="unchecked", summary="还没有检测", model="", checked_at=None, score=0,
                evidence=[], input_tokens=None, output_tokens=None, latency_ms=None, history=[])


QUOTA_DATA = ("quota_input", "quota_trials", "quota_signals", "quota_audit")


def quota_version(row):
    identity = (row["id"], probe_ticket(row), protocol(row), row.get("key_type", "auto"))
    return hashlib.sha256(repr(identity).encode()).hexdigest()


def require_version(row, body):
    if body.get("version") != quota_version(row):
        fail(409, "stale_version", "钥匙版本缺失或已改变，请刷新后重新确认。")


def bind_quota(row, *, writing=True):
    version = quota_version(row) if keyed(row) else None
    if not version or row.get("quota_binding") != version:
        for name in (*QUOTA_DATA, "quota_binding"):
            row.pop(name, None)
    if writing and version:
        row["quota_binding"] = version
    return version


def drop_unconfirmed(state):
    queue = state.get("ap69_queue", {})
    before = len(queue)
    for ident, entry in list(queue.items()):
        if not isinstance(entry, dict) or entry.get("confirm_paid") is not True:
            del queue[ident]
    return before != len(queue)


def upgrade(state):
    drop_unconfirmed(state)
    state.setdefault("settings", {})
    for k, value in DEFAULTS.items():
        state["settings"].setdefault(k, value)
    for k in ("alerts", "sources", "probe_budget"):
        state.setdefault(k, {})
    state.setdefault("last_daily_run", None)
    for row in state["items"].values():
        if row["kind"] == "api_key" and not row.get("base_url") and account_usage.vendor(row.get("key")) == "claude":
            # There is one place this token can go, and importing one already fills it in; older entries lack it.
            row["base_url"] = canon("https://" + account_usage.HOMES["claude"][0], row["provider"])
            if (row.get("health") or {}).get("state") == "missing_url":
                row.pop("health")
        if any(k in row for k in (*QUOTA_DATA, "quota_binding")):
            bind_quota(row, writing=False)
        account = row["kind"] == "account"
        row.setdefault("created_at", now())
        row.setdefault("updated_at", row["created_at"])
        for k, value in dict(tags=[], note="", last_used_at=None, expires_at=None,
                             models=[], egress=None, quota=quota(), models_status=model_status()).items():
            row.setdefault(k, value)
        if "quota_v5" not in row:
            q = row["quota"]
            if account:
                new = blank_quota("unsupported", "账号标签没有可查询的密钥")
            elif q["state"] == "available":
                new = blank_quota("available", "")
                new.update(display=q["display"], checked_at=q.get("last_success", {}).get("at"))
            elif q["state"] == "unsupported":
                new = blank_quota("unsupported", "旧版本没有查询这个站点的额度，请重新检查")
            elif row["models_status"].get("last_attempt_at"):
                new = blank_quota("unknown", "上次没查到额度，请重新检查")
            else:
                new = blank_quota()
            row["quota_v5"] = new
        if "probe_v5" not in row:
            p = row["probe_v5"] = blank_probe()
            old = row.get("probe")
            if old and not account:
                p.update(verdict={"符合": "match", "可疑": "suspect"}.get(old["state"], "insufficient"),
                         summary=old["why"], checked_at=old["at"])
                for k in ("input_tokens", "output_tokens", "latency_ms"):
                    p[k] = old.get(k)
        normalize(row)
        if keyed(row) and row.get("base_url") and site(row).rstrip(".") == "api.perplexity.ai":
            regrade_perplexity(state, row)
        absent = not account and not row["base_url"]
        row.setdefault("health", dict(state="missing_url" if absent else "unknown",
                                      detail="还没填地址" if absent else "还没检查", checked_at=None))
    secret_items.mirror(state)


def clean(value, privacy):
    if isinstance(value, list):
        return [clean(x, privacy) for x in value]
    if isinstance(value, dict):
        return {k: clean(v, privacy) for k, v in value.items()}
    return privacy.clean(value) if isinstance(value, str) else value


def watchable(row):
    host = site(row)
    blocked = ("fofa.info", "shodan.io", "quake.360.net")
    return (row["kind"] == "api_key" and bool(host) and row["provider"] != "fofa"
            and "assetapi" not in host.split(".")
            and not any(host == d or host.endswith("." + d) for d in blocked))


def ark_plan(row):
    url = urlsplit(row.get("base_url") or "")
    return official(url.hostname) == "ark" and url.path.rstrip("/") in prefixes(url.hostname)[1:]


def usage_only(row):
    url = urlsplit(row.get("base_url") or "")
    host = url.hostname
    if host in ("coding.dashscope.aliyuncs.com", "token-plan.cn-beijing.maas.aliyuncs.com"):
        return True
    if host == "tokenhub.tencentmaas.com":
        return url.path.startswith("/plan/")
    if host == "qianfan.baidubce.com":
        return url.path.startswith(("/v2/coding", "/v2/tokenplan/", "/anthropic/tokenplan/"))
    return ark_plan(row)


def testable(row):
    # Directory labels, account logins and imported CC profiles are never test targets.
    return row.get("source") == "v5" and watchable(row) and not usage_only(row)


def watching(row):
    # A directory link or an import alone never confers permission. A sign-in token is not watched as a key is, so no
    # list, model or paid test is ever asked with it unattended: only its usage is read (reads_usage).
    return testable(row) and row.get("watch", True) is True and not login_at_home(row)


def login_at_home(row):
    """Whose sign-in token this key is, when it is filed at that vendor's own address; else None."""
    who = account_usage.vendor(row["key"]) if watchable(row) and keyed(row) else None
    return who if who and site(row) == account_usage.HOMES[who][0] else None


def reads_usage(row):
    """Whether a sign-in token's usage is read without being asked. Imports leave every key unwatched and no page has a
    switch for it, so for this one free read only an "off" somebody really set counts."""
    return bool(login_at_home(row)) and (row.get("watch", True) is True or not row.get("watch_set"))


def shown(row):
    """The row as it stands now. Only a sign-in token's differs: its windows begin again between two readings."""
    if not login_at_home(row):
        return row
    return dict(row, quota_v5=account_usage.current(row["quota_v5"], account_usage.view(row, row["key"])))


def metrics(row):
    q = row["quota_v5"]
    samples = q["history"]
    result = dict(q, events=row.get("balance_events", []))
    legacy = obsolete(row)
    if legacy:
        result = dict(blank_quota("unknown", q.get("reason") or "旧记录未确认单位或次数含义，请刷新。"),
                      checked_at=q.get("checked_at"), events=result["events"],
                      stale=q.get("stale", False), expires_at=q.get("expires_at"))
    # A record from before the account balance was read holds the key's cap, not money. Never pass it on.
    if (site(row) == "openrouter.ai" and q["state"] == "available" and
            not (q.get("kind") == "spendable" and any(d.get("name") == "账户里剩的充值" for d in q.get("details", [])))):
        return dict(blank_quota("unknown", "这是旧记录，只有 Key 的上限；等下一次查余额。"), display="待刷新",
                    checked_at=q.get("checked_at"), events=result["events"], history=[],
                    manual_after=row.get("manual_after"))
    if samples:
        result["last_success_at"] = samples[-1]["at"]
    if row.get("manual_after"):
        result["manual_after"] = row["manual_after"]
    if row.get("retry_at"):
        result["retry_at"] = stamp(int(row["retry_at"]) + 1)
    if row.get("cooldown_until"):
        result["cooldown_until"] = stamp(int(row["cooldown_until"]))
    vendor = official(site(row))
    if vendor in DOMESTIC:
        result["vendor"] = vendor
        if not q.get("stale") and not q.get("vendor") and q.get("state") in ("unsupported", "unknown"):
            result.update(display="等待新版查询", reason="旧版未取得额度。请刷新或等待下一次自动查询。")
    if q.get("unit") == "站点额度":
        if q["state"] == "available" and not q.get("stale"):
            result["non_monetary"] = {k: q.get(k) for k in ("unit", "remaining", "used", "total")}
        # Preserve observation timestamps for old clients without exposing raw counts as money.
        stamps = [dict(at=h['at'], remaining=None, used=None) for h in samples]
        result.update(unit=None, remaining=None, used=None, total=None, history=stamps, percent_left=None,
                      today=None, delta=None, days=None)
        return result
    if legacy or not samples or not q.get("unit") or q["state"] != "available":
        return result
    pairs = [(datetime.fromisoformat(x["at"].replace("Z", "+00:00")).astimezone(), x)
             for x in samples if x.get("remaining") is not None]
    if len(pairs) < 2 or q.get("remaining") is None:
        return result
    # A reset is neither a top-up nor measured consumption. Keep the chart,
    # but estimate rates only from observations in the current window.
    if q.get("kind") == "allowance":
        for i in range(len(pairs) - 1, 0, -1):
            a, b = pairs[i - 1][1], pairs[i][1]
            if ((a.get("reset_at") and a["reset_at"] <= b["at"]) or
                    (a.get("reset_at") and b.get("reset_at") and a["reset_at"] != b["reset_at"]) or
                    b["remaining"] > a["remaining"]):
                pairs = pairs[i:]
                if len(pairs) < 2:
                    return result
                break
    today = datetime.now().astimezone().date()
    spent = daily = 0
    seen = False
    for (_, a), (t, b) in zip(pairs, pairs[1:]):
        # Prefer cumulative usage: a simultaneous deposit must not hide consumption.
        u, v = a.get("used"), b.get("used")
        cost = v - u if u is not None and v is not None and v >= u else max(0, a["remaining"] - b["remaining"])
        spent += cost
        if t.date() == today:
            daily += cost
            seen = True
    result["delta"] = round(pairs[-1][1]["remaining"] - pairs[-2][1]["remaining"], 9)
    if seen:
        result["today"] = round(daily, 9)
    elapsed = pairs[-1][0].timestamp() - pairs[0][0].timestamp()
    if spent > 0 and elapsed >= 3600:
        days = max(0, q["remaining"]) / spent * (elapsed / 86400)
        reset = q.get("reset_at")
        if not reset or days * 86400 < datetime.fromisoformat(reset).timestamp() - pairs[-1][0].timestamp():
            result["days"] = round(days, 2)
    return result


def transitions(before, row, prefs):
    def flags(r):
        q = r["quota_v5"]
        return {"失效": r["health"]["state"] == "error",
                "额度低": not obsolete(r) and low_balance(q, prefs["low_quota_percent"]),
                "疑似偷换": r["probe_v5"]["verdict"] in ("suspect", "swapped"),
                "余额查询失败": q["state"] in ("unknown", "unsupported")}
    prior = flags(before)
    for name, active in flags(row).items():
        if active == prior[name]:
            continue
        if not active and ((name == "失效" and row["health"]["state"] != "ok")
                or (name == "额度低" and row["quota_v5"]["state"] != "available")
                or (name == "疑似偷换" and row["probe_v5"]["verdict"] != "match")):
            continue
        text = name if active else {"失效":"已恢复", "额度低":"额度恢复", "疑似偷换":"核验恢复",
                                     "余额查询失败":"余额查询恢复"}[name]
        row["balance_events"] = (row.get("balance_events", []) + [dict(at=now(), text=text)])[-16:]


# One key, one day: how much fingerprinting it may be asked for. Each model costs two small requests.
FP_MODELS, FP_REQUESTS = 6, 30


def reserve_fingerprint(row, model):
    day = datetime.now().date().isoformat()
    held = row.get("fp_today") or {}
    if held.get("day") != day:
        held = dict(day=day, models=[], requests=0)
    models = held["models"] if model in held["models"] else held["models"] + [model]
    if len(models) > FP_MODELS or held["requests"] + 2 > FP_REQUESTS:
        fail(429, "fingerprint_cap", "这把钥匙今天最多识别 %d 个模型、共 %d 次请求，明天再试。" % (FP_MODELS, FP_REQUESTS))
    row["fp_today"] = dict(day=day, models=models, requests=held["requests"] + 2)


def probe_cred(row):
    """The credential, as a digest, for the automatic test's records to be tied to it. A stop belongs to this key at this
    address and to nothing else: renaming it, changing its class, provider or balance setting leaves it where it is."""
    return hashlib.sha256(("auto-probe:" + row["key"]).encode()).hexdigest()


def keyed(row):
    """An API key with a credential: the only kind of record the automatic test has anything to do with. An account label
    carries none, and every walk of the library leaves it out."""
    return row.get("kind") == "api_key" and bool(row.get("key"))


def probe_written(row):
    """The record with its address written one way: capitals in the host, the default port, a trailing dot and extra
    slashes say nothing about where a request goes. What a request is built from is then read off this."""
    path = re.sub(r"/{2,}", "/", urlsplit(row["base_url"]).path).rstrip("/")
    return dict(row, base_url="https://" + site(row).rstrip(".") + path)


def probe_url(row):
    """Where a request for this record really goes, whatever way the address was written: the same host, port and path
    prefix the sender builds (site, api_prefix), so the bare root and /v1 are one place, and so are capitals in the host,
    the default port and extra slashes. The protocol is not part of it."""
    written = probe_written(row)
    return "https://" + site(written) + api_prefix(written)


def probe_route(row, model):
    """The whole of where a chat request for this model goes, path and dialect. A success speaks for this and nothing
    wider: the same key at the same address, spoken to in another protocol, has not been tried."""
    written = probe_written(row)
    path, style = chat_route(written, model)
    return dict(endpoint="https://" + site(written) + path, protocol=style)


def probe_bind(row):
    return dict(cred=probe_cred(row), url=probe_url(row))


def probe_key(row):
    """The credential and that address as one digest: what a stop and an unsettled request are filed under."""
    bound = probe_bind(row)
    return hashlib.sha256((bound["cred"] + "\n" + bound["url"]).encode()).hexdigest()


def probe_ticket(row):
    """A queued confirmation also expires on a provider change or a key/address round trip."""
    parts = (probe_key(row), row["provider"], row.get("ap54_edition", 0))
    return hashlib.sha256(repr(parts).encode()).hexdigest()


def probe_mine(row, record):
    return keyed(row) and isinstance(record, dict) and record.get("cred") == probe_cred(row) and record.get("url") == probe_url(row)


# What a failed try seemed to say, in everyday words. It chooses nothing but the words.
SAID = {"arrears": "对方说欠费", "key_invalid": "对方说钥匙失效", "revoked": "对方说钥匙失效", "group_revoked": "对方说钥匙失效",
        "rate_limited": "对方说请求太频繁", "not_open": "对方说这个模型没开通", "no_model": "对方说这个模型没开通",
        "quota_daily": "对方说今天的额度用完了，明天再测", "free_only": "免费档的钥匙，旗舰模型额度为 0", "unclear": "对方返回了看不明白的错误"}
NOTE_FOR = 36 * 3600  # as long as a success is shown


def probe_note(row, on=False, now=None):
    """Why this key has no fresh test, in one line, or None. It is not a result and no light reads it."""
    if not on or probe_mine(row, row.get("ap54_stop")):
        return None
    now = time.time() if now is None else now
    note = row.get("ap54_note")
    return note.get("text") if probe_mine(row, note) and now - note.get("at", 0) < NOTE_FOR else None


def regrade_perplexity(state, row):
    """Reinterpret only the same credential, URL, model and attempt. No scheduling or I/O."""
    bound = probe_key(row)
    shape = (state.get("ap69_shapes") or {}).get(bound) or {}
    stop = (state.get("ap54_stops") or {}).get(bound)
    alive = row.get("alive") or {}
    try:
        stamp = datetime.fromisoformat(alive["at"].replace("Z", "+00:00"))
        verified = stamp.timestamp() if stamp.tzinfo and alive.get("ok") and (row.get("last_try") or {}).get("result") == "ok" else None
    except (KeyError, ValueError, AttributeError, OSError, OverflowError):
        verified = None
    for held in (stop, row.get("ap54_stop"), row.get("ap54_result")):
        if (not probe_mine(row, held) or held.get("ok") or held.get("pplx_checked") or
                held.get("cause") not in ("key_invalid", "arrears", "unclear", "quota_used")):
            continue
        at, model = held.get("at"), held.get("model")
        if not isinstance(at, (int, float)) or not isinstance(model, str) or not model:
            continue
        same = (isinstance(shape, dict) and shape.get("at") == at and shape.get("model") == model
                and shape.get("ok") is False)
        words = shape.get("words") if same else None
        words = words if isinstance(words, dict) else {}
        reason = str(held.get("reason") or "")
        status = shape.get("status") if same else held.get("status")
        if status is None:
            saved = re.match(r"\s*(?:HTTP\s*)?(4\d\d)\b", reason)
            if saved:
                status = int(saved[1])
            elif held["cause"] == "key_invalid":
                status = 401
        if words.get("type") in (None, "", "<hidden>"):
            label = re.search(r"\b(?:error\.)?type['\"]?\s*[:=]\s*['\"]?([a-zA-Z0-9_-]+)\b", reason)
            kind = label[1] if label else None
            if re.fullmatch(r"\s*(?:(?:HTTP\s*)?401\s*[:·-]?\s*)?insufficient_quota\s*", reason):
                kind = "insufficient_quota"
            words = dict(words, type=kind)
        cause = perplexity_cause(row, status, {"error": words, "message": reason})
        if (not cause and held["cause"] == "key_invalid" and status == 401 and not words.get("type")
                and words.get("code") in (None, "", 401, "401", "<hidden>")
                and verified is not None and verified >= int(at)):
            cause = "unconfirmed"
        if not cause or cause == held["cause"]:
            continue
        held.update(cause=cause, whole=cause != "not_open", pplx_checked=True,
                    reason=SAID.get(cause, "免费验钥匙通过，旧实测原因没确认"))
        if same:
            shape["cause"] = cause
        if cause == "not_open":
            closed = state.setdefault("ap54_closed", {}).setdefault(bound, {})
            closed[model] = max(at, closed.get(model, 0))
    if probe_mine(row, stop) and stop.get("pplx_checked"):
        row["ap54_stop"] = dict(stop)


def probe_view(row, on=False):
    """What the last test found, automatic or by hand, for the App to show on its own line. Anything but a success is
    "blocked": the automatic test is paused for it, until a clean test by hand or a change of key or address. `on` may be
    the table of requests still unsettled: while this record's is in it, no success is shown."""
    if not on:
        return None
    def stamp(t):
        return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    stop, found = row.get("ap54_stop"), row.get("ap54_result")
    held = stop if probe_mine(row, stop) else found if probe_mine(row, found) and not found.get("ok") else None
    if held is not None and isinstance(held.get("at"), (int, float)):
        cause = held.get("cause")
        view = dict(ok=False, model=held.get("model"), reason=SAID.get(cause) or held.get("reason") or "", blocked=True,
                    at=stamp(held["at"]), cause=cause)
        if cause == "not_open" and held.get("whole") is False and held.get("pplx_checked"):
            view.update(reason="这个模型没权限", blocked=False)
        return view
    if not probe_mine(row, found) or not isinstance(found.get("at"), (int, float)):
        return None
    out = on.get(probe_key(row)) if isinstance(on, dict) else None  # a request that left, or may have, not yet written back
    if out is not None and not (isinstance(out, dict) and out.get("leaving") is False) or \
            found.get("route") != probe_route(row, found.get("model") or ""):
        return None  # unsettled, or earned somewhere this record's requests no longer go
    return dict(ok=True, model=found.get("model"), reason="", blocked=False, at=stamp(found["at"]))


def note_changes(state):
    """A short history of each key: one line when what the free check says about it changes."""
    for row in state.get("items", {}).values():
        alive = row.get("alive")
        if not isinstance(alive, dict) or not alive.get("at"):
            continue
        seen = [bool(alive.get("ok")), alive.get("cause")]
        if row.get("logged") == seen:
            continue
        row["logged"] = seen
        words = "通过" if alive.get("ok") else report_words(alive.get("cause"))
        row["log"] = (row.get("log", []) + [dict(at=alive["at"], title="验钥匙（免费）", ok=seen[0], text=words)])[-12:]


def report_words(cause):
    import report
    return report.because(cause)


def item_view(row, cc, privacy, duplicates=None, probe=False):
    row = shown(row)
    view = public(row, privacy)
    require(view is not None, 409)
    if view.get("masked_key"):
        view["masked_key"] = "••••…" + view["masked_key"][-4:]
    view.update({k: row[k] for k in ("tags", "note", "created_at", "updated_at", "last_used_at",
                                     "expires_at", "health", "provider")})
    note = probe_note(row, probe)
    if note:
        view["auto_note"] = note
    duplicate = (duplicates or {}).get(row["id"])
    from gateway_api import public_flags
    view.update(**public_flags(row),
                protocol=protocol(row), is_relay=relay(row),
                api_base="https://" + site(row) + api_prefix(row) if watchable(row) else None,
                duplicate_of=duplicate, watch_requested=row.get("watch", row.get("source") == "v5"),
                key_type=row.get("key_type", "auto"),
                fingerprints=[{k: v for k, v in p.items() if not k.startswith("_")}
                              for p in row.get("fingerprints", []) if p.get("engine")] if relay(row) else [],
                authorization=None if relay(row) else row.get("authorization"),
                auto_models=[],
                quota=metrics(row), testable=testable(row), auto_model="", usable=row.get("usable"), routes=routes(row),
                alive=row.get("alive"), last_try=row.get("last_try"), auto_probe=probe_view(row, probe),
                stability=row.get("stability"), stability_plan=plan(row), size_limit=row.get("size_limit"),
                runs=row.get("runs", []), probe=row["probe_v5"], watch=watching(row) or reads_usage(row),
                fingerprint_today=row.get("fp_today") if (row.get("fp_today") or {}).get("day") ==
                datetime.now().date().isoformat() else None,
                has_balance_token=bool(row.get("balance_token")),
                in_use={app: cc[app]["item_id"] == row["id"] for app in ("claude", "codex")})
    view['membership'] = asset_types.membership(row)
    view["log"] = row.get("log", [])
    view.setdefault("account_status", dict(state="unknown", expires_at=None))
    if row["kind"] == "account":
        view["account_status"]["expires_at"] = (row.get("account_status") or {}).get("expires_at")
    from quota.integration import quota_view
    view["quota_view"] = quota_view(row)
    if login_at_home(row):
        view["account_usage"] = account_usage.view(row, row["key"])
        view["quota_view"] = account_usage.panel(view["quota_view"], view["account_usage"])
    return clean(view, privacy)


def edit(state, body, old=None):
    change = {"membership", "key_type", "balance_mode", "balance_scale", "balance_unit", "watch", "balance_token", "balance_user", "label", "provider", "base_url", "api_key", "tags", "note", "expires_at"}
    if old is None:
        fields(body, change | {"kind"}, {"label", "provider", "base_url", "api_key"})
        require(body.get("kind", "api_key") == "api_key")
        require(len(state["items"]) < MAX_ITEMS, 409)
        row = dict(id=secrets.token_hex(16), kind="api_key", source="v5", key=None, gateway_origin="manual")
    else:
        fields(body, change)
        require(body)
        require(old["kind"] != "account" or body.keys() <= {"label", "tags", "note", "expires_at", "membership"}, 409)
        row = old.copy()
    # What is new or changed; an old row can still be edited around what it already says.
    new = {k: body[k] for k in ("label", "base_url", "note", "tags", "provider")
           if k in body and (old is None or old.get(k) != body[k])}
    if new.get("provider") == "fofa" or secret_items.recon(
            new.get("label"), new.get("base_url"), *(new["tags"] if isinstance(new.get("tags"), list) else ()),
            content=(new.get("note"),)):
        secret_items.fail(409, "recon", secret_items.RECON_DETAIL)
    if isinstance(body.get('api_key'),str) and asset_types.NON_AI.search(body['api_key']):
        secret_items.fail(409,'non_model','请按其他钥匙类型保存。')
    row.update(body)
    row.pop('membership',None)
    require(row.get("key_type", "auto") in ("auto", "official", "relay"))
    require(isinstance(row["provider"], str) and row["provider"] in SUPPLIERS)
    row["label"] = label(row["label"])
    if "api_key" in row:
        row["key"] = api_key(row.pop("api_key"))
        # Re-entry in the personal editor is explicit, unlike a background import.
        row["source"] = "v5"
    if "base_url" in body or "provider" in body:
        row["base_url"] = canon(row["base_url"], row["provider"])
    if row.get("key_type") == "official" and not official(site(row)):
        fail(400, "official_host", "官方地址不在登记名单，请检查域名。")
    replaced = old and any(old[k] != row[k] for k in ("key", "base_url", "provider"))
    if replaced or "balance_token" in body or old and old.get("key_type", "auto") != row.get("key_type", "auto"):
        row.pop("owned", None); row.pop("gateway", None)
    if replaced:
        row.pop("response_rates", None)
    if replaced or "balance_token" in body:
        archive_series(row)
        for name in ("quota_input", "quota_signals", "quota_trials", "quota_audit", "balance_token", "balance_user", "balance_mode", "balance_unit", "balance_scale", "watch_at", "balance_events",
                     "asset_days", "quota_v5", "quota_method", "history_unit", "balance_route", "unit_verified", "cooldown_until", "retry_at", "manual_after", "panel", "wallet", "usable", "alive", "last_try", "verify_at", "stability", "size_limit"):
            row.pop(name, None)
        row["quota"] = quota()
    if "watch" in body:
        require(type(body["watch"]) is bool and row["kind"] == "api_key")
        if old is not None:
            row["watch_set"] = True
        if body["watch"] and row["base_url"]:
            require(testable(row) or (usage_only(row) and row.get("source") == "v5" and watchable(row)))
    if body.keys() & {"balance_mode", "balance_unit", "balance_scale"}:
        require(body.get("balance_token") and body.get("balance_mode", "self") in ("self", "dashboard"))
        row["balance_mode"] = body.get("balance_mode", "self")
        if body.keys() & {"balance_unit", "balance_scale"}:
            require(row["balance_mode"] == "self" and body.get("balance_unit") in ("CNY", "USD")
                    and type(body.get("balance_scale")) is int and 1 <= body["balance_scale"] <= 10**10)
            row.update(balance_unit=body["balance_unit"], balance_scale=body["balance_scale"])
    if "balance_user" in body:
        require("balance_token" in body and body["balance_token"] and
                isinstance(body["balance_user"], str) and re.fullmatch("[1-9][0-9]{0,17}", body["balance_user"]))
        row["balance_user"] = body["balance_user"]
    if "balance_token" in body and body["balance_token"] is not None:
        require(watchable(row) and not official(site(row)))
        row["balance_token"] = api_key(body["balance_token"])
        require(row["balance_token"] != row["key"])
    if "expires_at" in body:
        require(body["expires_at"] is None or isinstance(body["expires_at"], str))
        row["expires_at"] = stamp(body["expires_at"])
    if "tags" in body:
        require(isinstance(body["tags"], list) and len(body["tags"]) <= 24)
        row["tags"] = list(dict.fromkeys(label(x) for x in body["tags"]))
    if "note" in body:
        require(isinstance(body["note"], str) and len(body["note"]) <= 2000)
    if replaced:
        row.pop('manual_member',None)
    try:
        asset_types.metadata(row,body)
    except (ValueError, TypeError, OverflowError):
        raise HttpError(400) from None
    guard = PublicFields(state["items"].values(), [row])
    require(all(guard.safe(str(v)) for v in row.get('manual_member',{}).values()))
    require(all(guard.safe(x) for x in [row["label"], row["base_url"], row.get("note", ""), *row.get("tags", [])]))
    # Existing duplicates remain editable; reject only a new identity collision.
    if (not old or identity(old) != identity(row)) and any(
            r["id"] != row["id"] and identity(r) == identity(row) for r in state["items"].values()):
        fail(409, "duplicate", "这把钥匙已经在库里了。")
    if replaced or old and old.get("key_type", "auto") != row.get("key_type", "auto"):
        for key in ("fp_backoff", "fingerprints", "authorization", "auto_models", "auto_model", "runs", "probe", "probe_v5", "health"):
            row.pop(key, None)
    if old and any(old[k] != row[k] for k in ("key", "base_url")):
        row["ap54_edition"] = row.get("ap54_edition", 0) + 1  # an earlier confirmation was about something else
    if replaced:
        state.get("ap69_queue", {}).pop(row["id"], None)
        row.update(egress=None, models=[], models_status=model_status(), quota=quota())
        for key in ("quota_input", "quota_signals", "quota_trials", "quota_audit", "runs", "auto_model", "probe_v5", "probe", "asset_days", "quota_v5", "quota_method", "health", "auth_style", "usable",
                    "stability", "size_limit", "alive", "last_try", "verify_at"):
            row.pop(key, None)
    row["updated_at"] = now()
    state["items"][row["id"]] = row
    upgrade(state)
    return row


def alerts(state, at, *, include_sources=True):
    settings, prior, current, fresh = state["settings"], state["alerts"], {}, []
    clock = datetime.fromisoformat(at)

    def add(r, kind, title, detail, severity="warn", band=1):
        source = kind.startswith("source_")
        ident = kind + ":" + r["id"]
        prev = prior.get(ident, {})
        same = prev.get("band") == band
        item = dict(id=ident, kind=kind, severity=severity, item_id=r.get("item_id") if source else r["id"],
                    source_id=r["id"] if source else None, title="「" + r["label"] + "」" + title,
                    detail=detail, at=prev["at"] if same else at, band=band,
                    dismissed=same and prev["dismissed"])
        if not same and severity != "info":
            fresh.append(ident)
        current[ident] = item

    for row in state["items"].values():
        row = shown(row)
        q, probe, health = row["quota_v5"], row["probe_v5"], row["health"]
        pct, left = q["percent_left"], q["remaining"]
        if not obsolete(row) and low_balance(q, settings["low_quota_percent"]):
            low = pct is not None and pct < settings["low_quota_percent"]
            tiny = left is not None and (left <= 0 or (q["unit"] in ("USD", "CNY") and left < 1))
            if wallets(q):
                tiny = True
                left = max(w["remaining"] for w in wallets(q))
            if low or tiny:
                add(row, "low_quota", "额度只剩 %g%%" % pct if low else "额度快用完了", q["display"],
                    "critical" if tiny or pct <= 5 else "warn",
                    "empty" if left is not None and left <= 0 else "tiny" if tiny else int(pct // 5))
        dates = [x for x in (row["expires_at"], q["expires_at"]) if x]
        if dates and not row.get('manual_member'):
            delta = datetime.fromisoformat(min(dates)) - clock
            if delta <= timedelta(days=settings["expiry_days"]):
                add(row, "expiring", "已到期" if delta.days < 0 else "快到期了", "到期时间：" + min(dates),
                    "critical" if delta.days <= 1 else "warn", [min(dates), min(2, max(-1, delta.days))])
        used = row["last_used_at"] or row["created_at"]
        if (clock - datetime.fromisoformat(used)).days >= settings["stale_days"]:
            add(row, "stale", "很久没用了", "上次使用或添加：" + used, "info", used)
        if probe["verdict"] in ("swapped", "suspect"):
            add(row, probe["verdict"], "模型可能不对", probe["summary"],
                "critical" if probe["verdict"] == "swapped" else "warn", probe["model"])
        if health["state"] in ("missing_url", "error"):
            add(row, health["state"], "还没填地址" if health["state"] == "missing_url" else "检查失败",
                health["detail"], "warn" if health["state"] == "missing_url" else "critical", health["detail"])
    for r in state.get("secrets", {}).values():
        seen = r.get("check")
        if seen and not seen["ok"] and seen["cause"] != "quota_daily":
            add(r, "error", "没通过检查", seen["reason"], "critical", seen["reason"])
    for r in (*state.get('secrets',{}).values(), *state['items'].values()):
        member = asset_types.membership(secret_items.shown(r) if r["kind"] in asset_types.TITLES else shown(r))
        expiry = member['expires_at']
        if expiry and (r['kind'] in asset_types.TITLES or r.get('manual_member')):
            delta = datetime.fromisoformat(expiry.replace('Z','+00:00')) - clock
            window = 'expired' if delta <= timedelta(0) else '7d' if delta <= timedelta(days=7) else '30d'
            if delta <= timedelta(days=30):
                add(r,'expiring',{'expired':'已到期','7d':'将在 7 天内到期','30d':'将在 30 天内到期'}[window],
                    '到期时间：'+expiry[:10], 'warn' if window=='30d' else 'critical', [expiry,window])
                current['expiring:'+r['id']]['window'] = window
        left,total = member['remaining'],member['total']
        if member['sources'].get('remaining')=='official' and r['kind']=='api_key':
            continue  # native AI balance alert above
        reset = member['resets_at']
        if reset and datetime.fromisoformat(reset.replace('Z','+00:00')) <= clock:
            continue
        if left is not None and (left==0 or total and left*100 <= total*settings['low_quota_percent']):
            add(r,'low_quota','额度快用完了','剩余 '+str(left)+(member['unit'] or ''),
                'critical' if left==0 else 'warn', [reset, left==0])
    if include_sources:
        for src in state["sources"].values():
            if src["state"] == "error":
                add(src, "source_error", "同步失败", src["detail"])
            if src["changed_at"]:
                add(src, "source_changed", "内容有变动", "已保存更新后的内容", band=src["fingerprint"])
    visible = [{k: v for k, v in a.items() if k not in ("band", "dismissed")}
               for a in current.values() if not a["dismissed"]]
    if not include_sources:
        # Preserve archived dismissals without displaying or notifying about sources.
        current.update((k, v) for k, v in prior.items() if v.get("source_id"))
    state["alerts"] = current
    return visible, fresh

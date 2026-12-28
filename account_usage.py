"""How much of its windows an account sign-in token (Claude, Codex) has used, read from the vendor itself.

The two requests are the ones cc-switch sends (src-tauri/src/services/subscription.rs: query_claude_quota and
query_codex_usage; sub2api asks the same addresses). Only read: a token is never renewed and nobody is signed in again,
because renewing would sign the owner out wherever that login is in use. Nothing here does I/O or logs, and no
vendor's words are kept: what leaves this module is numbers, times and our own sentences.
"""
from base64 import urlsafe_b64decode
from datetime import datetime, timezone
from hashlib import sha256
from email.utils import parsedate_to_datetime
import json
import math
import re

# vendor: (the only host its token may go to, the usage address there)
HOMES = {"claude": ("api.anthropic.com", "/api/oauth/usage"), "codex": ("chatgpt.com", "/backend-api/wham/usage")}
NAMES = {"claude": "Claude", "codex": "Codex"}
PATHS = frozenset(path for _, path in HOMES.values())
EVERY = 3600          # never on its own more often than this, whatever the balance setting says
RETIRED = 86400       # a sign-in that has ended does not come back by itself; look once a day
BY_HAND = 300         # a tap within this long of the last request, answered or not, does not ask again
BUSY = 900            # "too many requests" without a time of its own
CALENDAR = 253402300000  # the last time a date can say: for what is shown, never for how long to wait
PROVEN = 86400        # how long a good reading speaks for the sign-in while later ones do not get through

SAID = {"ok": "登录有效", "login_expired": "登录过期了，要在原来的地方重新登录，再把新的令牌存进来",
        "rate_limited": "官方说请求太频繁", "refused": "官方拒绝了这次查询，可能是网络出口或权限的问题，不能说明登录失效",
        "no_scope": "这种登录令牌只能用来对话，官方不让它查用量", "unreadable": "官方回的内容看不懂",
        "unsent": "没连上官方（本机网络或代理没通）", "temporary": "官方临时没给结果"}
SETTLED = ("ok", "login_expired", "no_scope")  # an answer about the sign-in itself; only another one takes its place
ENDED = re.compile(r"token[_ ](?:has (?:been )?|is |was )?(?:revoked|expired|invalidated)")
MODELS = ("fable", "opus", "sonnet")

JWT = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
CLAUDE = re.compile(r"sk-ant-oat[A-Za-z0-9_-]{12,}")
RENEWAL = re.compile(r"\brt[._][A-Za-z0-9_-]{20,}|\bsk-ant-ort[A-Za-z0-9_-]{12,}")


def claims(token):
    """What a ChatGPT access token says about itself, or None. The id token beside it is made out to the app, not to the
    API, and is never sent. Used to recognise a token; the address it goes to is ours, not read from it."""
    if not isinstance(token, str) or not JWT.fullmatch(token):
        return None
    try:
        body = token.split(".")[1]
        said = json.loads(urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        aud, auth = said.get("aud"), said.get("https://api.openai.com/auth")
        if (str(said.get("iss")).rstrip("/") == "https://auth.openai.com" and isinstance(auth, dict) and
                "https://api.openai.com/v1" in (aud if isinstance(aud, list) else [aud])):
            return said
    except (ValueError, AttributeError, RecursionError):
        pass
    return None


def vendor(token):
    """Whose sign-in token this is, or None for anything else."""
    if not isinstance(token, str):
        return None
    if token.lower().startswith("sk-ant-oat"):
        return "claude"
    return "codex" if claims(token) else None


def ends(token):
    """When a ChatGPT token says it ends; a Claude one does not say."""
    until = (claims(token) or {}).get("exp")
    return until if type(until) in (int, float) and 0 < until < 4e9 else None


def find(text):
    """The one sign-in token in what was stored, be it the bare token or a whole auth.json; None when there is none, or
    when there are two vendors and no telling which is meant. Of several from one vendor, the one that lasts longest."""
    if not isinstance(text, str):
        return None
    found = CLAUDE.findall(text) + [t for t in JWT.findall(text) if claims(t)]
    if len({vendor(t) for t in found}) != 1:
        return None
    return max(found, key=lambda t: ends(t) or 0)


def request(token):
    """(host, path, headers), as cc-switch sends them."""
    who = vendor(token)
    host, path = HOMES[who]
    headers = {"Authorization": "Bearer " + token}
    if who == "claude":
        headers["anthropic-beta"] = "oauth-2025-04-20"
    else:
        headers["User-Agent"] = "codex-cli"
        account = claims(token)["https://api.openai.com/auth"].get("chatgpt_account_id")
        if isinstance(account, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", account):
            headers["ChatGPT-Account-Id"] = account
    return host, path, headers


# ---------- reading a reply ----------

def _stamp(value):
    try:
        when = (datetime.fromtimestamp(value, timezone.utc) if type(value) in (int, float) else
                datetime.fromisoformat(value.replace("Z", "+00:00")))
        return when.astimezone(timezone.utc).isoformat(timespec="seconds") if when.tzinfo else None
    except (AttributeError, TypeError, ValueError, OverflowError, OSError):
        return None


def _window(ident, name, used, resets, model=False):
    """One window, or None when the vendor gave no usable figure for it."""
    if type(used) not in (int, float) or not math.isfinite(used) or used < 0:
        return None
    return dict(id=ident, name=name, used=round(min(100, used), 2), resets_at=_stamp(resets), model=model)


def _claude(doc):
    out = []
    for ident, name in (("five_hour", "5 小时"), ("seven_day", "7 天")):
        w = doc.get(ident)
        out.append(_window(ident, name, w.get("utilization"), w.get("resets_at")) if isinstance(w, dict) else None)
    own = {}
    for model in MODELS:
        w = doc.get("seven_day_" + model)
        if isinstance(w, dict):
            own[model] = _window("seven_day_" + model, "7 天 · " + model.capitalize(), w.get("utilization"), w.get("resets_at"), True)
    # The newer shape of the same thing takes its place; a limit on one surface only is not the model's.
    limits = doc.get("limits")
    for w in limits[:64] if isinstance(limits, list) else []:
        scope = w.get("scope") if isinstance(w, dict) else None
        if not isinstance(scope, dict) or (w.get("kind"), w.get("group"), scope.get("surface")) != ("weekly_scoped", "weekly", None):
            continue
        model = str((scope.get("model") if isinstance(scope.get("model"), dict) else {}).get("display_name")).strip().lower()
        fresh = _window("seven_day_" + model, "7 天 · " + model.capitalize(), w.get("percent"), w.get("resets_at"), True)
        if model in MODELS and fresh:
            own[model] = fresh
    return [w for w in out + [own.get(m) for m in MODELS] if w], None, bool(doc.keys() & {"five_hour", "seven_day", "limits"})


PLANS = {"free": "Free", "go": "Go", "plus": "Plus", "prolite": "Pro 100", "pro": "Pro 200", "promax": "Pro 500",
         "team": "Business", "self_serve_business_usage_based": "Business", "self_serve_business_prolite": "Business Premium",
         "business": "Enterprise", "ent26": "Enterprise", "enterprise": "Enterprise", "edu": "Edu", "edu_plus": "Edu Plus", "edu_pro": "Edu Pro"}
SPANS = {18000: ("five_hour", "5 小时"), 604800: ("seven_day", "每周"), 2592000: ("thirty_day", "30 天")}


def _codex(doc):
    out, rate = [], doc.get("rate_limit")
    for slot in ("primary_window", "secondary_window"):
        w = rate.get(slot) if isinstance(rate, dict) else None
        span = w.get("limit_window_seconds") if isinstance(w, dict) else None
        if type(span) is not int or span < 3600:
            continue
        ident, name = SPANS.get(span) or ("%d_hour" % (span // 3600), "%d 天" % (span // 86400) if span >= 86400 else "%d 小时" % (span // 3600))
        used = w.get("used_percent")
        # Untouched, the vendor sends "now plus the whole window", which is no reset at all.
        out.append(_window(ident, name, used, w.get("reset_at") if used else None))
    return [w for w in out if w], PLANS.get(str(doc.get("plan_type")).strip().lower()), "rate_limit" in doc


def understand(who, status, doc):
    """(cause, windows, plan). Only a plain "this sign-in is over" counts as expired: a 403 can be the network's exit."""
    doc = doc if isinstance(doc, dict) else {}
    if status == 200:
        windows, plan, known = (_claude if who == "claude" else _codex)(doc)
        return ("ok" if known else "unreadable"), windows, plan
    words = json.dumps(doc, ensure_ascii=False)[:4000].lower()
    if status == 401 or status == 403 and ENDED.search(words):
        return "login_expired", [], None
    if status == 403 and "scope" in words:
        return "no_scope", [], None
    return {429: "rate_limited", 402: "refused", 403: "refused"}.get(status, "temporary"), [], None


def retry_after(value, now):
    """Seconds the vendor asks to be left alone, from its Retry-After: a number of them, however it is written, or a date."""
    try:
        if re.fullmatch("[0-9]+", value):
            return int(value)
        when = parsedate_to_datetime(value)
        return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp() - now
    except (AttributeError, TypeError, ValueError, IndexError, OverflowError):
        return None


# ---------- what is kept, and what is shown ----------

def mark(token):
    return sha256(("account-usage:" + token).encode()).hexdigest()[:16]


def keep(row, token, cause, windows, plan, moment, retry=None):
    """Write the outcome onto the row. `cause` is how the last request went, `standing` the last answer about the sign-in
    itself: one that did not get through leaves that, the last good figures and their time as they were. `asked` and
    `retry` are what the next request is measured by, so they stay as exact as they came; `at` is for showing."""
    old, at = held(row, token) or {}, _stamp(moment)
    new = dict(vendor=vendor(token), token=mark(token), cause=cause, at=at, standing=cause if cause in SETTLED else old.get("standing"),
               asked=moment if cause != "unsent" else old.get("asked", 0))  # what never left was not asked
    if cause == "ok":
        new.update(windows=windows, plan=plan, ok_at=at)
    elif new["standing"] == "ok":
        new.update({k: old[k] for k in ("windows", "plan", "ok_at")})
    if cause == "rate_limited":
        new["retry"] = max(60, retry or BUSY)
    row["account_usage"] = new
    return new


def held(row, token):
    """The record, if it is about this very token: a changed one starts from nothing."""
    kept = row.get("account_usage")
    return kept if isinstance(kept, dict) and kept.get("token") == mark(token) else None


# ---------- whose turn it is ----------
# A sign-in may be kept in several entries. The vendor sees one token, so there is one record of when it was asked and how
# long it is to be left alone, beside the entries (state["account_usage"], by mark); an entry's own copy is for showing.

def _entry(state, token):
    entry = state.get("account_usage", {}).get(mark(token)) or {}
    return entry, entry.get("kept") or {}


def _since(state, token, moment):
    """(seconds since it was last asked, seconds still to go of the wait the vendor asked for)."""
    entry, kept = _entry(state, token)
    since = moment - max(kept.get("asked", 0), entry.get("sent", 0))
    gone, retry = moment - kept.get("asked", 0), kept.get("retry", 0)
    told = max(1, math.ceil(retry - math.floor(gone))) if gone < retry else 0
    return (since if since > -5 else moment), told  # asked in the future: the clock was set back since


def by_hand(state, token, moment):
    """Seconds a tap has to wait, 0 when it may ask now. A Claude token has the keys' own allowance on top, once a day."""
    since, told = _since(state, token, moment)
    # Whole seconds of what has gone by, taken off: never less than is really left, and a number of any length stays one.
    return max(BY_HAND - math.floor(since) if since < BY_HAND else 0, told)


def unattended(state, token, moment, seconds):
    """Whether the timer may ask now, for any entry. `seconds` is the owner's own setting."""
    since, told = _since(state, token, moment)
    standing = _entry(state, token)[1].get("standing")
    return since >= max(seconds, RETIRED if standing in ("login_expired", "no_scope") else EVERY) and not told


def leave(state, token, moment):
    """Written down before anything is sent."""
    state.setdefault("account_usage", {}).setdefault(mark(token), {})["sent"] = moment


def back(state, token, kept=None):
    """How it went, for every entry that holds the token; without a record, nothing was asked after all."""
    entry = state.setdefault("account_usage", {}).setdefault(mark(token), {})
    entry.pop("sent", None)
    if kept:
        entry["kept"] = kept


def mirror(state, entries, moment):
    """Give each (row, token) what is known about its token, and drop what is about no entry any more once its time is up."""
    book, used = state.get("account_usage") or {}, set()
    for row, token in entries:
        used.add(mark(token))
        kept = (book.get(mark(token)) or {}).get("kept")
        if kept:
            row["account_usage"] = kept
        else:
            row.pop("account_usage", None)
    for name in set(book) - used:
        kept = book[name].get("kept") or {}
        if moment - max(kept.get("asked", 0), book[name].get("sent", 0)) > RETIRED and moment - kept.get("asked", 0) >= kept.get("retry", 0):
            del book[name]


def _when(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        return None


def clock(value, now):
    """14:05, or 12-28 14:05 on another day, in this Mac's own time."""
    t, today = _when(value).astimezone(), now.astimezone()
    return t.strftime("%H:%M" if t.date() == today.date() else "%m-%d %H:%M")


def view(row, token, now=None):
    """The public side: one of ok / expired / waiting, why in plain words, and each window the vendor gave. A token that
    says when it ends needs nobody asked to be over."""
    now = now or datetime.now(timezone.utc)
    kept, who, until = held(row, token) or {}, vendor(token), _stamp(ends(token))
    cause, standing, good = kept.get("cause"), kept.get("standing"), _when(kept.get("ok_at"))
    windows = []
    for w in kept.get("windows") or []:
        reset = _when(w["resets_at"])
        one = dict(id=w["id"], name=w["name"], model=w["model"], unit="%", limit=100)
        if reset and reset <= now:
            one["reset_passed"] = True  # a new window has begun and nobody has asked about it yet
        else:
            one.update(used=w["used"], remaining=round(100 - w["used"], 2))
            if reset:
                one["resets_at"] = w["resets_at"]
        windows.append(one)
    over = [t for t in (_when(until), _when(row.get("expires_at"))) if t and t.tzinfo and t <= now and not (good and good > t)]
    if standing == "login_expired" or over:
        state, word, reason, windows, cause = "expired", "登录过期", SAID["login_expired"], [], "login_expired"
    elif standing == "no_scope":
        state, word, reason, cause = "waiting", "未测出", SAID["no_scope"], "no_scope"
    elif good and (now - good).total_seconds() < PROVEN:
        state, word = "ok", "能用"
        full = [w for w in windows if w.get("remaining") == 0 and not w["model"]]
        reason = SAID["ok"] + ("，" + summary(windows) if summary(windows) else "，官方这次没给用量数字" if not windows else "")
        if full:
            last = max(full, key=lambda w: w.get("resets_at") or "")
            reason = "登录有效，但%s的额度用完了" % last["name"] + ("，%s 恢复" % clock(last["resets_at"], now) if last.get("resets_at") else "")
        if cause != "ok":
            reason += "。刚才没查成：%s，数字是 %s 查的" % (SAID[cause], clock(kept["ok_at"], now))
    else:
        state, word = "waiting", "未测出"
        reason = SAID[cause] + "，稍后自动再查" if cause else "还没查过用量，稍后自动查"
        if good:
            reason += "；上次查成是 %s" % clock(kept["ok_at"], now)
    out = dict(vendor=who, name=NAMES[who], state=state, word=word, cause=cause or "", reason=reason, windows=windows,
               stale=bool(windows) and cause != "ok", checked_at=kept.get("at"), last_success_at=kept.get("ok_at"))
    for k, v in (("plan", kept.get("plan")), ("login_ends_at", until)):
        if v:
            out[k] = v
    return out


def tightest(windows):
    """The window that runs out first. One model's own limit does not stop the others."""
    left = [w for w in windows if "remaining" in w]
    return min([w for w in left if not w["model"]] or left, key=lambda w: w["remaining"], default=None)


def summary(windows):
    return "，".join("%s已用 %g%%" % (w["name"], w["used"]) for w in windows if "used" in w)


def balance(seen, now=None):
    """The same in the shape every other balance has (report.balance)."""
    now = now or datetime.now(timezone.utc)
    lines = [[w["name"], "已重置，等下次查" if w.get("reset_passed") else "已用 %g%%" % w["used"] +
              ("，%s 重置" % clock(w["resets_at"], now) if w.get("resets_at") else "")] for w in seen["windows"]]
    text = summary(seen["windows"]) or (seen["word"] if seen["state"] == "expired" else "已重置，等下次查" if lines else "还没查到用量")
    return dict(state="stale" if lines and seen["stale"] else "ok" if lines else "none" if seen["state"] == "expired" else "wait",
                text=text, note=seen["reason"], at=(seen["last_success_at"] if lines else seen["checked_at"]) or "",
                money=None, unit=None, lines=lines)


def panel(blank, seen):
    """The same in the shape of quota_view, so the page that shows a coding plan shows this too."""
    parts = [dict(name=w["name"], unit="%", remaining=w["remaining"], used=w["used"], total=100.0,
                  reset_at=w.get("resets_at"), expires_at=None) for w in seen["windows"] if "used" in w]
    least = tightest(seen["windows"])
    out = dict(blank, parts=parts, checked_at=seen["last_success_at"] or seen["checked_at"], unconfirmed=False, warnings=[], needs=None,
               estimated=False, grade="A" if parts else "C", spendable=None, bound_by=None, headline=seen["reason"])
    if least and not seen["stale"]:
        out.update(bound_by=least["name"], spendable=dict(value=least["remaining"], unit="%"),
                   headline="%s还剩 %g %%" % (least["name"], least["remaining"]))
    return out


def member(seen):
    """The window that runs out first, of those still running, as the entry's official allowance (asset_types.membership)."""
    out = dict(tier=seen["plan"]) if seen.get("plan") else {}
    w = tightest([w for w in seen["windows"] if not w["model"]]) if seen["state"] == "ok" else None
    if w:
        out.update(used=w["used"], remaining=w["remaining"], total=100, unit="%")
        if w.get("resets_at"):
            out["resets_at"] = w["resets_at"]
    return dict(out, checked_at=seen["last_success_at"]) if out else {}


def current(q, seen):
    """A stored balance (quota_v5) as it stands now: from the last reading, whichever entry it was made for, and without
    the windows that have begun again since."""
    if not seen["checked_at"]:
        return q
    left = [w for w in seen["windows"] if "used" in w]
    least = tightest(left)
    q = dict(q, checked_at=seen["checked_at"], stale=False)
    if seen["state"] != "ok" or seen["stale"] or not least:
        say = seen["word"] if seen["state"] != "ok" else "刚才没查成" if seen["cause"] != "ok" else "已重置，等下次查" if seen["windows"] else "官方没给数字"
        return dict(q, state="unknown", display=say, reason=seen["reason"], cause=seen["cause"],
                    remaining=None, used=None, total=None, percent_left=None, reset_at=None, details=[])
    parts = [dict(name=w["name"], unit="%", remaining=w["remaining"], used=w["used"], total=100, reset_at=w.get("resets_at"))
             for w in [least] + [w for w in left if w is not least]]
    q.pop("cause", None)
    return dict(q, state="available", kind="allowance", unlimited=False, reason="", **parts[0], details=parts[1:], percent_left=least["remaining"], display="剩 %g%%" % least["remaining"])

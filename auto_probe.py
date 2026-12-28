"""One short test chat per key: automatic for a key whose balance cannot be read, or asked for by the owner.

Automatic (off unless the owner switches it on here): one request per key and day. A clean success shows the key as
working. Anything else at all (arrears, a limit, a model not to be had, a dead key, noise, a timeout, a result that was
never written) pauses the automatic test for this key at this address; a clean success from a test by hand, or a change
of the key's credential or address, ends the pause.

By hand ("立即实测" on a key's page, "全部实测" on the library page, `sweep` here): works whatever the switch, the pause or
the day's one say. It goes into a queue kept in the vault, which the running service works through, one request per
domain per five minutes, at most 100 a day.

What a reply seems to say decides only the words and the colour on screen. Records with no API key are left out.

    python3 auto_probe.py status | plan | on | off | sweep-plan | sweep --confirm-paid

`on` and `off` change the switch and nothing else; the App cannot reach it. `sweep` queues one test for every key whose
balance cannot be read; `sweep-plan` only says which and how long."""
import hashlib
import re
import secrets
import sys
import threading
import time
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from time import monotonic

from usable import CAUSES, CODES, NOT_CHAT, direct_site
from v5_checks import HTTPS, Call, complete
import flagship
from v5_state import SAID, drop_unconfirmed, duplicate_groups, keyed, obsolete, probe_bind, probe_cred, probe_key, probe_ticket, probe_mine, probe_route, probe_url, site, testable, upgrade, watching, official
from vault_data import MODEL, PublicFields
from vault_upstream import RefreshGuard
import v5_checks

# What a failed reply said about limits, kept for working out what it was about: the error's own words with anything key-like
# blacked out, and the names and values of the headers that speak of rates and limits. Nothing else of a reply is kept.
_HEADS = threading.local()
LIMIT_HEAD = re.compile(r"rate|retry|limit|remain|reset|quota|window", re.I)


def blacked(text, *secrets_):
    """Text with every key-like run (20 or more of the characters keys are made of), and each given secret, hidden."""
    text = str(text)
    for value in secrets_:
        if value and len(value) >= 4:
            text = text.replace(value, "<hidden>")
    return re.sub(r"[A-Za-z0-9_\-.]{20,}", "<hidden>", text)[:300]


def _watching_heads(make):
    """A transport that gives the same connection, remembering the limit headers of each reply to this thread."""
    def connect(*args, **kwargs):
        conn = make(*args, **kwargs)
        reply = conn.getresponse

        def getresponse(*a, **k):
            got = reply(*a, **k)
            if getattr(_HEADS, "on", False):
                try:
                    _HEADS.seen = {str(k): blacked(v) for k, v in got.getheaders() if LIMIT_HEAD.search(str(k))}
                except Exception:
                    _HEADS.seen = {}
            return got
        conn.getresponse = getresponse
        return conn
    connect.wrapped = make
    return connect


if not hasattr(v5_checks.provider_https, "wrapped"):
    v5_checks.provider_https = _watching_heads(v5_checks.provider_https)

PROMPT = "1+1 等于几？只回数字。"
OUTPUT = 32               # enough to say something visible
ROOM = 512                # a ceiling, not a cost: flagship models think before they speak
LIBRARY = 60              # most requests the whole library gets in a day; each key gets one, to one model
KEEP_DAYS = 8             # days of counts kept behind today
ZONE = timezone(timedelta(hours=8))  # one calendar, whatever the Mac's own zone says
OPEN, CLOSE = 1, 23        # nothing is sent, or reserved, outside these hours of the UTC+8 day: the dates never meet a midnight
SECONDS = 40              # the longest one request may take, start to finish
HOST_GAP = 300            # one domain is asked at most once in this many seconds: many keys of one site go one by one
CLOSED_FOR = 7 * 86400    # a model the site says is not open, or does not have, is passed over this long
NO_MODEL = "没有实测：型号列表里没有可以拿来测的型号"
MANUAL_LIMIT = 100        # requests asked for by hand, the whole library, in one day
# cheapest first, going by the name: there is no price list
CHEAP = ("nano", "lite", "flashx", "flash", "air", "haiku", "mini", "small", "turbo")
NOT_TALK = re.compile(r"(^|[-_./])(mt|asr|tts|ocr|doc|translate|translation)([-_.]|$)", re.I)  # would not answer a sum
# The oldest model this version counts as current, by the leading letters of the name.
ERAS = [("claude", r"^claude-(?:[a-z]+-)?(\d{1,2})(?:[-.](\d{1,2})(?![0-9]))?", (4, 5)),
        ("gpt", r"^gpt-(\d{1,2})(?:\.(\d{1,2}))?", (5, 0)),
        ("gemini", r"^gemini-(\d{1,2})(?:\.(\d{1,2}))?", (3, 0)),
        ("deepseek", r"^deepseek-v(\d{1,2})(?:[.-](\d{1,2})(?![0-9]))?", (3, 2)),
        ("glm", r"^glm-(\d{1,2})(?:[.-](\d{1,2})(?![0-9]))?", (4, 7)),
        ("qwen", r"^qwen-?(\d{1,2})(?:\.(\d{1,2}))?(?![0-9])", (3, 5)),
        ("kimi", r"^kimi-k(\d{1,2})(?:\.(\d{1,2}))?", (2, 5)),
        ("doubao", r"^doubao(?:-seed)?-(\d)[-.](\d)(?![0-9])", (2, 0)),
        ("minimax", r"^minimax-m(\d{1,2})(?:\.(\d{1,2}))?", (2, 5)),
        ("grok", r"^grok-(\d{1,2})(?:\.(\d{1,2}))?", (4, 0)),
        ("hy", r"^hy(\d{1,2})", (3, 0)),
        ("step", r"^step-(\d{1,2})(?:\.(\d{1,2}))?", (3, 5))]
OTHER = re.compile(r"audio|embed|bge|image|tts|asr|whisper|moderation|realtime|video|transcri|rerank|cogview|cogvideo|"
                   r"cosyvoice|sensevoice|paraformer|wanx|wan2|flux|diffusion|sdxl|kolors|vidu|kling|hailuo|seedance|"
                   r"seedream|seed3d|hitem3d|happyhorse|dreamina|ocr|speech|music|banana|sora|veo-|dall|research|imagen", re.I)
LIGHT = {"mini", "flash", "flashx", "haiku", "nano", "lite", "turbo", "small", "air"}
HEAVY = {"pro", "opus", "max", "ultra", "large", "plus", "sonnet", "reasoner", "thinking", "high", "xhigh", "preview"}
CLOUD = {"azure", "azure-api", "aws", "amazonaws", "bedrock", "bedrock-runtime", "sagemaker", "vertex", "googleapis"}
REASONS = {"free_only": "免费档的钥匙，旗舰模型额度为 0", "empty": "没有可见回答", "thinking": "只有思考内容", "model": "回的不是所请求的型号",
           "unreported": "回包没写型号，没法确认", "timeout": "超时或连不上", "wrong": "回答不是单独的数字 2",
           "error": "回包不是一份干净的成功回答", "unsettled": "上次结果没存下来",
           "unsent": "上次实测未能确认是否发出，今天不补发", **SAID}
WALK_DEPTH, WALK_NODES = 64, 20000   # how much of a failed reply is read for the words on screen
STOPS = ("paused", "paused_resume", "revoked", "key_invalid", "arrears", "quota_used", "group_revoked", "upstream_broke")
REFUSED = {"revoked", "group_revoked", "key_invalid", "arrears", "quota_used"}
# The codes, in their long and short spellings: the project's own table, and the short forms sites also use.
CLEAR = {**{c: w for c, w in CODES.items() if w in REFUSED},
         "revoked": "revoked", "key_revoked": "revoked", "api_key_revoked": "revoked",
         "key_disabled": "key_invalid", "api_key_disabled": "key_invalid", "invalid_key": "key_invalid", "key_invalid": "key_invalid",
         "invalid_api_key": "key_invalid", "key_expired": "key_invalid", "api_key_expired": "key_invalid",
         "key_not_found": "key_invalid", "api_key_not_found": "key_invalid",
         "key_quota_exhausted": "quota_used", "api_key_quota_exhausted": "quota_used", "quota_exhausted": "quota_used",
         "insufficient_quota": "arrears", "insufficient_user_quota": "arrears", "insufficient_balance": "arrears",
         "insufficient_funds": "arrears", "insufficient_credit": "arrears", "insufficient_credits": "arrears",
         "arrearage": "arrears", "group_not_allowed": "group_revoked", "group_revoked": "group_revoked",
         "authentication_error": "key_invalid", "invalid_authentication": "key_invalid", "authentication_failed": "key_invalid",
         "incorrect_api_key": "key_invalid", "account_deactivated": "key_invalid", "billing_hard_limit_reached": "quota_used",
         "credit_balance_too_low": "arrears"}
# For the words on screen only.
SAYS = {**{c: w for c, w in CODES.items() if w in ("rate_limited", "no_model", "not_open")}, "too_many_requests": "rate_limited"}
SAID_TEXT = (("arrears", re.compile(r"credit balance is too low|purchase credits|insufficient (?:funds|credits?)")),
             ("quota_daily", re.compile(r"quota (?:is )?(?:exceeded|exhausted)|额度(?:已)?(?:用完|用尽|耗尽)")),
             ("rate_limited", re.compile(r"rate.?limit|too many requests|请求(?:过于|太)频繁|限流|访问量过大")),
             ("not_open", re.compile(r"has not activated the model|模型(?:尚)?未开通")),
             ("no_model", re.compile(r"model [^.]{0,80}?(?:does not exist|not found)|no such model|模型不存在")),
             ("key_invalid", re.compile(r"(?:api[ _-]?key|account) (?:is |has been |was )?(?:disabled|banned|revoked|invalid|"
                                        r"deactivated)|(?:invalid|incorrect) (?:api[ _-]?key)|(?:密钥|令牌|账号|账户) ?(?:已|被|已被)?"
                                        r"(?:禁用|封禁|无效|停用|吊销)|无效的? ?(?:密钥|令牌)")))
# A success is a plain chat completion and nothing more, layer by layer: these fields and no others, one choice, an
# assistant message, finish "stop", the whole answer 2, the very model asked for.
# The standard chat completion also carries some fields that say nothing when it has nothing to say (refusal null,
# annotations [], tool_calls [] ...): those pass only while empty (None, "", [], {}); with a value they spoil it.
TOP = {"id", "object", "created", "model", "choices", "usage", "system_fingerprint", "service_tier", "x_groq"}
CHOICE = {"index", "message", "finish_reason"}
MESSAGE = {"role", "content", "reasoning_content", "reasoning", "encrypted_content", "extra_content"}
TOP_EMPTY = {"prompt_filter_results", "usage_breakdown"}
CHOICE_EMPTY = {"logprobs", "content_filter_results"}
MESSAGE_EMPTY = {"refusal", "annotations", "audio", "function_call", "tool_calls"}
TWO = ("2", "2.", "2。", "２")


def _count(value):
    return type(value) in (int, float) and 0 <= value < float("inf")


def _counts(held, inner=False):
    """A `usage` object: token counts, and `*_details` objects of token counts (null there is "not counted")."""
    return isinstance(held, dict) and all(
        value is None or _counts(value, True) if name.endswith("_details") else
        name.endswith(("_tokens", "_time")) and (_count(value) or inner and value is None) for name, value in held.items())  # _time: Groq


def _text(value):
    return isinstance(value, str)


def _text_or_none(value):
    return value is None or isinstance(value, str)


# What each allowed field has to be when it is there. (choices, message, role and finish_reason are checked in place.)
TOP_SHAPE = {"id": _text, "object": lambda v: v == "chat.completion", "created": _count, "model": _text,
             "system_fingerprint": _text_or_none, "service_tier": _text_or_none, "usage": _counts,
             "x_groq": lambda v: isinstance(v, dict) and set(v) <= {"id", "seed"}}
CHOICE_SHAPE = {"index": lambda v: type(v) is int and v >= 0}
MESSAGE_SHAPE = {"content": _text, "reasoning_content": _text_or_none, "reasoning": _text_or_none,
                 "encrypted_content": _text_or_none,
                 # Gemini 4 signs its thinking; nothing else may ride in there.
                 "extra_content": lambda v: isinstance(v, dict) and set(v) == {"google"} and isinstance(v["google"], dict)
                 and set(v["google"]) == {"thought_signature"} and isinstance(v["google"]["thought_signature"], str)}


class Skipped(Exception):
    """The last look before sending found a reason not to send."""


def day(t):
    return datetime.fromtimestamp(t, ZONE).date().isoformat()


def sending_hours(t):
    """True from 01:00 to 23:00 on the UTC+8 clock."""
    return OPEN <= datetime.fromtimestamp(t, ZONE).hour < CLOSE


def seen(state):
    """The latest date this feature has seen the calendar at, or ""."""
    return (state.get("ap54_clock") or {}).get("seen", "")


def clock(state, t):
    """Remember the latest date seen (the caller saves). While today is earlier than it nothing is sent: the days
    between hold accounts that may have been cut, so the date has to catch up. The reason, or None."""
    today = day(t)
    if today < seen(state):
        return "date behind"
    state["ap54_clock"] = dict(seen=today)
    return None


def days(state, ledger="ap54_days"):
    """What each day has used: {day: {"n": requests, "slots": {key digest: {status, url, model, tail}}}}. A reservation is
    written here before anything is sent, and the reply is matched to it here. A day later than today counts as today."""
    held = state.get(ledger)
    if not isinstance(held, dict):
        held = state[ledger] = {}
    return held


def counted(state, t, ledger="ap54_days"):
    """(requests the library has used, {key digest: times}) over today and any later-dated day."""
    today, total, slots = day(t), 0, {}
    for key, entry in days(state, ledger).items():
        if key >= today:
            total += entry["n"]
            for each in entry["slots"]:
                slots[each] = slots.get(each, 0) + 1
    return total, slots


def book(state, key, each, info, t, ledger="ap54_days"):
    """Count one request for a key on a day (or change what is known of it); days long past are dropped."""
    entry = days(state, ledger).setdefault(key, dict(n=0, slots={}))
    if each not in entry["slots"]:
        entry["n"] += 1
    entry["slots"][each] = info
    cutoff = (datetime.fromtimestamp(t, ZONE).date() - timedelta(days=KEEP_DAYS)).isoformat()
    for old in [k for k in days(state, ledger) if k < cutoff]:
        del days(state, ledger)[old]


def release(state, key, each, ledger="ap54_days"):
    """A reservation that never left is not counted."""
    entry = days(state, ledger).get(key)
    if entry and entry["slots"].pop(each, None) is not None:
        entry["n"] -= 1


def enabled(state):
    return state["settings"].get("auto_probe") is True


def slot(row):
    """A day's test belongs to the credential alone, however many addresses it is registered at."""
    return probe_cred(row)


def records(state):
    """The records this feature walks: API keys that have a credential."""
    return [row for row in state["items"].values() if keyed(row)]


def table(state, name):
    held = state.get(name)
    if not isinstance(held, dict):
        held = state[name] = {}
    return held


def peek(state, name):
    """The same table for reading: nothing is created in the state by looking."""
    held = state.get(name)
    return held if isinstance(held, dict) else {}


INFLIGHT = set()  # the requests this process has out right now (by token): they are not "left unsettled"


def paused(state, row):
    """The pause that stands for this record, or None: the whole vault's table for its credential and address, the record's
    own mark, or a failed result an earlier version wrote down."""
    for held in (peek(state, "ap54_stops").get(probe_key(row)), row.get("ap54_stop"), row.get("ap54_result")):
        if probe_mine(row, held) and not held.get("ok"):
            return held
    return None


def stopped_here(state, row):
    """Nothing is sent for it: paused, and the owner has not asked for another try."""
    held = paused(state, row)
    if held and held.get("pplx_checked") and held.get("cause") == "not_open" and held.get("whole") is False:
        return False  # only the named model is excluded by closed_models
    if held is not None and held.get("cause") == "quota_daily" and not held.get("retest") and day(held.get("at", 0)) < day(time.time()):
        return False  # "out of quota today": the next day it is asked once more (and paused again if it still is)
    return held is not None and not held.get("retest")


def mirror(state):
    """Put each binding's stop on every record that has it, which is where the App's line is read from. True when anything moved."""
    changed = False
    for row in records(state):
        held = peek(state, "ap54_stops").get(probe_key(row))
        if probe_mine(row, held) and row.get("ap54_stop") != held:
            row["ap54_stop"] = dict(held)
            changed = True
    return changed


def forget(state, cred, url):
    """Drop every result and pause (and line about one) made for this credential at this address, whatever record holds
    it: a newer try takes their place."""
    for row in state["items"].values():
        for name in ("ap54_result", "ap54_stop", "ap54_note"):
            held = row.get(name)
            if held and held.get("cred") == cred and held.get("url") == url:
                del row[name]


def settle_unsent(state, bound, t):
    """A marked request that never reached the hand-over: nothing is undone, one line says so, and it is not sent again
    today (its place in the day's count stays)."""
    del state["ap54_pending"][bound]
    for row in records(state):
        if probe_key(row) == bound:
            row["ap54_note"] = dict(probe_bind(row), at=t, text=REASONS["unsent"])


def requeue_v59(state):
    """Once per vault, at the first pass after v59: a failed result v59 did not stop the key for counts as never tested,
    so the key is due again under today's rule. What v59 did stop stays paused. The mark is kept in the vault (v59 leaves
    it alone), so going back and upgrading again requeues nothing; pauses made since are never stops of this kind."""
    if state.get("ap67_requeued"):
        return False
    stops = peek(state, "ap54_stops")
    for row in records(state):
        found = row.get("ap54_result")
        if probe_mine(row, found) and not found.get("ok") and not (
                probe_mine(row, stops.get(probe_key(row))) or probe_mine(row, row.get("ap54_stop"))):
            del row["ap54_result"]
    state["ap67_requeued"] = True
    return True


def settle(state, t):
    """A request that was marked as out and whose result never reached the disk is a stop (reason: the last result was not
    saved), and the success before it is no longer shown. Requests this process still has out are left alone."""
    changed = requeue_v59(state)
    for row in records(state):  # a failure an earlier version wrote down as a result is a pause like any other
        found = row.get("ap54_result")
        if probe_mine(row, found) and not found.get("ok"):
            table(state, "ap54_stops").setdefault(probe_key(row), {k: v for k, v in found.items() if k not in ("ok", "route")})
            del row["ap54_result"]
            changed = True
    queue = peek(state, "ap69_queue")
    for ident, entry in list(queue.items()):
        row = state["items"].get(ident)
        if not matches_ticket(row, entry):
            del queue[ident]  # an old unbound request is not a confirmation for the current key
            changed = True
            continue
        if entry.get("sending") and entry["sending"] not in INFLIGHT:
            mark = peek(state, "ap54_pending").get(probe_key(row)) if row is not None and keyed(row) else None
            if row is None or mark and mark.get("leaving") is not False:
                del queue[ident]
            else:
                entry.pop("sending")
            changed = True
    for each, mark in list(peek(state, "ap54_pending").items()):
        if mark.get("token") in INFLIGHT:
            continue
        changed = True
        if mark.get("leaving") is False:
            settle_unsent(state, each, t)
            continue
        del state["ap54_pending"][each]
        forget(state, mark["cred"], mark["url"])
        table(state, "ap54_stops")[each] = dict(cred=mark["cred"], url=mark["url"], at=t, cause="unsettled",
                                               reason=REASONS["unsettled"], model=mark["model"], whole=True)
    return mirror(state) or changed


def tail(row):
    return row["key"][-4:] if len(row["key"]) >= 12 else ""  # a short value shows no tail, as on screen


def host(row):
    return site(row).lower().rstrip(".")


def cloudish(name):
    return any(part in CLOUD for part in name.split("."))


def balance_unknown(row):
    """The balance was looked for and nothing readable came back: not offered, not available, or failed."""
    q = row.get("quota_v5") or {}
    if q.get("state") in (None, "unchecked") or not q.get("checked_at"):
        return False  # not looked for yet
    return not (q.get("state") == "available" and not q.get("stale") and not obsolete(row))


def expired(row, t):
    q = row.get("quota_v5") or {}
    for text in (row.get("expires_at"), q.get("expires_at")):
        if text:
            try:
                if datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp() <= t:
                    return True
            except ValueError:
                return True
    return False


def version(name):
    for _, pattern, _ in ERAS:
        m = re.match(pattern, name)
        if m:
            return int(m[1]), int((m.groups() + (None,))[1] or 0)
    return (0, 0)


def current(name):
    n = name.lower().rsplit("/", 1)[-1].split(":")[0]
    n = re.sub(r"^chatgpt-", "gpt-", n)
    n = re.sub(r"^(gpt|claude|glm|gemini)(\d)", r"\1-\2", n)
    n = re.sub(r"-(\d{8}|\d{4}-\d{2}-\d{2}|\d{6}|\d{4})$", "", n)
    if re.match(r"^qwen-?\d+(\.\d+)?b(-|$)", n):
        return False
    for _, pattern, floor in ERAS:
        m = re.match(pattern, n)
        if m:
            return (int(m[1]), int((m.groups() + (None,))[1] or 0)) >= floor
    return False


def light(name):
    """A light variant by its own words. The vendor prefix and a route suffix say nothing about the model."""
    body = name.lower().rsplit("/", 1)[-1].split(":")[0]
    parts = [p for p in re.split(r"[-_.]", body) if p]
    return any(p in LIGHT for p in parts) and not any(p in HEAVY for p in parts)


def candidates(row, closed=()):
    """The flagship models this key can be asked about, dearest first (flagship.py). Never a free or small one:
    with no flagship listed, nothing is sent."""
    pool = [m for m in flagship.pick(official(site(row)), row.get("models"), closed) if MODEL.fullmatch(m)]
    return pool


def closed_models(state, row, t):
    """Models this key, at this address, was told it cannot have."""
    out = {m for m, at in peek(state, "ap54_closed").get(probe_key(row), {}).items() if t - at < CLOSED_FOR}
    found = row.get("ap54_result")
    if probe_mine(row, found) and found.get("cause") in ("not_open", "no_model") and t - found.get("at", 0) < CLOSED_FOR:
        out.add(found.get("model"))  # written by an earlier version
    out.update(f.get("name") for f in (row.get("usable") or {}).get("failed") or [] if f.get("cause") in ("not_open", "no_model"))
    return out


def choose(state, row, t=None):
    """The model to ask: the first candidate that passes the privacy check, which also runs before a name is written anywhere."""
    privacy = PublicFields(state["items"].values())
    closed = closed_models(state, row, time.time() if t is None else t)
    return next((m for m in candidates(row, closed) if privacy.safe(m)), None)


SENT = {}  # this process's own clock at each domain's last turn: the wall clock may be set back or forward, this may not


def spaced(state, row, t):
    """This key's domain must wait: asked too recently by either clock, or not seen before (it is noted now, so that even
    the first request after an upgrade is a full wait away; the caller saves). A wall clock behind the noted time waits."""
    if not HOST_GAP:
        return False
    name, hosts = host(row), table(state, "ap54_hosts")
    if name not in hosts:
        hosts[name], SENT[name] = t, monotonic()
        return True
    return t - hosts[name] < HOST_GAP or name in SENT and monotonic() - SENT[name] < HOST_GAP


def contradicted(row):
    """Any sign the key is switched off, or evidence that disagrees with itself: nothing is sent."""
    q, h, a = row.get("quota_v5") or {}, row.get("health") or {}, row.get("alive") or {}
    return (q.get("cause") in STOPS or q.get("platform_available") is False or h.get("state") == "error"
            or a.get("cause") in STOPS)


def freeze_relays(state):
    if state.get("quota_auto_version") == 2:
        return
    def tested(r):
        ledger = state.get("ap54_days")
        if not isinstance(ledger, dict):
            return False
        for date, day_record in ledger.items():
            try:
                if datetime.strptime(date, "%Y-%m-%d").date().isoformat() != date or date > day(time.time()):
                    continue
            except (ValueError, TypeError):
                continue
            if not isinstance(day_record, dict) or not isinstance(day_record.get("slots"), dict):
                continue
            item = day_record["slots"].get(slot(r))
            if (isinstance(item, dict) and item.get("status") == "sent" and item.get("model")
                    and isinstance(item["model"], str) and item.get("url") == r["base_url"]
                    and type(day_record.get("n")) is int and day_record["n"] > 0):
                return True
        return False
    state["quota_auto_relays"] = [probe_ticket(r) for r in state["items"].values()
        if enabled(state) and watching(r) and keyed(r) and not official(site(r)) and balance_unknown(r)
        and (r.get("alive") or {}).get("ok") and (r.get("last_try") or {}).get("result") == "ok" and tested(r)]
    state["quota_auto_version"] = 2


def why_not(state, row, t, duplicates=(), reserved=False):
    """The reason this key is not tested now, or None. Used for choosing and again at the last moment;
    `reserved`: the day's reservation for this very request is already booked."""
    if not enabled(state):
        return "switch off"
    if day(t) < seen(state):
        return "date behind"
    if not sending_hours(t):
        return "night"
    if not keyed(row) or not watching(row) or row["id"] in duplicates:
        return "not a monitored key"
    name = host(row)
    if not name or not row["base_url"].startswith("https://") or row["base_url"] != row["base_url"].strip():
        return "address"
    if re.fullmatch(r"[0-9.]+|[0-9a-f:]+", name) or name == "localhost" or not direct_site(name) and cloudish(name):
        return "address"
    from quota.integration import balance_only, quota_view
    if balance_only(row) or not balance_unknown(row) or quota_view(row, t).get("bill_at"):
        return "balance known"
    if not official(name) and (state.get("quota_auto_version") != 2 or probe_ticket(row) not in state.get("quota_auto_relays", [])):
        return "not previously monitored"
    if not (row.get("alive") or {}).get("ok") or (row.get("last_try") or {}).get("result") != "ok":
        return "key not confirmed"
    held = row.get("usable") or {}
    if contradicted(row) or held.get("ok") is False and held.get("cause") in STOPS:
        return "already refused"  # the earlier records already say so; asking again only costs
    if stopped_here(state, row):
        return "stopped"
    if not reserved and queued_binding(state, probe_key(row)):
        return "asked by hand"
    if probe_key(row) in peek(state, "ap54_pending"):
        return "unsettled"
    if expired(row, t):
        return "expired"
    own = 1 if reserved else 0
    total, slots = counted(state, t)
    found = row.get("ap54_result")
    if total - own >= LIBRARY or slots.get(slot(row), 0) - own >= 1 or \
            probe_mine(row, found) and found.get("ok") and day(found.get("at", 0)) == day(t):
        return "limit"
    if not choose(state, row, t):
        return "no model"
    return None


def _duplicates(state):
    return {k for k, v in duplicate_groups({row["id"]: row for row in records(state)}).items() if v != k}


def plan(state, t=None):
    """Who would be tested now, and where it would go: the address's host and the key's last four, nothing more."""
    t = time.time() if t is None else t
    dup = _duplicates(state)
    return [dict(id=ident, host=host(row), tail=tail(row), models=[choose(state, row, t)])
            for ident, row in state["items"].items() if why_not(state, row, t, dup) is None]


def strings(tree):
    """Every string value and member name in a parsed reply, lower-cased, as far as the reading limit goes."""
    stack, nodes = [(tree, 0)], 0
    while stack and nodes < WALK_NODES:
        (part, level), nodes = stack.pop(), nodes + 1
        if isinstance(part, str):
            yield part.strip().lower()
        elif level < WALK_DEPTH and isinstance(part, (dict, list)):
            stack.extend((v, level + 1) for v in (part.values() if isinstance(part, dict) else part))
            if isinstance(part, dict):
                stack.extend((str(k), level + 1) for k, v in part.items() if v)


def says(status, tree):
    """What a failed reply seems to say, for the words and the colour on screen and nothing else: "arrears" only when money
    is the one thing it says; "key_invalid", "rate_limited", "not_open", "no_model"; else "unclear"."""
    said_all = " ".join(strings(tree)).lower()
    if status == 429 and "free_tier" in said_all and "limit: 0" in said_all:
        return "free_only"  # a free-tier key: this model has no allowance at all
    if status == 404 and "no longer available" in said_all:
        return "no_model"
    if status == 429 and "requests per day" in said_all:
        return "quota_daily"
    if status == 429 and "requests per minute" in said_all:
        return "rate_limited"
    found = {"arrears"} if status == 402 else {"key_invalid"} if status in (401, 403) else set()
    for text in strings(tree):
        why = CLEAR.get(text) or SAYS.get(text)
        found |= {why} if why else {why for why, said in SAID_TEXT if said.search(text)}
    if found & {"key_invalid", "revoked", "group_revoked"}:
        return "key_invalid"
    if status == 429 and found and found <= {"quota_used", "quota_daily"}:
        return "quota_daily"  # told it is out of quota for now: tried again the next day, the one pause that is
    return found.pop() if len(found) == 1 and found != {"quota_used"} else "unclear"


def clean_layer(layer, allowed, empty_only, shape):
    """One layer of a reply holds only the allowed fields, each of its own type, and the empty-only ones only while empty."""
    return all(shape.get(k, lambda _: True)(v) if k in allowed else k in empty_only and v in (None, "", [], {})
               for k, v in layer.items())


def _number(value):
    return type(value) in (int, float) and float("-inf") < value < float("inf")


def _or_none(test):
    return lambda value: value is None or test(value)


def _empty(value):
    return value in (None, [], {})


def _object(shape, needed=()):
    """A test: an object holding only these members, each passing its own test, and all of `needed`."""
    return lambda value: (isinstance(value, dict) and all(k in value for k in needed)
                          and all(k in shape and shape[k](v) for k, v in value.items()))


def _each(test):
    return lambda value: isinstance(value, list) and all(test(item) for item in value)


def _is(*values):
    return lambda value: value in values


# Anthropic's Messages reply.
_BLOCK = {"text": _object({"type": _is("text"), "text": _text, "citations": _empty}, ("text",)),
          "thinking": _object({"type": _is("thinking"), "thinking": _text, "signature": _text}, ("thinking",)),
          "redacted_thinking": _object({"type": _is("redacted_thinking"), "data": _text}, ("data",))}
MESSAGES_REPLY = _object(
    {"id": _text, "type": _is("message"), "role": _is("assistant"), "model": _text,
     "content": _each(lambda b: isinstance(b, dict) and isinstance(b.get("type"), str) and b["type"] in _BLOCK and _BLOCK[b["type"]](b)),
     "stop_reason": _is("end_turn"), "stop_sequence": _empty, "stop_details": _empty, "container": _empty,
     "context_management": _empty,
     "usage": _object({"input_tokens": _count, "output_tokens": _count,
                       "cache_creation_input_tokens": _or_none(_count), "cache_read_input_tokens": _or_none(_count),
                       "cache_creation": _or_none(_counts), "service_tier": _text_or_none, "inference_geo": _text_or_none,
                       "server_tool_use": _or_none(_object({"web_search_requests": _count, "web_fetch_requests": _count}))})},
    ("type", "role", "model", "content", "stop_reason"))

# The Responses reply (Perplexity). Its plain success carries "error": null, and echoes what was asked.
_PART = _object({"type": _is("output_text"), "text": _text, "annotations": _empty, "logprobs": _empty}, ("type", "text"))
_SAID = _object({"type": _is("message"), "id": _text, "status": _is("completed"), "role": _is("assistant"),
                 "content": _each(_PART)}, ("type", "role", "content"))
_THOUGHT = _object({"type": _is("reasoning"), "id": _text, "status": _is("completed", None), "encrypted_content": _text_or_none,
                    "summary": _each(_object({"type": _is("summary_text"), "text": _text})),
                    "content": _or_none(_each(_object({"type": _is("reasoning_text"), "text": _text})))}, ("type",))
_COST = _object({"currency": _text, "input_cost": _number, "output_cost": _number, "total_cost": _number,
                 "request_cost": _number, "cache_creation_cost": _number, "cache_read_cost": _number})
RESPONSES_REPLY = _object(
    {"id": _text, "object": _is("response"), "created_at": _count, "completed_at": _or_none(_count),
     "status": _is("completed"), "error": _is(None), "incomplete_details": _is(None), "model": _text,
     "output": lambda out: (isinstance(out, list) and sum(1 for o in out if _SAID(o) and o["content"]) == 1
                            and all(_SAID(o) or _THOUGHT(o) for o in out)),
     "usage": _object({"input_tokens": _count, "output_tokens": _count, "total_tokens": _count,
                       "input_tokens_details": _or_none(_counts), "output_tokens_details": _or_none(_counts),
                       "cost": _or_none(_COST), "tool_calls_details": _empty}),
     "service_tier": _text_or_none, "instructions": _text_or_none, "max_output_tokens": _or_none(_count),
     "max_tool_calls": _or_none(_count), "parallel_tool_calls": lambda v: type(v) is bool, "previous_response_id": _text_or_none,
     "reasoning": _or_none(_object({"effort": _text_or_none, "summary": _text_or_none})), "store": lambda v: type(v) is bool,
     "background": lambda v: type(v) is bool, "temperature": _or_none(_number), "top_p": _or_none(_number),
     "top_logprobs": _or_none(_count), "frequency_penalty": _or_none(_number), "presence_penalty": _or_none(_number),
     "text": _or_none(_object({"format": _object({"type": _is("text")}), "verbosity": _text_or_none})),
     "tool_choice": _text, "tools": _empty, "truncation": _text_or_none, "user": _text_or_none, "metadata": _empty,
     "prompt_cache_key": _text_or_none, "safety_identifier": _text_or_none,
     "billing": _or_none(_object({"payer": _text}))},
    ("object", "status", "model", "output"))


def chat_shape(doc):
    """A plain chat completion, layer by layer: these fields and no others, one choice, an assistant message."""
    choices = doc.get("choices") if isinstance(doc, dict) else None
    choice = choices[0] if isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict) else {}
    message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    return bool(clean_layer(doc, TOP, TOP_EMPTY, TOP_SHAPE) if choice else False) and \
        clean_layer(choice, CHOICE, CHOICE_EMPTY, CHOICE_SHAPE) and bool(message) and \
        clean_layer(message, MESSAGE, MESSAGE_EMPTY, MESSAGE_SHAPE) and \
        message.get("role") == "assistant" and choice.get("finish_reason") == "stop"


SHAPES = {"openai": chat_shape, "anthropic": MESSAGES_REPLY, "responses": RESPONSES_REPLY}


def not_clean(answer, call, model, style="openai"):
    """None when the reply is a clean success; else the cause of the miss. A success needs everything: HTTP 200; a plain
    reply of the dialect asked in, whole, with no field it does not know and each of its own type, so that there is nowhere
    left for an error member to sit; finished normally; the whole answer exactly 2; the model asked for named in the reply,
    letter for letter. Whatever is not surely that is not a success."""
    doc, status = call.reply, (call.status[-1] if call.status else 0)
    if not answer.get("ok"):
        return answer.get("cause") or "empty"
    if status != 200 or not SHAPES[style](doc):
        return "error"
    if answer.get("think_only"):
        return "thinking"
    text = (answer.get("reply") or "").strip()  # the content itself: any tag or other character in it spoils it
    if text == "":
        return "empty"
    if text not in TWO:
        return "wrong"
    reported = answer.get("model_reported")
    if not isinstance(reported, str) or not reported.strip():
        return "unreported"
    # A vendor's own API may answer with a dated spelling; a relay must name exactly what was asked for.
    if not (flagship.same(model, reported) if official(site(call.row)) else reported.strip() == model.strip()):
        return "model"
    return None


def shape_of(value, safe, depth=0, budget=None):
    """What a reply is made of, with none of what it says: member names and the kind of each value. Names that do not
    pass the privacy check are written as <name withheld>. Cut off at 6 levels and 300 nodes."""
    budget = [300] if budget is None else budget
    budget[0] -= 1
    if budget[0] < 0 or depth > 6:
        return "..."
    if isinstance(value, dict):
        return {(str(k)[:48] if safe(str(k)) else "<name withheld>"): shape_of(v, safe, depth + 1, budget) for k, v in list(value.items())[:40]}
    if isinstance(value, list):
        return ["list of %d" % len(value)] + ([shape_of(value[0], safe, depth + 1, budget)] if value else [])
    return "bool" if isinstance(value, bool) else "number" if isinstance(value, (int, float)) else "null" if value is None else \
        "text" if isinstance(value, str) else "other"


def outcome(answer, call, model, style="openai"):
    """(ok, cause, reason) for one reply. A clean success is a success; everything else is not. Only the shape of the reply
    decides that: what a failed one says names what goes on screen. `answer` None: the request left and no answer came."""
    doc, status = call.reply, (call.status[-1] if call.status else 0)
    miss = "timeout" if answer is None else not_clean(answer, call, model, style)
    if not miss:
        return True, None, ""
    special = v5_checks.perplexity_cause(getattr(call, "row", None), status, doc)
    if special == "not_open":
        return False, special, "这个模型没权限"
    why = special or says(status, doc)
    if why == "unclear":
        chat = status == 200 and isinstance(doc, dict) and any(k in doc for k in ("choices", "content", "output"))
        why = miss if miss and (not status or chat) else "unclear"  # an answer, or no reply at all: say what was wrong
    return False, why, REASONS.get(why) or CAUSES.get(why, ("没通",))[0]


def _identity(row):
    return row["key"], row["base_url"], row["provider"], row.get("ap54_edition", 0), row.get("key_type")


def _reserve(service, ident, t, expected=None):
    """Write the reservation down before anything is sent. None when this key is not due."""
    with service.store.locked() as fd:
        vid, state = service.store.load(fd)
        upgrade(state)
        row = state["items"].get(ident)
        settle(state, t)
        reason = clock(state, t) or (None if row is None else why_not(state, row, t, _duplicates(state))
                                     or ("spacing" if spaced(state, row, t) else None))
        if row is None or reason or (expected is not None and probe_ticket(row) != expected):
            service.store.save(fd, vid, state)  # the date seen is kept, and what settling found
            return None
        model = choose(state, row, t)
        book(state, day(t), slot(row), dict(status="reserved", url=row["base_url"], model=model, tail=tail(row)), t)
        service.store.save(fd, vid, state)
        return day(t), slot(row), probe_key(row), model, _identity(row), PublicFields(state["items"].values()), deepcopy(row)


def _reserve_asked(service, ident, t, token):
    """The same for a test asked for by hand: it must be waiting in the queue, and its domain free."""
    with service.store.locked() as fd:
        vid, state = service.store.load(fd)
        upgrade(state)
        settled = settle(state, t)
        entry, row = peek(state, "ap69_queue").get(ident), state["items"].get(ident)
        if entry is None or entry.get("sending"):
            if settled:
                service.store.save(fd, vid, state)
            return None
        why = "这条记录已经不在了" if row is None else cannot(state, row, t)
        if why:
            del state["ap69_queue"][ident]
            if row is not None and keyed(row):
                row["ap54_note"] = dict(probe_bind(row), at=t, text="没有实测：" + why)
            service.store.save(fd, vid, state)
            return None
        if probe_key(row) in peek(state, "ap54_pending") or recently(state, host(row), t):
            service.store.save(fd, vid, state)
            return None
        from model_lab import reserve
        from vault import HttpError
        try:
            reserve(state, row)  # manual only; the automatic schedule retains its own ledger
        except HttpError as error:
            if error.status != 429:
                raise
            del state["ap69_queue"][ident]
            row["ap54_note"] = dict(probe_bind(row), at=t, text="没有实测：手动测试已达每日上限或系统日期回退")
            service.store.save(fd, vid, state)
            return None
        model = manual_model(state, row, t)
        book(state, day(t), token, dict(status="reserved", url=row["base_url"], model=model, tail=tail(row)), t, "ap69_days")
        entry["sending"] = token
        service.store.save(fd, vid, state)
        return day(t), token, probe_key(row), model, _identity(row), PublicFields(state["items"].values()), deepcopy(row)


def _attempt(service, ident, t, asked=False, expected=None):
    token = secrets.token_hex(8)
    INFLIGHT.add(token)
    try:
        return _send_one(service, ident, t, token, asked, expected)
    finally:
        INFLIGHT.discard(token)
        if asked:
            _done_asking(service, ident, token)


def _done_asking(service, ident, token):
    """Out of the queue once this try is over; a try that never left because the domain was not free stays in it."""
    with service.store.locked() as fd:
        vid, state = service.store.load(fd)
        entry = peek(state, "ap69_queue").get(ident)
        if entry and entry.get("sending") == token:
            if entry.pop("wait", False):
                del entry["sending"]
            else:
                del state["ap69_queue"][ident]
            service.store.save(fd, vid, state)


def _send_one(service, ident, t, token, asked=False, expected=None):
    """Reserve, mark as out, send once, record. True when a request left, False when nothing was sent."""
    reserved = _reserve_asked(service, ident, t, token) if asked else _reserve(service, ident, t, expected)
    if reserved is None:
        return False
    when, each, bound, model, identity, privacy, row = reserved
    ledger = "ap69_days" if asked else "ap54_days"
    style = probe_route(row, model)["protocol"]

    @contextmanager
    def authorize(metadata):
        # The last look, under the same lock the owner's changes need, with the request about to leave:
        # the same key, address and provider, the same calendar day, the reservation still there.
        with service.store.locked() as fd:
            vid, state = service.store.load(fd)
            upgrade(state)
            moment = time.time()
            now_row, mine = state["items"].get(ident), days(state, ledger).get(when, {}).get("slots", {}).get(each)
            if mine is None or now_row is None or mine["status"] != "reserved":
                reason = "gone"
            elif _identity(now_row) != identity:
                reason = "changed"
            elif asked:
                reason = ("request" if not all(privacy.safe(x) for x in metadata) or model not in flagship.listed(official(site(now_row)), now_row.get("models"))
                          else "spacing" if bound in peek(state, "ap54_pending") or recently(state, host(now_row), moment) else None)
                if reason == "spacing" and ident in peek(state, "ap69_queue"):
                    state["ap69_queue"][ident]["wait"] = True
            elif clock(state, moment):
                reason = "clock"
            elif day(moment) != when:
                reason = "day"
            elif not all(privacy.safe(x) for x in metadata) or model not in flagship.listed(official(site(now_row)), now_row.get("models")):
                reason = "request"
            else:
                reason = why_not(state, now_row, moment, (), reserved=True) or ("spacing" if spaced(state, now_row, moment) else None)
            if reason:
                release(state, when, each, ledger)  # it never left: not counted
                service.store.save(fd, vid, state)
                raise Skipped(reason)
            mine["status"] = "sent"
            # Written before anything leaves: if this cannot be saved, nothing is sent (the error stops the call here).
            table(state, "ap54_hosts")[host(now_row)] = moment  # the domain's turn is taken
            mark = dict(token=token, cred=probe_cred(now_row), url=probe_url(now_row), model=model, day=when, at=moment, leaving=False)
            table(state, "ap54_pending")[bound] = mark
            service.store.save(fd, vid, state)
            # A second write just before the hand-over: a mark found without it left nothing behind, one with it may have.
            mark["leaving"] = True
            service.store.save(fd, vid, state)
            late = time.time()  # the saving itself took time: the day and the hours, once more, just before the hand-over
            if not asked and (day(late) != when or not sending_hours(late)):
                release(state, when, each, ledger)
                table(state, "ap54_pending").pop(bound, None)
                service.store.save(fd, vid, state)
                raise Skipped("late")
            SENT[host(now_row)] = monotonic()  # the hand-over itself: the wait is counted from here
            yield

    guard = RefreshGuard(authorize, SECONDS)
    guard.lane_owner = threading.Event()
    guard.post_timeout = 20
    real = service.send
    if isinstance(real, HTTPS):
        send = real
    else:  # a transport that never reaches the guard still gets the same last look
        def send(r, path, payload, g):
            with g.sending(path, payload["model"], (payload.get("messages") or payload["input"])[0]["content"]):
                return real(r, path, payload, g)
    call = Call(row, send, guard)
    call.timeline, call.stream = False, False
    from v5_api import deadline_run
    answer, failed = None, False
    _HEADS.on, _HEADS.seen = True, {}
    try:
        # the Responses dialect's models think before they speak, and 32 units can all go on that: room for a word
        answer = deadline_run(lambda: complete(call, model, PROMPT, ROOM, privacy.safe), guard)
    except Skipped:
        return False
    except Exception:  # a timeout or a broken line
        failed = True
    finally:
        _HEADS.on = False
    said = (call.reply.get("error") if isinstance(call.reply, dict) else None)
    words = {k: blacked(v, row["key"]) for k, v in (said.items() if isinstance(said, dict) else [("message", said)] if isinstance(said, str) else [])
             if k in ("type", "code", "message") and isinstance(v, (str, int))}
    heads = dict(_HEADS.seen or {}, retry_after_seconds=getattr(guard, "retry_seconds", None))
    with service.store.locked() as fd:
        vid, state = service.store.load(fd)
        upgrade(state)
        mine, now_row = days(state, ledger).get(when, {}).get("slots", {}).get(each), state["items"].get(ident)
        if mine is None or mine["status"] != "sent":
            if (peek(state, "ap54_pending").get(bound) or {}).get("token") == token:
                del state["ap54_pending"][bound]  # it is ours and has nothing to settle
                service.store.save(fd, vid, state)
            return False  # never left: nothing to record
        held = peek(state, "ap54_pending").get(bound) or {}
        if held.get("token") == token and held.get("leaving") is False:  # it stopped short of the hand-over: the same
            settle_unsent(state, bound, time.time())
            service.store.save(fd, vid, state)
            return False
        if answer is None and not failed:
            return False
        ok, cause, reason = outcome(answer, call, model, style)
        # The reply belongs to the credential and the address it left for; any other change to the row does not matter,
        # except to a success, which also belongs to the very path and protocol it was sent on.
        moment, route = time.time(), probe_route(row, model)
        seen = table(state, "ap69_shapes")  # the last reply's make-up, for working out what a failure was about; no values
        seen[bound] = dict(at=moment, status=(call.status[-1] if call.status else 0), style=style, model=model, ok=ok, cause=cause,
                           how="hand" if asked else "auto", answered=bool(answer and answer.get("ok")),
                           reported_model_matches=bool(answer and flagship.same(model, answer.get("model_reported") or "")),
                           shape=shape_of(call.reply, privacy.safe), words=words, heads=heads)
        for old in sorted(seen, key=lambda k: seen[k]["at"])[:-100]:
            del seen[old]
        forget(state, probe_cred(row), probe_url(row))  # this try takes the place of everything before it
        peek(state, "ap54_stops").pop(bound, None)
        if not ok:  # kept for the binding, even when the tested record was deleted or changed while the request was out
            table(state, "ap54_stops")[bound] = dict(probe_bind(row), at=moment, cause=cause, reason=reason, model=model, whole=True)
            if host(row) == "api.perplexity.ai":
                tier = v5_checks.perplexity_cause(row, seen[bound]["status"], call.reply) == "not_open"
                table(state, "ap54_stops")[bound].update(whole=not tier, pplx_checked=True)
            mirror(state)  # every record with this credential and address, whatever its protocol
        elif now_row is not None and keyed(now_row) and probe_key(now_row) == bound and probe_route(now_row, model) == route:
            now_row["ap54_result"] = dict(probe_bind(now_row), at=moment, ok=True, model=model, cause=None, reason="", route=route)
        if cause in ("not_open", "no_model"):
            table(state, "ap54_closed").setdefault(bound, {})[model] = moment
        if (peek(state, "ap54_pending").get(bound) or {}).get("token") == token:
            del state["ap54_pending"][bound]  # cleared in the very save that holds the result
        service.store.save(fd, vid, state)
    return True


def round(service):
    """One pass: each key that is due gets one request to one model."""
    with service.store.locked() as fd:
        vid, state = service.store.load(fd)
        upgrade(state)
        if not enabled(state):
            return 0
        before = deepcopy(state.get("ap54_clock"))
        behind = clock(state, time.time())
        settled = settle(state, time.time())
        if state.get("ap54_clock") != before or settled:
            service.store.save(fd, vid, state)
        picks = []
        if not behind:
            noted, met = notes(state, time.time()), len(peek(state, "ap54_hosts"))
            # asked here so that a waiting domain costs no write every minute; the reservation asks again, and decides
            picks = [(p["id"], probe_ticket(state["items"][p["id"]])) for p in plan(state)
                     if not spaced(state, state["items"][p["id"]], time.time())]
            if noted or len(peek(state, "ap54_hosts")) != met:
                service.store.save(fd, vid, state)
    sent = 0
    for ident, expected in picks:
        if service.stop.is_set():
            break
        sent += _attempt(service, ident, time.time(), expected=expected)
    return sent


def notes(state, t):
    """Say on a key that would be tested but for having no suitable model why it is not; take it back when it has one.
    True when anything moved."""
    changed, dup = False, _duplicates(state)
    for row in records(state):
        note = row.get("ap54_note") or {}
        if why_not(state, row, t, dup) == "no model":
            if not probe_mine(row, note) or note.get("text") != NO_MODEL or t - note.get("at", 0) > 12 * 3600:
                row["ap54_note"] = dict(probe_bind(row), at=t, text=NO_MODEL)
                changed = True
        elif note.get("text") == NO_MODEL and choose(state, row, t):  # not for the hour or the day's count
            del row["ap54_note"]
            changed = True
    return changed


def recently(state, name, t):
    """This domain was asked less than the wait ago, by the time on disk or by this process's own clock."""
    at = peek(state, "ap54_hosts").get(name)
    return bool(HOST_GAP) and (at is not None and 0 <= t - at < HOST_GAP or name in SENT and monotonic() - SENT[name] < HOST_GAP)


def unreadable(row):
    """No balance on screen for it: never read, not offered, failed, stale, or an old record whose unit is not known."""
    q = row.get("quota_v5") or {}
    return not (q.get("state") == "available" and not q.get("stale") and not obsolete(row))


def manual_model(state, row, t):
    """The model a test asked for by hand uses: the same flagship the automatic one would."""
    return choose(state, row, t)


def cannot(state, row, t):
    """Why this record cannot be tested by hand, or None. The switch, a pause, the day's one and the hours do not count."""
    if not keyed(row) or not testable(row):
        return "这一类记录不做实测"
    name = host(row)
    if not name or not row["base_url"].startswith("https://") or row["base_url"] != row["base_url"].strip() \
            or re.fullmatch(r"[0-9.]+|[0-9a-f:]+", name) or name == "localhost" or not direct_site(name) and cloudish(name):
        return "这个地址不支持实测（要是公网 https 地址）"
    if not manual_model(state, row, t):
        return "这把钥匙能用的型号里没有旗舰模型"
    if counted(state, t, "ap69_days")[0] >= MANUAL_LIMIT:
        return "今天手动实测已经 %d 次，到上限了" % MANUAL_LIMIT
    return None


def matches_ticket(row, entry):
    return bool(isinstance(entry, dict) and entry.get("confirm_paid") is True and row and keyed(row) and entry.get("binding") == probe_ticket(row))


def queued_binding(state, bound):
    items = state["items"]
    return any(matches_ticket(items.get(i), entry) and probe_key(items[i]) == bound
               for i, entry in peek(state, "ap69_queue").items())


def ask(state, ident, t, *, confirm_paid=False):
    """Put one key in the queue (the caller saves). None when it is in, or already was; else why it cannot be tested."""
    if confirm_paid is not True:
        return "请先确认付费实测"
    row = state["items"].get(ident)
    if row is None:
        return "这条记录已经不在了"
    why = cannot(state, row, t)
    if why:
        return why
    if not queued_binding(state, probe_key(row)):
        table(state, "ap69_queue")[ident] = dict(at=t, binding=probe_ticket(row), confirm_paid=True)
        row.pop("ap54_note", None)
    return None


def sweep_targets(state, t):
    """One record for each credential and address whose balance cannot be read and which can be tested."""
    dup, seen_bindings, out = _duplicates(state), set(), []
    for ident, row in state["items"].items():
        if ident not in dup and keyed(row) and testable(row) and unreadable(row) and not cannot(state, row, t):
            bound = probe_key(row)
            if bound not in seen_bindings:
                seen_bindings.add(bound)
                out.append(ident)
    return out


def sweep(state, t, *, confirm_paid=False):
    """Queue them all (the caller saves). The ids now waiting from this request."""
    picks = sweep_targets(state, t)[:max(0, MANUAL_LIMIT - counted(state, t, "ap69_days")[0])]
    picks = [ident for ident in picks if ask(state, ident, t, confirm_paid=confirm_paid) is None]
    queue = peek(state, "ap69_queue")
    if queue:
        state["ap69_batch"] = dict(ids=list(queue), at=t)
    return picks


def waits(state, ids, t):
    """{id: seconds until its turn} if these ids are sent in this order, one per domain every HOST_GAP."""
    free, out = {}, {}
    for ident in ids:
        row = state["items"].get(ident)
        if row is None or not keyed(row):
            continue
        name = host(row)
        if name not in free:
            at = peek(state, "ap54_hosts").get(name)
            free[name] = max(0, HOST_GAP - (t - at)) if at is not None and t >= at else 0
        out[ident] = free[name]
        free[name] += HOST_GAP
    return out


def progress(state, t):
    """The batch still running: how many it asked, how many are left, about how long; None when nothing is."""
    batch, queue = state.get("ap69_batch") or {}, peek(state, "ap69_queue")
    left = [ident for ident in batch.get("ids", []) if ident in queue]
    if not left:
        return None
    return dict(total=len(batch["ids"]), left=len(left), minutes=-int(-max(waits(state, list(queue), t).values(), default=0) // 60))


def views(state, t):
    """What the App needs about testing each record by hand: whether it can, whether it is waiting or out."""
    queue = peek(state, "ap69_queue")
    wait, pending = waits(state, list(queue), t), peek(state, "ap54_pending")
    bound_to = {probe_key(state["items"][i]): (i, e) for i, e in queue.items() if matches_ticket(state["items"].get(i), e)}
    out = {}
    for ident, row in state["items"].items():
        if not keyed(row) or not testable(row):
            continue
        why = cannot(state, row, t)
        view = dict(unreadable=unreadable(row), can=why is None, why=why or "", state="", minutes=0)
        bound = probe_key(row)
        if bound in bound_to:
            first, entry = bound_to[bound]
            seconds = wait.get(first, 0)
            view.update(state="sending" if entry.get("sending") or not seconds else "queued", minutes=-int(-seconds // 60))
        elif bound in pending:
            view["state"] = "sending"
        out[ident] = view
    return out


def manual_round(service):
    """One pass over the queue: at most one request per domain. How many are still waiting."""
    with service.store.locked() as fd:
        vid, state = service.store.load(fd)
        dropped = drop_unconfirmed(state)
        upgrade(state)
        queue = peek(state, "ap69_queue")
        if dropped:
            service.store.save(fd, vid, state)
        if not queue:
            return 0
        t = time.time()
        if settle(state, t):
            service.store.save(fd, vid, state)
        picks, hosts = [], set()
        for ident, entry in queue.items():
            row = state["items"].get(ident)
            name = host(row) if row is not None and keyed(row) else None
            if not entry.get("sending") and (name is None or name not in hosts and not recently(state, name, t)):
                picks.append(ident)
                hosts.add(name)
    for ident in picks:
        if service.stop.is_set():
            break
        _attempt(service, ident, time.time(), asked=True)
    with service.store.locked() as fd:
        return len(peek(service.store.load(fd)[1], "ap69_queue"))


def set_switch(state, on):
    """The only thing `on` and `off` do."""
    freeze_relays(state)
    state["settings"]["auto_probe"] = bool(on)


def report(state, t):
    """The lines `status` prints: the switch, today's count, why nothing is sent if the date is behind, the stopped keys."""
    total, _ = counted(state, t)
    lines = ["auto probe: %s | requests counted today %d of %d" % ("ON" if enabled(state) else "off", total, LIBRARY)]
    if day(t) < seen(state):
        lines.append("date is behind %s (today is %s): nothing is sent until %s" % (seen(state), day(t), seen(state)))
    stopped = len({probe_key(r) for r in records(state) if stopped_here(state, r)})
    if stopped:
        lines.append("%d keys are paused after a try that did not pass; automatic testing of each resumes after a clean test "
                     "by hand, or a change of its credential or address" % stopped)
    queue = peek(state, "ap69_queue")
    lines.append("tests by hand today %d of %d | waiting %d" % (counted(state, t, "ap69_days")[0], MANUAL_LIMIT, len(queue)))
    return lines


def main(argv):
    import os
    from production import APP, KeychainCodec
    from vault_data import Store
    if argv[1:2] == ["sweep"]:
        if argv[2:] != ["--confirm-paid"]:
            raise SystemExit("付费实测需要 sweep --confirm-paid")
        argv = argv[:2]
    os.umask(0o077)
    action = argv[1] if len(argv) == 2 else "status" if len(argv) == 1 else None
    if action not in ("status", "plan", "on", "off", "sweep-plan", "sweep"):
        raise SystemExit(__doc__)  # nothing the caller typed is repeated
    store = Store(APP / "vault", KeychainCodec(APP / "vault-crypto"))
    with store.locked() as fd:
        vid, state = store.load(fd)
        upgrade(state)
        if action in ("on", "off"):
            set_switch(state, action == "on")
            store.save(fd, vid, state)
        if action in ("sweep-plan", "sweep"):
            upgrade(state)
            t = time.time()
            picks = sweep_targets(state, t)
            wait = waits(state, picks, t)
            by_host = {}
            for ident in picks:
                row = state["items"][ident]
                by_host.setdefault(host(row), []).append("%s:%s" % (tail(row) or "-", manual_model(state, row, t)))
            for name, each in sorted(by_host.items(), key=lambda p: -len(p[1])):
                print("  %s x%d: %s" % (name, len(each), ", ".join(each)))
            print("%d requests, one per key; about %d minutes" % (len(picks), -int(-max(wait.values(), default=0) // 60)))
            if action == "sweep":
                print("queued %d; the running service sends them, the first within half a minute" % len(sweep(state, t, confirm_paid=True)))
                store.save(fd, vid, state)
        print(*report(state, time.time()), sep="\n")
        if action in ("plan", "on"):
            on = dict(state, settings=dict(state["settings"], auto_probe=True))
            for p in plan(on):
                print("  would test", p["host"], p["tail"] or "-", "with", ", ".join(p["models"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

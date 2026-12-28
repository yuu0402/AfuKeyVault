"""Quota projections. Inputs are scoped readings, never credentials or network clients."""
import re
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from v5_checks import moment, rows


def obj(value):
    return value if isinstance(value, dict) else {}


def num(value):
    if type(value) not in (int, float, str, Decimal) or len(str(value)) > 48:
        return None
    if isinstance(value, str) and not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", value):
        return None
    try:
        n = Decimal(str(value))
        if n.is_finite() and -18 <= n.as_tuple().exponent <= 15 and abs(n) <= 10**15:
            return n
    except InvalidOperation:
        pass
    return None


def text(value):
    return format(Decimal(value), "f") if value is not None else None


def bucket(name, unit, left, *, reset=None, expires=None, used=None, total=None):
    n = num(left)
    if n is None or unit not in ("CNY", "USD", "%", "次", "token", "站点额度", "站点单位"):
        return None
    if unit == "%" and not 0 <= n <= 100:
        return None
    if unit in ("次", "token") and (n < 0 or n != int(n)):
        return None
    end, expiry = moment(reset), moment(expires)
    if (reset is not None and not end) or (expires is not None and not expiry):
        return None
    return dict(name=name, unit=unit, remaining=text(n), used=text(num(used)),
                total=text(num(total)), reset_at=end, expires_at=expiry)


def decide(*constraints, need=None, relay=False, now=None):
    """Only simultaneous constraints for ONE target; alternatives and wallet components stay outside."""
    now = moment(now) if now is not None else datetime.now(timezone.utc).isoformat(timespec="seconds")
    active = [c for c in constraints if c and now and all(not c[k] or c[k] > now for k in ("reset_at", "expires_at"))]
    limits = {}
    for c in active:
        unit = c["unit"]
        if unit not in limits or num(c["remaining"]) < num(limits[unit]["remaining"]):
            limits[unit] = dict(c, remaining=text(max(0, num(c["remaining"]))))
    grade = "D" if relay else "B" if need else "A" if active else "C"
    partial = len(active) != len(constraints) or bool(need)
    single = next(iter(limits.values())) if len(limits) == 1 and not partial else None
    return dict(grade=grade, trust="中转自报，没核实" if relay else "官方读数" if grade == "A" else "未知",
                need=need, constraints=active, by_unit=limits, binding=single and single["name"],
                remaining=single and single["remaining"], unit=single and single["unit"],
                partial=partial)


def estimate(*, cap=None, spend=None, status=None):
    """cap/spend: {scope, period, unit, value}. No spend report is not zero usage."""
    a, b, s = obj(cap), obj(spend), obj(status)
    out = decide()
    out.update(usable=s.get("ok") if type(s.get("ok")) is bool else None,
               last_success=moment(s.get("last_success")), limited=s.get("limited") if type(s.get("limited")) is bool else None)
    maximum, used = num(a.get("value")), num(b.get("value"))
    if (all(a.get(k) and a[k] == b.get(k) for k in ("scope", "period", "unit"))
            and maximum is not None and used is not None and min(maximum, used) >= 0
            and bucket("上限", a["unit"], maximum) and bucket("已用", a["unit"], used)):
        out.update(trust="估算，仅扣本机可见用量", remaining=text(max(0, maximum - used)), unit=a["unit"])
    return out


def snapshot(q, *, plan=False, now=None):
    """Consume a fresh v5_checks snapshot of a direct vendor (not a relay or a router)."""
    q = obj(q)
    if q.get("state") != "available" or q.get("stale"):
        return decide()
    items = [q] + [d for d in rows(q.get("details")) if (plan and d.get("unit") == "%") or d.get("name") == "账户可用"]
    out = decide(*(bucket(c.get("name"), c.get("unit"), c.get("remaining"), used=c.get("used"),
                          total=c.get("total"), reset=c.get("reset_at"), expires=c.get("expires_at"))
                   for c in items), now=now)
    if type(q.get("platform_available")) is bool:
        out["platform_available"] = q["platform_available"]
    return out

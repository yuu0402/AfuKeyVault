"""Manual, single-model checks. Never scheduled. No retries or user-supplied payloads."""
import base64
from contextlib import contextmanager
from datetime import date
import json
import secrets
import struct
import time
import threading
import zlib

from asset_insights import authenticated
import flagship
import usable
import v5_checks as checks
import v5_state as vs
from v5_api import checked_model, deadline_run
from vault import HttpError
from vault_data import PublicFields
from vault_upstream import RefreshGuard, RefreshExpired

PAID = ('availability', 'stream', 'tools', 'vision', 'context')
LIMITS = dict(per_run=1, daily=30, per_key_daily=10, output_tokens=64, context_repeats=2048)


def reserve(state, row, *, preview=False):
    today = date.today().isoformat()
    meter = state.get('lab_meter', {})
    vs.require(meter.get('day', '') <= today, 429)  # fail closed across clock rollback
    if meter.get('day') != today:
        meter = dict(day=today, counts={})
    counts, key = meter['counts'], vs.probe_cred(row)
    vs.require(sum(counts.values()) < LIMITS['daily'] and counts.get(key, 0) < LIMITS['per_key_daily'], 429)
    if not preview:
        counts[key] = counts.get(key, 0) + 1
        state['lab_meter'] = meter


def catalog(call, privacy, history):
    row = call.row
    row['models'] = []  # read_models merges partial results; never advertise stale entries
    ok, docs = checks.read_models(row, call, privacy.safe)
    declared = {}
    for doc in docs:
        for item in usable.model_rows(doc):
            name = usable.model_id(item)
            if not name:
                continue
            for field in ('context_length', 'context_window', 'max_context_tokens', 'max_input_tokens', 'inputTokenLimit'):
                n = item.get(field)
                if type(n) is int and 0 < n < 10**9:
                    declared[name] = (n, field)
                    break
    status = {h['model']: h for h in history if h['what'] == 'availability'}
    models = []
    for name in row['models']:
        previous = status.get(name, {})
        n, source = declared.get(name, (None, None))
        models.append(dict(model=name, declared_context=n, context_field=source,
                           available=previous.get('ok'), checked_at=previous.get('at'),
                           testable=checks.conversational(name)))
    return dict(what='models', paid=False, ok=ok, models=models,
                partial=ok and row['models_status']['state'] == 'partial')


def color_fixture(style):
    # One tiny protocol fixture; never accepts a URL, file or photo from the caller.
    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data))
    answer, rgb = secrets.choice([('red', b'\xff\0\0'), ('green', b'\0\xff\0'), ('blue', b'\0\0\xff')])
    raw = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 64, 64, 8, 2, 0, 0, 0)) +
           chunk(b'IDAT', zlib.compress((b'\0' + rgb * 64) * 64)) + chunk(b'IEND', b''))
    data = base64.b64encode(raw).decode('ascii')
    uri = 'data:image/png;base64,' + data
    if style == 'anthropic':
        image = dict(type='image', source=dict(type='base64', media_type='image/png', data=data))
    elif style == 'responses':
        image = dict(type='input_image', image_url=uri)
    else:
        image = dict(type='image_url', image_url=dict(url=uri))
    return [image, dict(type='input_text' if style == 'responses' else 'text',
                        text='What solid color is the image? Return one word: red, green or blue.')], answer


def tool_check(call, model, nonce):
    path, style = vs.chat_route(call.row, model)
    schema = dict(type='object', properties=dict(value=dict(type='string')), required=['value'])
    tool = dict(name='echo', description='Echo the supplied value.', parameters=schema)
    messages = [dict(role='user', content='Call echo with value ' + nonce)]
    payload = dict(model=model, messages=messages)
    if style == 'anthropic':
        tool['input_schema'] = tool.pop('parameters')
        payload.update(tools=[tool], max_tokens=LIMITS['output_tokens'], tool_choice=dict(type='tool', name='echo'))
    elif style == 'responses':
        payload.pop('messages')
        payload.update(input=messages, tools=[dict(type='function', **tool)],
                       max_output_tokens=LIMITS['output_tokens'], tool_choice='required')
    else:
        arg = 'max_completion_tokens' if checks.normalized(model).startswith(('gpt-5', 'gpt-6', 'gpt-7', 'o1', 'o3', 'o4')) else 'max_tokens'
        payload.update(tools=[dict(type='function', function=tool)], tool_choice='required', **{arg: LIMITS['output_tokens']})
    doc = call(path, payload)
    try:
        if doc.get('error') or (doc.get('model') and (not isinstance(doc['model'], str) or
                                                     not flagship.same(model, doc['model']))):
            return False
        if style == 'anthropic':
            if doc.get('stop_reason') not in (None, 'tool_use'):
                return False
            fn, = [x for x in doc['content'] if x['type'] == 'tool_use']
            args = fn['input']
        else:
            if style == 'responses':
                if doc.get('status') not in (None, 'completed'):
                    return False
                fn, = [x for x in doc['output'] if x['type'] == 'function_call']
            else:
                if doc['choices'][0].get('finish_reason') not in (None, 'tool_calls'):
                    return False
                invocation, = doc['choices'][0]['message']['tool_calls']
                fn = invocation['function']
            args = json.loads(fn['arguments'])
        return fn['name'] == 'echo' and args == {'value': nonce}
    except (KeyError, ValueError, IndexError, TypeError, RecursionError):
        return False


def measure(call, what, model, privacy):
    guard = call.guard
    guard.phase = 'test'
    nonce = secrets.token_hex(4)
    out = dict(what=what, model=model, paid=True, at=vs.now(), ok=False, first_ms=None,
               input_tokens=None, output_tokens=None, tokens_per_second=None, cause=None)
    start = time.monotonic()
    cause = None
    if what == 'tools':
        out['ok'] = tool_check(call, model, nonce)
    else:
        prompt, expected = 'Reply with OK.', None
        if what == 'context':
            prompt = 'Code: ' + nonce + '\n' + ' x' * LIMITS['context_repeats'] + '\nReturn only the code from the start.'
            expected = nonce
            out['input_bytes'] = len(prompt.encode())
        elif what == 'vision':
            prompt, expected = color_fixture(vs.chat_route(call.row, model)[1])
        call.stream = what == 'stream'
        result = checks.complete(call, model, prompt, LIMITS['output_tokens'], privacy.safe)
        cause = result.get('cause')
        out.update(input_tokens=result.get('input_tokens'), output_tokens=result.get('output_tokens'))
        out['ok'] = result['ok'] and not result.get('think_only', False)
        if result.get('model_reported') and not flagship.same(model, result['model_reported']):
            out.update(ok=False, cause='model_mismatch')
        if out['ok'] and expected and result['reply'].strip().lower() != expected:
            out.update(ok=False, cause='wrong_answer')
        if call.stream:
            out['first_ms'] = getattr(guard, 'visible_ms', None)
            if out['ok'] and out['first_ms'] is None:
                out.update(ok=False, cause='not_streamed')
    out['total_ms'] = round((time.monotonic() - start) * 1000)
    if out['ok'] and out['output_tokens'] and out['total_ms']:
        out['tokens_per_second'] = round(1000 * out['output_tokens'] / out['total_ms'], 2)
    if not out['ok'] and not out['cause']:
        out['cause'] = cause or call.failure or ('http_error' if call.status[-1] != 200 else 'not_verified')
    return out


def handle(service, auth, ident, body=None):
    store = service.store

    def load(fd):
        vid, state = store.load(fd)
        authenticated(state, auth)
        row = state['items'].get(ident)
        vs.require(row, 404)
        vs.require(vs.testable(row) and row.get('key'), 409)
        privacy = PublicFields(state['items'].values(), [{'key': r['secret']} for r in state.get('secrets', {}).values()])
        return vid, state, row, privacy

    with store.locked() as fd:
        vid, state, row, privacy = load(fd)
        binding = vs.quota_version(row)
        history = [h for k, h in state.get('lab_history', []) if k == binding and privacy.safe(h['model'])]
        if body is None:
            return dict(history=history, limits=LIMITS, tests=[dict(what=w, paid=w != 'models') for w in ('models', *PAID)])
        vs.require(service.online and not service.local_only, 409)
        what = body.get('what')
        if what == 'models':
            vs.fields(body, {"version", 'what'})
            vs.require_version(row, body)
        else:
            vs.fields(body, {"version", 'what', 'model', 'confirm_paid'})
            vs.require(what in PAID)
            if body.get('confirm_paid') is not True:
                vs.fail(400, "confirm_paid", "实测可能扣费，请更新客户端并明确确认扣费后再试。")
            vs.require_version(row, body)
            model = checked_model(body.get('model'), privacy)
            vs.require(checks.conversational(model))
            reserve(state, row)
        vs.require(service.lanes.acquire(False), 503)
        try:
            if what != 'models':
                store.save(fd, vid, state)
        except Exception:
            service.lanes.release()
            raise

    def validate(fd, metadata):
        current, fresh, live, fields = load(fd)
        vs.require(current == vid and vs.quota_version(live) == binding and
                   live.get('auth_style') == row.get('auth_style'), 409)
        vs.require(all(fields.safe(str(x)) for x in metadata), 409)
        return fresh, fields

    @contextmanager
    def authorize(metadata):
        with store.locked() as fd:
            validate(fd, metadata)
            yield

    guard = RefreshGuard(authorize, 45)
    guard.lane_owner = threading.Event()

    def run():
        try:
            call = checks.Call(row, service.send, guard)
            result = catalog(call, privacy, history) if what == 'models' else measure(call, what, model, privacy)
            with store.locked() as fd:
                fresh, fields = validate(fd, ())
                guard.check()
                if what == 'models':
                    result['models'] = [m for m in result['models'] if fields.safe(m['model'])]
                    if result["ok"] and not result["partial"]:
                        live = fresh["items"][ident]
                        names = [m["model"] for m in result["models"]]
                        if not vs.official(vs.site(live)):
                            from quota.integration import catalog as remember
                            remember(live, names)
                        live.update(models=names, models_status=row["models_status"])
                        store.save(fd, vid, fresh, before_replace=guard.check)
                else:
                    vs.require(fields.safe(model), 409)
                    if what in ("availability", "stream"):
                        live = fresh["items"][ident]
                        vs.bind_quota(live)
                        sample = {k:result[k] for k in ("model", "what", "ok", "at", "cause", "first_ms")}
                        live["quota_trials"] = (live.get("quota_trials", []) + [sample])[-64:]
                    fresh["lab_history"] = (fresh.get("lab_history", []) + [[binding, result]])[-240:]
                    store.save(fd, vid, fresh, before_replace=guard.check)
            return result
        finally:
            service.lanes.release()

    try:
        return deadline_run(run, guard)
    except RefreshExpired:
        raise HttpError(503) from None
    finally:
        if not guard.lane_owner.is_set():
            service.lanes.release()

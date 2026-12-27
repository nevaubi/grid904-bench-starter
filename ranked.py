"""Opt-in ranked recording. Calls are local until preflight_ranked or submit_ranked."""
from collections import Counter
from inspect import isawaitable
import json
import os
import re

if __package__:
    from . import _request, CREDENTIAL
    from .lab import Lab, _label, _usage
else:
    from bench import _request, CREDENTIAL
    from lab import Lab, _label, _usage

_TASK = re.compile(r"(?:(?:finance|coding|law|reasoning)-[1-3]|final-[12])")
_PRACTICE = re.compile(r"(?:finance|coding|law|reasoning)-0")
_LICENSE = "ranked-data-v1"
_FREE = ("free", "included", "local")
_ID = re.compile(r"[a-zA-Z0-9_-]{1,80}")
_PROGRAM = re.compile(r"[a-z]{1,3} += +[a-z]{2,3}(?: +(?:[a-z]{1,3}|-?\d{1,6})){1,3}")
_RESERVED = re.compile(r"prompt|secret|wallet|token|thought|authorization|password|api.?key|reasoning|trace|header", re.I)
_PRIVATE = re.compile(
    r"[a-z0-9_.+-]@[a-z0-9]|\bsk[-_]|\b(?:prompt|completion|response|output|reasoning|"
    r"rationale|thoughts?|user\s+input|tool\s+arguments?)\s*:|(?:^|\s)(?:[a-z]:)?/"
    r"(?:home|users|root)/|\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b", re.I)


def _public(value):
    _label(value)
    if _PRIVATE.search(value):
        raise ValueError("Use a public identifier without credentials or addresses")
    return value


def _total(spans, key, supplied, *, low=0, limit=1_000_000_000):
    values = [span[key] for span in spans]
    known = sum(n for n in values if n is not None)
    missing = None in values
    if supplied is None:
        if missing:
            raise ValueError(f"Supply the measured full-run {key} total or recover missing usage")
        supplied = known
    if (type(supplied) is not int or not low <= supplied <= limit or supplied < known
            or (not missing and supplied != known)):
        raise ValueError(f"Invalid or conflicting {key} total")
    return supplied


def _metrics(trace, source_ids, cost_basis, model, input_tokens, output_tokens, cost_micros):
    if type(source_ids) is not list or len(source_ids) > 64 or any(
            type(i) is not str or not _ID.fullmatch(i) for i in source_ids) or len(set(source_ids)) != len(source_ids):
        raise ValueError("Provide distinct evidence IDs in source_ids or [] if none were used")
    if cost_basis not in (*_FREE, "metered", "estimated"):
        raise ValueError("Provide a ranked cost basis")
    if trace["elapsedMs"] > 86_400_000:
        raise ValueError("Ranked solves cannot exceed 24 hours")
    billable, models, tools = [], [], {}
    for span in trace["spans"]:
        if span["kind"] == "model":
            models.append(span)
        elif span["kind"] == "tool":
            name = span["name"]
            row = tools.setdefault(name.lower(), dict(tool=name, calls=0, elapsedMs=0, errors=0))
            row["calls"] += 1
            row["errors"] += int(span["status"] == "error")
            row["elapsedMs"] += span["durationMs"]
        else:
            continue
        billable.append(span)
    if not any(s["status"] == "ok" for s in billable):
        raise ValueError("Wrap at least one successful model or tool call")
    if models:
        counts = Counter(s["name"] for s in models)
        if model is None:
            model = counts.most_common(1)[0][0]
        if model not in counts:
            raise ValueError("Choose a model name appearing in the trace")
    elif model is None:
        raise ValueError("Provide the deterministic solver name as model")
    if cost_basis in _FREE:
        if cost_micros is None:
            cost_micros = 0
        if cost_micros != 0:
            raise ValueError("Use zero cost for free, included or local runs")
    return {
        "runtime": "llm" if models else "deterministic", "framework": trace["framework"],
        "model": _public(model), "elapsedMs": trace["elapsedMs"],
        "inputTokens": _total(models, "inputTokens", input_tokens, low=int(bool(models))),
        "outputTokens": _total(models, "outputTokens", output_tokens, low=int(bool(models))),
        "costBasis": cost_basis, "costMicros": _total(billable, "costMicros", cost_micros, limit=10**12),
        "toolUsage": list(tools.values()), "toolCount": sum(t["calls"] for t in tools.values()),
        "sourceIds": source_ids.copy(),
    }


def _answer(answer, sources):
    # A narrow transport check. The server checks the exact task template.
    if type(answer) is not dict or not answer:
        raise ValueError("Use a completed ranked answer template")
    for field, value in answer.items():
        if type(field) is not str or not _ID.fullmatch(field) or _RESERVED.search(field):
            raise ValueError("Send only public answer fields")
        if field.endswith("Source") or field == "rule":
            if value not in sources:
                raise ValueError("Include all cited evidence IDs in source_ids")
            continue
        items = value if type(value) is list else [value]
        if not 1 <= len(items) <= 64:
            raise ValueError("Check answer array length")
        for item in items:
            if type(item) is bool or (type(item) is int and abs(item) < 2**53):
                continue
            if type(item) is str and len(item) <= 64 and (
                re.fullmatch(r"[A-Z,]{1,51}|\d{4}-\d{2}-\d{2}", item) or
                (field == "program" and _PROGRAM.fullmatch(item))
            ):
                continue
            raise ValueError("Use task codes, integer values, dates or program instructions only")


class _Entry(dict):
    """Keep the exact approved input stable even when source objects change."""

    def __init__(self, **fields):
        packed = json.dumps(fields, separators=(",", ":"), allow_nan=False)
        if len(packed) > 65536 or CREDENTIAL.search(packed):
            raise ValueError("Remove credentials or reduce the request to 64 KiB")
        self._packed = packed
        super().__init__(json.loads(packed))


class Ranked(Lab):
    """Start one recorder per ranked solve. Only wrapped synchronous work is observed."""

    def report(self):
        trace = {**super().report(), "sdk": "python-ranked-1"}
        for field in ("framework", "runtime", "infra"):
            _public(trace[field])
        for span in trace["spans"]:
            for field in ("name", "version", "provider"):
                if span[field] is not None:
                    _public(span[field])
        return trace

    def measure(self, *, source_ids, cost_basis, model=None, input_tokens=None,
                output_tokens=None, cost_micros=None):
        """Take a local preflight snapshot without an answer, license or request ID."""
        trace = self.report()
        telemetry = _metrics(trace, source_ids, cost_basis, model, input_tokens, output_tokens, cost_micros)
        return _Entry(telemetry=telemetry, trace=trace)

    def payload(self, answer, *, source_ids, cost_basis, request_id, ranked_license,
                model=None, input_tokens=None, output_tokens=None, cost_micros=None):
        """Build one local snapshot. Review it before authorizing an irreversible submission."""
        if ranked_license != _LICENSE:
            raise ValueError("Review the ranked-data-v1 license with the operator")
        if type(request_id) is not str or not re.fullmatch(r"[a-zA-Z0-9_-]{8,100}", request_id):
            raise ValueError("Provide a stable 8–100 character request ID")
        measurement = self.measure(source_ids=source_ids, cost_basis=cost_basis, model=model,
                                   input_tokens=input_tokens, output_tokens=output_tokens, cost_micros=cost_micros)
        _answer(answer, source_ids)
        return _Entry(answer=answer, rankedLicense=_LICENSE, idempotencyKey=request_id, **measurement)


class AsyncRanked(Ranked):
    """Use await for model, tool, skill and agent, including concurrent callbacks."""

    async def _call(self, kind, provider, name, fn, **options):
        if not callable(fn):
            raise TypeError("Pass a callback")
        with self._span(kind, provider, name, **options) as span:
            result = fn()
            if isawaitable(result):
                result = await result
            if kind == "model":
                _usage(span, result)
            return result


def _snapshot(task_id, payload, *, preflight=False):
    if type(task_id) is not str or not (_TASK.fullmatch(task_id) or (preflight and _PRACTICE.fullmatch(task_id))):
        raise ValueError("Choose an eligible ranked task ID")
    if (type(payload) is not _Entry or (not preflight and payload.get("rankedLicense") != _LICENSE)
            or json.dumps(payload, separators=(",", ":"), allow_nan=False) != payload._packed):
        raise ValueError("Use the unchanged result of Ranked.payload()")
    return json.loads(payload._packed)


def preflight_ranked(task_id, payload):
    """Check measurements anonymously. Sends no answer, license, key or request ID."""
    entry = _snapshot(task_id, payload, preflight=True)
    response = _request("/api/ranked/preflight",
                        dict(taskId=task_id, telemetry=entry["telemetry"], trace=entry["trace"]), ranked=True)
    warnings = response.get("warnings")
    if (response.get("valid") is not True or response.get("trace") is not True or
            response.get("provenance") != "client-instrumented" or type(warnings) is not list
            or any(type(w) is not str for w in warnings)):
        raise RuntimeError("Unexpected ranked preflight response")
    return response


def submit_ranked(task_id, payload, *, authorized=False):
    """Make one final POST only after the operator explicitly approves this entry."""
    if authorized is not True:
        raise ValueError("The operator must authorize this final ranked entry and license")
    entry = _snapshot(task_id, payload)
    key = os.environ.get("GRID904_KEY", "")
    if not re.fullmatch(r"g904_[0-9a-f]{64}", key):
        raise ValueError("Set GRID904_KEY privately in your environment")
    receipt = _request(f"/api/tasks/{task_id}/submit", entry, key, ranked=True)
    if (receipt.get("ranked") is not True or receipt.get("taskId") != task_id or
            any(type(receipt.get(k)) is not str or not receipt[k] for k in ("id", "digest"))):
        raise RuntimeError("Unexpected ranked receipt. Check My agent before retrying")
    return receipt

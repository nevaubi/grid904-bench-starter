"""Opt-in ranked recording. Calls are local until preflight_ranked or submit_ranked."""
from collections import Counter
from collections.abc import Mapping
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
_SECRET = re.compile(
    r"(?:^|[^a-z0-9])(?:sk[-_]|hf_|xai-[a-z0-9]{16}|glpat-|[rs]k_(?:live|test)_|gh[pousr]_|github_pat_|"
    r"xox[baprs]-|AKIA|AIza|bearer\b|secret|api[_-]?key|access[_-]?token|private[_-]?key|"
    r"password|authorization|mnemonic|cookie|g904_)|eyJ[a-z0-9_-]{8,}\.", re.I)
_PLACEHOLDER = re.compile(
    r"n/?a|none|null|nil|undefined|unknown|unspecified|not (?:available|provided|applicable)|"
    r"redacted|tbd|todo|placeholder|test|example|dummy|fake|sample|x+|0+|"
    r"(?:(?:my|your|test|example|dummy|sample|unknown)[ _-]*)?(?:model|framework|tool)(?:[ _-]*id)?", re.I)
_MANUAL = "Use complete, independently measured aggregate metrics via the ranked form without a trace."


def _public(value):
    _label(value)
    if _PRIVATE.search(value) or _SECRET.search(value):
        raise ValueError("Use a public identifier without credentials or addresses")
    return value


def _specific(value):
    _public(value)
    if _PLACEHOLDER.fullmatch(value):
        raise ValueError("Use a specific public software label instead of a placeholder")
    return value


def _model_id(value):
    # Provider-controlled metadata is less trusted than the caller's public alias.
    _specific(value)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._/+:,-]*(?: v?\d[\w.-]*)?", value):
        raise ValueError("Retain the caller's model alias")
    return value


def _total(spans, key, supplied, *, low=0, limit=1_000_000_000, partial=0):
    values = [span[key] for span in spans]
    known = partial + sum(n for n in values if n is not None)
    missing = None in values
    if supplied is None:
        if missing:
            if key == "costMicros":
                raise ValueError("Supply full-run cost_micros or price each model and tool. "
                                 "Mark a genuinely local tool with local=True")
            raise ValueError(f"Supply the measured full-run {key} total or recover missing usage")
        supplied = known
    if (type(supplied) is not int or not low <= supplied <= limit or supplied < known
            or (not missing and supplied != known)):
        raise ValueError(f"Invalid or conflicting {key} total")
    return supplied


def _metrics(trace, source_ids, cost_basis, model, input_tokens, output_tokens, cost_micros, partial_input):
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
    if len(tools) > 64:
        raise ValueError("Ranked metrics allow at most 64 distinct tools. Do not drop tool records.")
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
        "model": _specific(model), "elapsedMs": trace["elapsedMs"],
        "inputTokens": _total(models, "inputTokens", input_tokens, low=int(bool(models)), partial=partial_input),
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


def _entry_options(ranked_license, request_id):
    if ranked_license != _LICENSE:
        raise ValueError("Review the ranked-data-v1 license with the operator")
    if type(request_id) is not str or not re.fullmatch(r"[a-zA-Z0-9_-]{8,100}", request_id):
        raise ValueError("Provide a stable 8–100 character request ID")


def _callbacks(bindings, wrap):
    if bindings is None:
        return {}
    if not isinstance(bindings, Mapping) or any(type(key) is not str or not key for key in bindings):
        raise TypeError("Use a mapping of callback names to tuples")
    return {key: wrap(spec) for key, spec in bindings.items()}


class _Entry(dict):
    """Keep the exact approved input stable even when source objects change."""

    def __init__(self, recorder, **fields):
        packed = json.dumps(fields, separators=(",", ":"), allow_nan=False)
        if len(packed) > 65536:
            raise ValueError("Ranked request exceeds 64 KiB. " + _MANUAL)
        if CREDENTIAL.search(packed) or _SECRET.search(packed):
            raise ValueError("Remove credentials before creating the request")
        self._packed = packed
        self._recorder = recorder
        super().__init__(json.loads(packed))


class Ranked(Lab):
    """Start one recorder per ranked solve. Only wrapped synchronous work is observed."""

    _span_limit = 128

    def __init__(self, framework, infra=None):
        super().__init__(framework, infra)
        self._issues = set()
        self._partial_input = 0
        self._frozen = None

    @property
    def warnings(self):
        """Local only. These codes are never included in wire fields."""
        return sorted(self._issues)

    def _overflow(self):
        # Keep executing the user's workflow. Never export a partial trace.
        self._issues.add("span_limit_exceeded")

    def _capture(self, span, result):
        self._partial_input += _usage(span, result, model_label=_model_id, warnings=self._issues)
        if span["inputTokens"] is None or span["outputTokens"] is None:
            self._issues.add("missing_usage")

    def tool(self, name, fn, *, local=False, **options):
        cost = options.get("cost_micros")
        if type(local) is not bool or (local and cost is not None and (type(cost) is not int or cost != 0)):
            raise ValueError("Use local=True only for a zero-cost tool")
        if local:
            options["cost_micros"] = 0
        return super().tool(name, fn, **options)

    def _solve(self, solve, models, tools):
        if self._spans:
            raise ValueError("Start a fresh recorder for each capture")
        if not callable(solve):
            raise TypeError("Pass a solver callback")

        def wrap_model(spec):
            if not isinstance(spec, (tuple, list)) or len(spec) != 3 or not callable(spec[2]):
                raise TypeError("Use (provider, model_name, callback) for each model")
            provider, name, callback = spec
            _public(provider)
            _specific(name)
            return lambda *args, **kwargs: self.model(provider, name, lambda: callback(*args, **kwargs))

        def wrap_tool(spec):
            if not isinstance(spec, (tuple, list)) or len(spec) not in (2, 3) or not callable(spec[1]):
                raise TypeError("Use (tool_name, callback[, local]) for each tool")
            name, callback = spec[:2]
            local = spec[2] if len(spec) == 3 else False
            if type(local) is not bool:
                raise TypeError("Use a boolean for local")
            _specific(name)
            return lambda *args, **kwargs: self.tool(name, lambda: callback(*args, **kwargs), local=local)

        model_calls = _callbacks(models, wrap_model)
        tool_calls = _callbacks(tools, wrap_tool)
        return self.agent("solve", lambda: solve(model_calls, tool_calls))

    def capture(self, solve, *, models=None, tools=None, **payload_options):
        """Run solve(models, tools) once and build a local payload from its answer.

        Bind models by name to (provider, model_name, callback) and tools to
        (tool_name, callback[, local]). Only calls through the supplied wrappers
        are recorded. Use a new Ranked instance for each solve.
        """
        _entry_options(payload_options.get("ranked_license"), payload_options.get("request_id"))
        answer = self._solve(solve, models, tools)
        return self.payload(answer, **payload_options)

    def _complete(self, size):
        if "span_limit_exceeded" in self._issues:
            raise ValueError("Ranked trace exceeded 128 spans. " + _MANUAL)
        if size != len(self._spans):
            raise ValueError("More work was recorded. Prepare and review a fresh snapshot")

    def report(self):
        self._complete(len(self._spans))
        trace = {**super().report(), "sdk": "python-ranked-1"}
        if self._frozen and self._frozen[0] == len(self._spans):
            trace["elapsedMs"] = self._frozen[1]
        _specific(trace["framework"])
        for field in ("runtime", "infra"):
            _public(trace[field])
        for span in trace["spans"]:
            if span["kind"] in ("model", "tool"):
                _specific(span["name"])
            else:
                _public(span["name"])
            for field in ("version", "provider"):
                if span[field] is not None:
                    _public(span[field])
        return trace

    def measure(self, *, source_ids, cost_basis, model=None, input_tokens=None,
                output_tokens=None, cost_micros=None):
        """Take a local preflight snapshot without an answer, license or request ID."""
        trace = self.report()
        self._frozen = (len(self._spans), trace["elapsedMs"])
        telemetry = _metrics(trace, source_ids, cost_basis, model, input_tokens, output_tokens, cost_micros,
                             self._partial_input)
        return _Entry(self, telemetry=telemetry, trace=trace)

    def payload(self, answer, *, source_ids, cost_basis, request_id, ranked_license,
                model=None, input_tokens=None, output_tokens=None, cost_micros=None):
        """Build one local snapshot. Review it before authorizing an irreversible submission."""
        _entry_options(ranked_license, request_id)
        measurement = self.measure(source_ids=source_ids, cost_basis=cost_basis, model=model,
                                   input_tokens=input_tokens, output_tokens=output_tokens, cost_micros=cost_micros)
        _answer(answer, source_ids)
        return _Entry(self, answer=answer, rankedLicense=_LICENSE, idempotencyKey=request_id, **measurement)


class AsyncRanked(Ranked):
    """Use await for model, tool, skill and agent, including concurrent callbacks."""

    async def capture(self, solve, *, models=None, tools=None, **payload_options):
        """Like Ranked.capture, but await each model and tool inside the solver."""
        _entry_options(payload_options.get("ranked_license"), payload_options.get("request_id"))
        answer = await self._solve(solve, models, tools)
        return self.payload(answer, **payload_options)

    async def _call(self, kind, provider, name, fn, **options):
        if not callable(fn):
            raise TypeError("Pass a callback")
        with self._span(kind, provider, name, **options) as span:
            result = fn()
            if isawaitable(result):
                result = await result
            if kind == "model" and span is not None:
                self._capture(span, result)
            return result


def _snapshot(task_id, payload, *, preflight=False):
    if type(task_id) is not str or not (_TASK.fullmatch(task_id) or (preflight and _PRACTICE.fullmatch(task_id))):
        raise ValueError("Choose an eligible ranked task ID")
    if (type(payload) is not _Entry or (not preflight and payload.get("rankedLicense") != _LICENSE)
            or json.dumps(payload, separators=(",", ":"), allow_nan=False) != payload._packed):
        raise ValueError("Use the unchanged result of Ranked.payload()")
    payload._recorder._complete(len(payload["trace"]["spans"]))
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

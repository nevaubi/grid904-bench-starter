"""Local synchronous telemetry for a single Grid904 research task. See lab.md."""
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from inspect import isawaitable, iscoroutine, iscoroutinefunction
import platform
import re
from time import perf_counter_ns

_LABEL = re.compile(r"[A-Za-z0-9.:/_()@+, -]{1,80}")
_PRIVATE = re.compile(
    r"(?:@[a-z0-9.-]+\.[a-z]{2,}\b|:\/\/|www\.|g904_|\b(?:bearer|password|mnemonic|secret|"
    r"authorization|api[ _-]?key|private[ _-]?key|chain[ _-]?of[ _-]?thought|raw[ _-]?thoughts?)\b|"
    r"(?:sk[-_](?:proj-|ant-|live_|test_|[a-z0-9_-]{12})|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|AIza)|"
    r"[a-f0-9]{32,}|eyJ[a-z0-9_-]{8,}\.[a-z0-9_-]+\.)",
    re.I | re.ASCII,
)
_COUNTERS = ("inputTokens", "outputTokens", "cachedTokens", "reasoningTokens")


def _label(value):
    if (type(value) is not str or not _LABEL.fullmatch(value)
            or not re.search(r"[A-Za-z0-9]", value) or value != value.strip() or _PRIVATE.search(value)):
        raise ValueError("Use a short, public technical label")
    return value


def _count(value, limit=1_000_000_000):
    return value if type(value) is int and 0 <= value <= limit else None


def _read(source, field):
    # Read only known fields from either a dictionary or a provider SDK object.
    # A malformed optional attribute must not turn a successful API call into a retry.
    try:
        return source.get(field) if isinstance(source, Mapping) else getattr(source, field, None)
    except Exception:
        return None


def _usage(span, response, *, model_label=_label, warnings=None):
    model = _read(response, "model")
    if model is not None:
        try:
            span["name"] = model_label(model)
        except ValueError:
            if warnings is not None:
                warnings.add("model_alias_retained")
    usage = _read(response, "usage")
    # Ranked integrations may expose already-normalized totals. Never combine
    # different objects or add cached reads to an inclusive count twice.
    if warnings is not None:
        if usage is None:
            metadata = _read(response, "usage_metadata")
            if metadata is not None:
                span.update(
                    inputTokens=_count(_read(metadata, "input_tokens")),
                    outputTokens=_count(_read(metadata, "output_tokens")),
                    cachedTokens=_count(_read(_read(metadata, "input_token_details"), "cache_read")),
                    reasoningTokens=_count(_read(_read(metadata, "output_token_details"), "reasoning")),
                )
                return 0
        elif _read(usage, "inputTokens") is not None or _read(usage, "outputTokens") is not None:
            cached = _read(usage, "cachedInputTokens")
            reasoning = _read(usage, "reasoningTokens")
            span.update(
                inputTokens=_count(_read(usage, "inputTokens")),
                outputTokens=_count(_read(usage, "outputTokens")),
                cachedTokens=_count(cached if cached is not None else
                                    _read(_read(usage, "inputTokenDetails"), "cacheReadTokens")),
                reasoningTokens=_count(reasoning if reasoning is not None else
                                       _read(_read(usage, "outputTokenDetails"), "reasoningTokens")),
            )
            return 0
    chat = _read(usage, "prompt_tokens") is not None
    inp, out = ("prompt_tokens", "completion_tokens") if chat else ("input_tokens", "output_tokens")
    total = _count(_read(usage, inp))
    cached = _count(_read(_read(usage, inp + "_details"), "cached_tokens"))
    read = _read(usage, "cache_read_input_tokens")
    write = _read(usage, "cache_creation_input_tokens")
    minimum = 0
    if read is not None or write is not None or (span["provider"].lower() == "anthropic"
                                                and not (warnings is not None and chat)):
        # Anthropic excludes both cache reads and writes from input_tokens.
        cached = _count(read)
        parts = (total, _count(read), _count(write))
        total = _count(sum(parts)) if None not in parts else None
        if total is None and warnings is not None:
            warnings.add("anthropic_input_incomplete")
            minimum = sum(n for n in parts if n is not None)
    span.update(
        inputTokens=total, cachedTokens=cached, outputTokens=_count(_read(usage, out)),
        reasoningTokens=_count(_read(_read(usage, out + "_details"), "reasoning_tokens")),
    )
    return minimum


class Lab:
    """Wrap completed, synchronous calls. Create a fresh Lab after claiming each task."""

    _span_limit = 64

    def _overflow(self):
        raise ValueError("A run can contain at most 64 spans")

    def _capture(self, span, result):
        _usage(span, result)

    def __init__(self, framework, infra=None):
        self._framework = _label(framework)
        self._infra = _label(infra if infra is not None else f"{platform.system()} {platform.machine()}".strip())
        self._runtime = _label(f"{platform.python_implementation()} {platform.python_version()}")
        self._parent = ContextVar("lab_parent", default=None)
        self._orphan = False
        self._spans = []
        self._started = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        self._origin = perf_counter_ns()

    def _ms(self):
        return (perf_counter_ns() - self._origin) // 1_000_000

    @contextmanager
    def _span(self, kind, provider, name, *, version="unspecified", round=None, attempt=1, cost_micros=None):
        if len(self._spans) >= self._span_limit:
            self._overflow()
            yield None
            return
        parent = self._parent.get()
        if parent is not None and parent["status"] is not None:
            raise RuntimeError("Parent span already closed")
        if round is None:
            round = parent["round"] if parent else 1
        if not _count(round, 64) or not _count(attempt, 64):
            raise ValueError("round and attempt must be integers from 1 to 64")
        if cost_micros is not None and (kind not in ("model", "tool")
                                        or _count(cost_micros, 1_000_000_000_000) is None):
            raise ValueError("Invalid cost in microdollars")
        span = {
            "id": len(self._spans) + 1, "parent": parent["id"] if parent else None,
            "kind": kind, "name": _label(name), "version": _label(version),
            "round": round, "attempt": attempt, "startMs": self._ms(), "durationMs": 0,
            "status": None, "provider": _label(provider) if kind == "model" else None,
            **dict.fromkeys(_COUNTERS), "costMicros": cost_micros,
        }
        self._spans.append(span)
        token = self._parent.set(span)
        try:
            yield span
            span["status"] = "ok"
        finally:
            span["durationMs"] = self._ms() - span["startMs"]
            if span["status"] is None:
                span["status"] = "error"
            if parent is not None and parent["status"] is not None:
                self._orphan = True
            self._parent.reset(token)

    def _call(self, kind, provider, name, fn, **options):
        if not callable(fn) or iscoroutinefunction(fn):
            raise TypeError("Pass a synchronous callback")
        with self._span(kind, provider, name, **options) as span:
            result = fn()
            if isawaitable(result):
                if iscoroutine(result):
                    result.close()
                raise TypeError("Python Lab requires a synchronous callback")
            if kind == "model" and span is not None:
                self._capture(span, result)
            return result

    def model(self, provider, name, fn, **options):
        return self._call("model", provider, name, fn, **options)

    def tool(self, name, fn, **options):
        return self._call("tool", None, name, fn, **options)

    def skill(self, name, fn, **options):
        return self._call("skill", None, name, fn, **options)

    def agent(self, name, fn, **options):
        return self._call("agent", None, name, fn, **options)

    def report(self):
        if self._orphan:
            raise RuntimeError("A child ran past its parent. Await all calls within their parent")
        if any(s["status"] is None for s in self._spans):
            raise RuntimeError("Wait for every span to finish")
        return {
            "sdk": "python-lab-1", "framework": self._framework,
            "infra": self._infra, "runtime": self._runtime,
            "startedAt": self._started, "elapsedMs": max(1, self._ms()),
            "spans": [s.copy() for s in self._spans],
        }

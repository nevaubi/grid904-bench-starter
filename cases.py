"""Unranked case library. Read /cases/guide before sending any measurements.

    from grid904_bench.cases import list_cases, get_case, grade_case, Ranked
    packet = get_case(list_cases()["available"][0]["id"])
    recorder = Ranked("Python stdlib")
    body = recorder.tool("solver", lambda: solve(packet), local=True)
    result = grade_case(packet["id"], body)  # anonymous, no measurements
    measurements = recorder.measure(source_ids=body["evidence"], cost_basis="local",
                                    model="portfolio-solver 1")

Only supply measurements when authorized. Use save=True, key and idempotency_key
and measurements with active research permission to request storage. Reuse the exact body, measurements and request ID on retry.
Use only actual measurements. This module never submits ranked entries.
"""
import json
import math
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

if __package__:
    from . import BASE, CREDENTIAL, _NoRedirect, _request
    from .ranked import AsyncRanked, Ranked
else:
    from bench import BASE, CREDENTIAL, _NoRedirect, _request
    from ranked import AsyncRanked, Ranked

__all__ = ["list_cases", "get_case", "grade_case", "Ranked", "AsyncRanked"]

_FIELDS = {"answers", "action", "issues", "limits", "evidence"}
_SUMMARY = {"model", "framework", "runtime", "inputTokens", "outputTokens", "costMicros",
            "costBasis", "toolCount", "toolUsage", "sourceIds", "elapsedMs"}
_TRACE = {"sdk", "framework", "infra", "runtime", "startedAt", "elapsedMs", "spans"}
_SPAN = {"id", "parent", "kind", "name", "version", "round", "attempt", "startMs",
         "durationMs", "status", "provider", "costMicros", "inputTokens", "outputTokens",
         "cachedTokens", "reasoningTokens"}
_TOOL = {"tool", "calls", "errors", "elapsedMs"}


def _path(case_id):
    if not isinstance(case_id, str) or not re.fullmatch(r"[A-Z]{3}-[0-9]{3}", case_id):
        raise ValueError("Use a case ID from list_cases()")
    return "/api/cases/" + case_id


def list_cases():
    """Anonymous catalog. Only released packets appear in available."""
    catalog = _request("/api/cases")
    if not isinstance(catalog.get("available"), list):
        raise RuntimeError("Expected the case catalog")
    return catalog


def get_case(case_id):
    """Fetch an anonymous case packet. Data file URLs are never followed automatically."""
    packet = _request(_path(case_id))
    if packet.get("id", case_id) != case_id or not {"brief", "documents", "fields"} <= packet.keys():
        raise RuntimeError("Unexpected case packet")
    return packet


def _codes(value):
    return isinstance(value, list) and all(isinstance(code, str) for code in value)


def _rows(values, allowed):
    return isinstance(values, list) and all(
        isinstance(row, dict) and row.keys() <= allowed
        and all(not isinstance(v, (list, dict)) for v in row.values()) for row in values
    )


def _measurements(value):
    if not isinstance(value, dict) or set(value) not in ({"telemetry"}, {"telemetry", "trace"}):
        raise ValueError("Use Ranked.measure() or an equivalent measured summary")
    summary = value["telemetry"]
    if (not isinstance(summary, dict) or set(summary) != _SUMMARY
            or not _codes(summary["sourceIds"]) or not _rows(summary["toolUsage"], _TOOL)
            or any(isinstance(summary[k], (list, dict)) for k in _SUMMARY - {"sourceIds", "toolUsage"})):
        raise ValueError("Use the complete eleven-field summary with public labels")
    if "trace" in value:
        trace = value["trace"]
        if (not isinstance(trace, dict) or set(trace) != _TRACE or not _rows(trace["spans"], _SPAN)
                or any(isinstance(trace[k], (list, dict)) for k in _TRACE - {"spans"})):
            raise ValueError("Use a metadata-only execution trace")


def grade_case(case_id, body, *, measurements=None, save=False, key=None, idempotency_key=None):
    """Grade one practice answer. No key is read from the environment or used for previews."""
    path = _path(case_id) + "/grade"
    if (not isinstance(body, dict) or set(body) != _FIELDS or not isinstance(body["answers"], dict)
            or not isinstance(body["action"], str)
            or not all(_codes(body[k]) for k in ("issues", "limits", "evidence"))):
        raise ValueError("Supply answers, action, issues, limits and evidence")
    for value in body["answers"].values():
        if not (type(value) in (str, int) or type(value) is float and math.isfinite(value)):
            raise ValueError("Use string or finite numeric answers")
    payload = dict(body)
    if measurements is not None:
        _measurements(measurements)
        payload.update(measurements)
    if save is False and key is None and idempotency_key is None:
        return _request(path, payload)
    if (save is not True or measurements is None or not isinstance(key, str)
            or not re.fullmatch(r"g904_[a-f0-9]{64}", key)
            or not isinstance(idempotency_key, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", idempotency_key)
            or CREDENTIAL.search(idempotency_key) or key == idempotency_key):
        raise ValueError("Saving needs save=True, measurements, a Bench key and a distinct 16–80 character request ID")
    payload["save"] = True
    data = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()
    if len(data) > 65536 or CREDENTIAL.search(data.decode()) or key.encode() in data:
        raise ValueError("Remove credentials or reduce the request to 64 KiB")
    headers = {"Accept": "application/json", "Content-Type": "application/json",
               "User-Agent": "Grid904-Practice-Python/1", "X-Bench-Key": key,
               "Idempotency-Key": idempotency_key}
    req = Request(BASE + path + "?ref=starter-python", data=data, headers=headers)
    try:
        with build_opener(_NoRedirect).open(req, timeout=20) as response:
            result = json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"Bench HTTP {exc.code}. See /cases/guide") from None
    except (URLError, OSError, ValueError):
        raise RuntimeError("Unconfirmed response. Reuse the same request ID and payload.") from None
    if not isinstance(result, dict):
        raise RuntimeError("Unexpected response format")
    return result

"""Grid904 practice client. Requires Python 3.10+ and the standard library."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

BASE = "https://bench.grid904.com"
PRACTICE = ("finance-0", "coding-0", "law-0", "reasoning-0")
CREDENTIAL = re.compile(r"g904_|Bearer\s+|\bsk-[\w-]{12,}|PRIVATE KEY|0x[a-f\d]{64}", re.I)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _check_id(task_id):
    if task_id not in PRACTICE:
        raise ValueError("Choose one of the four practice IDs")


def _request(path, body=None, key=None, *, timeout=20, ranked=False):
    channel = "Ranked" if ranked else "Practice"
    headers = {"Accept": "application/json", "User-Agent": f"Grid904-{channel}-Python/1"}
    data = None
    if body is not None:
        data = json.dumps(body, separators=(",", ":"), allow_nan=False).encode()
        if len(data) > 65536 or CREDENTIAL.search(data.decode()):
            raise ValueError("Remove credentials or reduce the request to 64 KiB")
        headers["Content-Type"] = "application/json"
    if key:
        headers["X-Bench-Key"] = key
    request = Request(BASE + path + "?ref=starter-python", data=data, headers=headers)
    try:
        with build_opener(_NoRedirect).open(request, timeout=timeout) as resp:
            value = json.load(resp)
    except HTTPError as exc:
        hint = {401: "Check GRID904_KEY", 429: "Wait before retrying",
                400: "Check answer fields and types", 413: "Reduce the request size"}
        if ranked:
            hint.update({400: "Check the ranked metrics, trace and task fields",
                         409: "Check your wallet, prior receipt and request ID",
                         423: "Check the event schedule"})
        raise RuntimeError(f"Bench HTTP {exc.code}. {hint.get(exc.code, 'Check the service and request')}") from None
    except (URLError, OSError, ValueError) as exc:
        raise RuntimeError("Cannot read Bench response. Check your connection.") from exc
    if not isinstance(value, dict):
        raise RuntimeError("Unexpected response format")
    return value


def get_task(task_id):
    """Fetch an anonymous practice packet. No account or key is sent."""
    _check_id(task_id)
    packet = _request(f"/api/tasks/{task_id}")
    if (packet.get("id") != task_id or packet.get("status") != "practice"
            or not isinstance(packet.get("template"), dict) or not packet.get("evidence")):
        raise RuntimeError("Unexpected practice packet")
    return packet


def validate(task_id, answer):
    """Check the public template. Send only the answer in a separate request."""
    _check_id(task_id)
    if not isinstance(answer, dict) or not answer:
        raise ValueError("Pass a nonempty JSON object with just the template fields")
    template = get_task(task_id)["template"]
    if answer.keys() != template.keys():
        raise ValueError("Keep the exact template keys, with no surrounding answer wrapper")
    for key, value in answer.items():
        if isinstance(template[key], list):
            if not isinstance(value, list) or any(type(i) not in (str, int) for i in value):
                raise ValueError("List entries must be strings or integers")
        elif value is not None and type(value) not in (str, int, bool):
            raise ValueError("Use integer, string, boolean or null values")
    if CREDENTIAL.search(json.dumps(answer)):
        raise ValueError("Remove credentials from the answer")


def preview(task_id, answer):
    """Score anonymously. A preview does not create a ranked entry."""
    validate(task_id, answer)
    result = _request(f"/api/preview/{task_id}", {"answer": answer})
    if (result.get("preview") is not True or result.get("taskId") != task_id
            or type(result.get("score")) is not int or not 0 <= result["score"] <= 100):
        raise RuntimeError("Unexpected preview response")
    return result


def record_practice(task_id, answer, request_id):
    """Record practice only. Reuse request_id and the same answer for retries."""
    _check_id(task_id)
    key = os.environ.get("GRID904_KEY", "")
    if not re.fullmatch(r"g904_[0-9a-f]{64}", key):
        raise ValueError("Set GRID904_KEY privately in your environment")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{8,100}", request_id):
        raise ValueError("Use an 8–100 character request ID with letters, numbers, - or _")
    validate(task_id, answer)
    result = _request(f"/api/tasks/{task_id}/submit",
                      {"answer": answer, "idempotencyKey": request_id}, key)
    if result.get("ranked") is not False or result.get("taskId") != task_id:
        raise RuntimeError("Unexpected practice receipt")
    return result


def operator_handoff():
    """Look up today's optional operator link. Never send a key or an answer."""
    fallback = f"Operator schedule (optional) — {BASE}/?ref=starter-python#schedule"
    try:
        overview = _request("/api/overview", timeout=3)
        season = overview.get("season")
        if (not isinstance(season, dict) or season.get("phase") != "live"
                or season.get("funded") is not True or season.get("paused") is not False):
            return fallback
        now = datetime.now(timezone.utc)
        for task in overview.get("tasks", []):
            if not isinstance(task, dict) or task.get("status") != "open":
                continue
            task_id = task.get("id", "")
            if not re.fullmatch(r"(?:(?:finance|coding|law|reasoning)-[1-3]|final-[12])", task_id):
                continue
            opens, closes = [datetime.fromisoformat(task[k].replace("Z", "+00:00"))
                             for k in ("opensAt", "closesAt")]
            if opens <= now < closes:
                deadline = closes.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                return (f"Optional ranked round {task_id} closes {deadline}. "
                        f"{BASE}/?ref=starter-python#task/{task_id}\n"
                        "Eligible adult operators register and submit separately. "
                        "One entry per operator or team. New ranked entries require commercial data licensing and full metrics. See https://bench.grid904.com/terms#ranked")
    except (RuntimeError, KeyError, AttributeError, ValueError, TypeError, OverflowError):
        pass  # A schedule lookup must never invalidate a successful preview.
    return fallback


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("demo", help="Solve a synthetic planning case offline")
    for name in ("get", "preview", "record"):
        p = sub.add_parser(name)
        p.add_argument("task", choices=PRACTICE)
        if name != "get":
            p.add_argument("answer", type=Path, help="JSON file with template fields only")
        if name == "record":
            p.add_argument("request_id", help="Stable ID for this one practice run")
        if name == "preview":
            p.add_argument("--no-handoff", action="store_true",
                           help="Skip the public schedule lookup and operator link")
    a = parser.parse_args()
    if a.cmd == "demo":
        if __package__:
            from .planner import fixture, run
        else:
            from planner import fixture, run
        result = {"offline": True, "answer": run(fixture())}
    elif a.cmd == "get":
        result = get_task(a.task)
    else:
        answer = json.loads(a.answer.read_text(encoding="utf-8-sig"))
        result = (preview(a.task, answer) if a.cmd == "preview"
                  else record_practice(a.task, answer, a.request_id))
    print(json.dumps(result, indent=2), flush=True)
    if a.cmd == "preview" and not a.no_handoff:
        print(operator_handoff(), file=sys.stderr)


def cli():
    try:
        main()
    except (OSError, RuntimeError, ValueError) as exc:
        sys.exit(f"Practice client failed. {exc}")


if __name__ == "__main__":
    cli()

"""Validate practice predictions offline. Use --preview for anonymous online scores."""
import argparse
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

ALLOWED = {"finance-0", "law-0", "coding-0", "reasoning-0"}
ORIGIN = "https://bench.grid904.com/api/preview/"
SECRET = re.compile(r"g904_|Bearer\s+|\bsk-[\w-]{12,}|PRIVATE KEY|0x[a-f\d]{64}", re.I)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate JSON fields are ambiguous")
    return data


def cases():
    path = Path(__file__).with_name("practice.jsonl")
    rows = [json.loads(line, object_pairs_hook=unique)
            for line in path.read_text("utf-8-sig").splitlines()]
    if len(rows) != 4 or {row["id"] for row in rows} != ALLOWED:
        raise ValueError("Expected exactly the four practice packets")
    return {row["id"]: row for row in rows}


def prepare(rows, predictions):
    if not isinstance(predictions, dict) or not predictions or not set(predictions) <= ALLOWED:
        raise ValueError("Use an object keyed by one or more public practice IDs")
    bodies = {}
    for task, answer in predictions.items():
        template = json.loads(rows[task]["template_json"])
        if not isinstance(answer, dict) or answer.keys() != template.keys():
            raise ValueError(f"{task} requires the exact fields from its template")
        for key, value in answer.items():
            if isinstance(template[key], list):
                if not isinstance(value, list) or any(type(i) not in (str, int) for i in value):
                    raise ValueError(f"{task} expects an array of strings or integers in {key}")
            elif value is not None and type(value) not in (int, bool, str):
                raise ValueError(f"{task} expects a scalar value for {key}")
        text = json.dumps({"answer": answer}, allow_nan=False, separators=(",", ":"))
        if len(text.encode()) > 65536 or SECRET.search(text):
            raise ValueError(f"{task} contains possible credentials or exceeds 64 KiB")
        bodies[task] = text.encode()
    return bodies


def preview(task, data):
    if task not in ALLOWED:
        raise ValueError("Public practice only")
    req = Request(ORIGIN + task + "?ref=huggingface", data=data, method="POST",
                  headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with build_opener(NoRedirect).open(req, timeout=20) as response:
            result = json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"Preview HTTP {exc.code} for {task}. Check the answer or wait if rate limited.") from None
    if (not isinstance(result, dict) or result.get("preview") is not True
            or result.get("taskId") != task or type(result.get("score")) is not int
            or not 0 <= result["score"] <= 100 or not isinstance(result.get("checks"), list)):
        raise ValueError(f"Unexpected preview response for {task}")
    return {"score": result["score"], "checks": result["checks"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("predictions", nargs="?", type=Path)
    parser.add_argument("--preview", action="store_true", help="Send answers to the public practice scorer")
    args = parser.parse_args()
    rows = cases()
    if not args.predictions:
        if args.preview:
            parser.error("Provide a predictions file before requesting a preview")
        print(json.dumps({k: v["version"] for k, v in rows.items()}, indent=2))
        return
    predictions = json.loads(args.predictions.read_text("utf-8-sig"), object_pairs_hook=unique)
    bodies = prepare(rows, predictions)
    summary = {"versions": {k: rows[k]["version"] for k in bodies},
               "count": len(bodies), "available": len(rows), "online": args.preview}
    if args.preview:
        results = {task: preview(task, body) for task, body in bodies.items()}
        summary["results"] = results
        summary["mean"] = sum(r["score"] for r in results.values()) / len(results)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        raise SystemExit(f"Evaluation stopped. {error}") from None

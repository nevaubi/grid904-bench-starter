"""Compare overlapping-site and unique-coverage strategies on a synthetic or public case."""
import argparse
from contextlib import redirect_stdout
import importlib
import json
import os
import sys

from bench import get_task, preview, operator_handoff
from planner import fixture, read, plan, verify

ENGINES = {"python": "planner", "crewai": "examples.flow",
           "langgraph": "examples.graph", "autogen": "examples.chat"}


def compare(engine, packet):
    data = read(packet)
    baseline = plan(data, greedy=True)
    with redirect_stdout(sys.stderr):
        result = importlib.import_module(ENGINES[engine]).run(packet)
    verified = verify(data, result)
    return {"engine": engine, "case": packet["version"],
            "overlap_blind_value": baseline["value"], "verified_value": verified["value"],
            "improvement": verified["value"] - baseline["value"], "answer": verified}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("engine", choices=ENGINES, default="python", nargs="?")
    p.add_argument("--live", action="store_true", help="Fetch the current public practice case")
    p.add_argument("--preview", action="store_true", help="Send only the answer for an anonymous score")
    p.add_argument("--no-handoff", action="store_true", help="Skip the optional schedule lookup")
    args = p.parse_args()
    if args.preview and not args.live:
        p.error("Preview requires --live. Synthetic answers stay local.")
    os.environ.update(CREWAI_DISABLE_TELEMETRY="true", OTEL_SDK_DISABLED="true",
                      CREWAI_TRACING_ENABLED="false", LANGSMITH_TRACING="false",
                      LANGCHAIN_TRACING_V2="false", DO_NOT_TRACK="1")
    packet = get_task("reasoning-0") if args.live else fixture()
    result = compare(args.engine, packet)
    if args.preview:
        result["preview"] = preview("reasoning-0", result["answer"])
    print(json.dumps(result, indent=2), flush=True)
    if args.preview and not args.no_handoff:
        print(operator_handoff(), file=sys.stderr)


if __name__ == "__main__":
    main()

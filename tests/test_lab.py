import json
from types import SimpleNamespace
from unittest import TestCase

from lab import Lab


class Telemetry(TestCase):
    def test_nested_retries_and_privacy(self):
        run = Lab("custom 3.1", "cpu pool")
        provider_response = SimpleNamespace(
            model="demo-v2", output_text="omit this text", headers={"request": "omit this id"},
            usage=SimpleNamespace(
                input_tokens=245, output_tokens=71,
                input_tokens_details=SimpleNamespace(cached_tokens=120),
                output_tokens_details=SimpleNamespace(reasoning_tokens=32),
            ),
        )
        failure = ValueError("omit this exception")

        def fail():
            raise failure

        def work():
            with self.assertRaises(RuntimeError):
                run.report()
            self.assertEqual(run.tool("join", lambda: "omit this result", cost_micros=0), "omit this result")
            with self.assertRaises(ValueError) as caught:
                run.model("openai", "demo", fail)
            self.assertIs(caught.exception, failure)
            return run.model("openai", "demo", lambda: provider_response, version="sdk 2",
                             attempt=2, cost_micros=123)

        result = run.agent("worker", lambda: run.skill("audit", work, round=2))
        self.assertIs(result, provider_response)
        report = run.report()
        self.assertNotIn("omit", json.dumps(report))
        self.assertEqual(set(report), {"sdk", "framework", "infra", "runtime", "startedAt", "elapsedMs", "spans"})
        self.assertEqual(report["sdk"], "python-lab-1")
        self.assertRegex(report["startedAt"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
        self.assertGreaterEqual(report["elapsedMs"], 1)
        spans = report["spans"]
        self.assertEqual([s["id"] for s in spans], [1, 2, 3, 4, 5])
        self.assertEqual([s["parent"] for s in spans], [None, 1, 2, 2, 2])
        self.assertEqual([s["kind"] for s in spans], ["agent", "skill", "tool", "model", "model"])
        self.assertEqual([s["status"] for s in spans], ["ok", "ok", "ok", "error", "ok"])
        self.assertIsNone(spans[2]["provider"])
        self.assertEqual(spans[2]["costMicros"], 0)
        self.assertIsNone(spans[3]["outputTokens"])
        for s in spans:
            self.assertEqual(s.keys(), spans[-1].keys())
            parent = spans[s["parent"] - 1] if s["parent"] else {"startMs": 0, "durationMs": report["elapsedMs"]}
            self.assertGreaterEqual(s["startMs"], parent["startMs"])
            self.assertLessEqual(s["startMs"] + s["durationMs"], parent["startMs"] + parent["durationMs"])
        self.assertEqual(spans[-1], {
            "id": 5, "parent": 2, "kind": "model", "name": "demo-v2", "provider": "openai",
            "version": "sdk 2", "round": 2, "attempt": 2, "startMs": spans[-1]["startMs"],
            "durationMs": spans[-1]["durationMs"], "status": "ok",
            "inputTokens": 245, "outputTokens": 71, "cachedTokens": 120, "reasoningTokens": 32,
            "costMicros": 123,
        })
        spans[-1]["name"] = "tampered"
        self.assertEqual(run.report()["spans"][-1]["name"], "demo-v2")

    def test_cache_semantics_unknown_usage_and_unsafe_model(self):
        run = Lab("runner")
        run.model("anthropic", "demo", lambda: {"usage": {
            "input_tokens": 12, "cache_read_input_tokens": 375,
            "cache_creation_input_tokens": 20, "output_tokens": 44,
        }})
        run.model("openai", "demo", lambda: {"usage": {
            "prompt_tokens": 30, "completion_tokens": 9, "prompt_tokens_details": {"cached_tokens": 0},
            "completion_tokens_details": {"reasoning_tokens": 5},
        }})
        run.model("local", "alias", lambda: {"model": "omit@invalid.example"})
        run.model("local", "alias", lambda: {"usage": {"input_tokens": True, "output_tokens": -2}})
        report = run.report()
        counts = [[s[k] for k in ("inputTokens", "outputTokens", "cachedTokens", "reasoningTokens")]
                  for s in report["spans"]]
        self.assertEqual(counts, [[407, 44, 375, None], [30, 9, 0, 5], [None] * 4, [None] * 4])
        self.assertEqual(report["spans"][2]["name"], "alias")
        self.assertNotIn("omit", json.dumps(report))

    def test_reject_invalid_spans_before_calls(self):
        run = Lab("runner")
        invoked = []

        def callback():
            invoked.append(1)

        for name in ("", "  ", "name@invalid.example", "x" * 81, "https://invalid.example", "x\n"):
            with self.assertRaises(ValueError):
                run.model("local", name, callback)
        for options in ({"attempt": 0}, {"round": True}, {"cost_micros": "9"}, {"version": "x\ty"}):
            with self.assertRaises(ValueError):
                run.model("local", "alias", callback, **options)

        async def coroutine():
            callback()

        with self.assertRaises(TypeError):
            run.model("local", "alias", coroutine)
        for _ in range(64):
            run.tool("scan", callback)
        with self.assertRaises(ValueError):
            run.tool("scan", callback)
        self.assertEqual(len(run.report()["spans"]), 64)
        self.assertEqual(len(invoked), 64)

class CounterSemantics(TestCase):
    def test_partial_cache_never_silently_zero(self):
        run = Lab("test")
        for metrics in [{}, {"cache_read_input_tokens": 12}, {"cache_read_input_tokens": 12, "cache_creation_input_tokens": 0}]:
            run.model("anthropic", "example", lambda: {"usage": {"input_tokens": 60, "output_tokens": 20, **metrics}})
        self.assertEqual([(s["inputTokens"], s["cachedTokens"]) for s in run.report()["spans"]],
                         [(None, None), (None, 12), (72, 12)])

"""Local automatic capture tests. All solver and provider callbacks are fixtures."""
import asyncio
import json
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from ranked import AsyncRanked, Ranked


OPTIONS = dict(request_id="capture-123", source_ids=["ops"], cost_basis="included",
               ranked_license="ranked-data-v1")


class Capture(TestCase):
    def test_incomplete_options_do_not_start_solver(self):
        with self.assertRaisesRegex(ValueError, "license"):
            Ranked("Pipeline").capture(self.fail)
        with self.assertRaisesRegex(ValueError, "request ID"):
            Ranked("Pipeline").capture(self.fail, **{**OPTIONS, "request_id": ""})

    @patch("ranked._request", side_effect=AssertionError("unexpected upload"))
    def test_only_called_dependencies_are_traced_and_payload_is_local(self, request):
        run = Ranked("Pipeline")
        seen = []

        def chat(text, *, limit):
            seen.append((text, limit))
            return {"model": "public-v2", "usage": {"input_tokens": 8, "output_tokens": 3},
                    "content": "private completion"}

        def solve(models, tools):
            response = models["private alias"](tools["lookup"]("private argument"), limit=4)
            self.assertEqual(response["content"], "private completion")
            return {"count": len(seen)}

        entry = run.capture(solve, models={"private alias": ("vendor", "public-v1", chat)},
                            tools={"lookup": ("index", str.upper, True), "unused": ("archive", self.fail)},
                            **OPTIONS)
        request.assert_not_called()
        self.assertEqual(seen, [("PRIVATE ARGUMENT", 4)])
        self.assertNotIn("private", json.dumps(entry).lower())
        self.assertEqual(entry, run.payload({"count": 1}, **OPTIONS))
        spans = entry["trace"]["spans"]
        self.assertEqual([(s["kind"], s["name"], s["parent"]) for s in spans],
                         [("agent", "solve", None), ("tool", "index", 1), ("model", "public-v2", 1)])
        self.assertEqual(spans[1]["costMicros"], 0)
        self.assertEqual(spans[2]["provider"], "vendor")
        self.assertEqual(entry["telemetry"]["inputTokens"], 8)
        self.assertEqual(entry["telemetry"]["outputTokens"], 3)
        self.assertEqual(entry["telemetry"]["toolCount"], 1)
        with self.assertRaisesRegex(ValueError, "fresh recorder"):
            run.capture(self.fail, **OPTIONS)

    def test_nested_failures_propagate_without_recording_exception_text(self):
        run = Ranked("Pipeline")
        failure = RuntimeError("private error detail")

        def fail():
            raise failure

        def solve(models, tools):
            return tools["outer"](tools["inner"])

        with self.assertRaises(RuntimeError) as caught:
            run.capture(solve, tools={"outer": ("batch", lambda fn: fn()), "inner": ("index", fail)}, **OPTIONS)
        self.assertIs(caught.exception, failure)
        trace = run.report()
        self.assertNotIn("private", json.dumps(trace))
        self.assertEqual([(s["parent"], s["status"]) for s in trace["spans"]],
                         [(None, "error"), (1, "error"), (2, "error")])

    def test_capture_preserves_measurement_and_registration_guards(self):
        with self.assertRaisesRegex(ValueError, "successful"):
            Ranked("Pipeline").capture(lambda m, t: {"count": 1}, **OPTIONS)
        with self.assertRaisesRegex(ValueError, "inputTokens"):
            Ranked("Pipeline").capture(lambda m, t: m["chat"](), models={"chat": ("vendor", "chat-v1", dict)},
                                       **OPTIONS)
        with self.assertRaisesRegex(ValueError, "cost_micros"):
            Ranked("Pipeline").capture(lambda m, t: {"count": t["count"]("abc")},
                                       tools={"count": ("counter", len)}, model="Parser",
                                       **{**OPTIONS, "cost_basis": "metered"})
        for bad in ({"tools": {"a": ("index", len, 1)}}, {"models": {"a": ("vendor", "chat-v1", None)}},
                    {"tools": []}):
            with self.assertRaises(TypeError):
                Ranked("Pipeline").capture(self.fail, **bad, **OPTIONS)

        async def coroutine():
            return {}

        with self.assertRaisesRegex(TypeError, "synchronous"):
            Ranked("Pipeline").capture(lambda m, t: t["async"](), tools={"async": ("index", coroutine)}, **OPTIONS)


class AsyncCapture(IsolatedAsyncioTestCase):
    async def test_parallel_children_and_caught_errors_stay_under_their_parent(self):
        run = AsyncRanked("Pipeline")

        async def chat(value):
            await asyncio.sleep(0)
            return {"usage": {"inputTokens": value, "outputTokens": 1}, "content": value}

        async def solve(models, tools):
            async def branch(value):
                await asyncio.sleep(0)
                response = await models["chat"](value)
                return response["content"]

            with self.assertRaises(ZeroDivisionError):
                await tools["divide"](1, 0)
            parts = await asyncio.gather(tools["map"](branch, 2), tools["map"](branch, 3))
            return {"count": sum(parts)}

        entry = await run.capture(solve, models={"chat": ("vendor", "chat-v1", chat)},
                                  tools={"map": ("mapper", lambda fn, n: fn(n), True),
                                         "divide": ("divide", lambda a, b: a // b, True)}, **OPTIONS)
        self.assertEqual(entry["answer"]["count"], 5)
        self.assertEqual(entry["telemetry"]["inputTokens"], 5)
        self.assertEqual(entry["telemetry"]["toolUsage"][0]["errors"], 1)
        spans = entry["trace"]["spans"]
        self.assertEqual([s["parent"] for s in spans], [None, 1, 1, 1, 3, 4])
        self.assertEqual([s["status"] for s in spans], ["ok", "error", "ok", "ok", "ok", "ok"])

    async def test_local_only_solve_awaits_synchronous_tool(self):
        async def solve(models, tools):
            self.assertEqual(models, {})
            return {"count": await tools["count"]("abc")}

        entry = await AsyncRanked("Pipeline").capture(
            solve, tools={"count": ("counter", len, True)}, model="Parser", **OPTIONS)
        self.assertEqual(entry["telemetry"]["runtime"], "deterministic")
        self.assertEqual(entry["answer"]["count"], 3)

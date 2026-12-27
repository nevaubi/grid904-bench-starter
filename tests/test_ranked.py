"""Offline ranked SDK tests. No provider calls, wallet actions or live submissions."""
import asyncio
from io import BytesIO
import json
import os
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch
from urllib.error import HTTPError

from ranked import AsyncRanked, Ranked, preflight_ranked, submit_ranked

OPTIONS = dict(request_id="review-123", source_ids=["ops"], cost_basis="included",
               ranked_license="ranked-data-v1")
ANSWER = {"program": ["out = mov 0"]}
TASK = "coding-1"
KEY = "g904_" + "a" * 64
RECEIPT = dict(ranked=True, taskId=TASK, id="receipt", digest="digest", blind=True, score=None)
CHECK = dict(valid=True, trace=True, provenance="client-instrumented", warnings=["fast_run"])


def model():
    return dict(model="alpha-2", usage=dict(input_tokens=9, output_tokens=4,
                output_tokens_details={"reasoning_tokens": 2}), text="omit response")


def fail():
    raise ValueError("omit exception")


def payload(run, **options):
    return run.payload(ANSWER, **{**OPTIONS, **options})


class RankedSDK(TestCase):
    def setUp(self):
        self.run = Ranked("runner 2", "worker pool")

    def test_nested_retries_and_private_results(self):
        run = self.run

        def work():
            with self.assertRaises(ValueError):
                run.tool("Lookup", fail, cost_micros=0)
            run.tool("lookup", lambda: "omit private result", attempt=2, cost_micros=2)
            run.model("first", "alpha", model, cost_micros=8)
            run.model("second", "beta", lambda: {"usage": dict(prompt_tokens=7, completion_tokens=3)},
                      cost_micros=5)

        run.agent("lead", lambda: run.skill("solve", work), round=3)
        entry = payload(run, cost_basis="metered")
        self.assertEqual(set(entry), {"answer", "rankedLicense", "idempotencyKey", "telemetry", "trace"})
        self.assertNotIn("omit", json.dumps(entry))
        trace = entry["trace"]
        self.assertEqual(trace["sdk"], "python-ranked-1")
        self.assertEqual(set(trace), {"sdk", "framework", "infra", "runtime", "startedAt", "elapsedMs", "spans"})
        spans = trace["spans"]
        self.assertEqual([s["parent"] for s in spans], [None, 1, 2, 2, 2, 2])
        self.assertEqual((spans[3]["attempt"], spans[3]["round"], spans[4]["reasoningTokens"]), (2, 3, 2))
        self.assertEqual(entry["telemetry"], dict(framework="runner 2", runtime="llm", model="alpha-2",
            elapsedMs=trace["elapsedMs"], inputTokens=16, outputTokens=7, costBasis="metered", costMicros=15,
            sourceIds=["ops"], toolCount=2, toolUsage=[dict(tool="Lookup", calls=2, errors=1,
                elapsedMs=spans[2]["durationMs"] + spans[3]["durationMs"])]))
        self.assertEqual(payload(run, model="beta", cost_basis="metered")["telemetry"]["model"], "beta")
        with self.assertRaises(ValueError):
            payload(run, model="other", cost_basis="metered")
        run.model("second", "beta", lambda: {"usage": dict(input_tokens=1, output_tokens=2)}, cost_micros=1)
        self.assertEqual(payload(run, cost_basis="metered")["telemetry"]["model"], "beta")
        self.assertEqual(len(entry["trace"]["spans"]), 6)

    def test_partial_failures_never_turn_into_zero(self):
        run = self.run
        with self.assertRaises(ValueError):
            run.model("first", "alpha", fail)
        run.model("first", "alpha", model, attempt=2, cost_micros=7)
        for options in ({}, {"input_tokens": 9}, {"output_tokens": 4}, {"input_tokens": 8, "output_tokens": 4},
                        {"input_tokens": 9, "output_tokens": 4, "cost_micros": 6},
                        {"input_tokens": 9, "output_tokens": 4, "cost_micros": True}):
            with self.assertRaises(ValueError):
                payload(run, cost_basis="metered", **options)
        entry = payload(run, cost_basis="metered", input_tokens=11, output_tokens=4, cost_micros=7)
        self.assertEqual(entry["telemetry"]["inputTokens"], 11)
        self.assertIsNone(entry["trace"]["spans"][0]["inputTokens"])
        self.assertIsNone(entry["trace"]["spans"][0]["costMicros"])
        self.assertIsNone(entry["trace"]["spans"][1]["cachedTokens"])

    @patch("bench.build_opener")
    def test_long_run_and_overflow_never_kill_callbacks_or_export_partial_work(self, opener):
        for i in range(128):
            self.run.tool("lookup", lambda: i, local=True)
        entry = payload(self.run, model="enumerator 1")
        self.assertEqual(entry["telemetry"]["toolCount"], 128)
        self.assertEqual(entry["trace"]["spans"][-1]["id"], 128)
        self.assertEqual(self.run.model("first", "alpha", model), model())
        with self.assertRaisesRegex(ValueError, "omit exception"):
            self.run.tool("lookup", fail)
        self.assertEqual(self.run.warnings, ["span_limit_exceeded"])
        for action in (self.run.report, lambda: payload(self.run, model="enumerator 1"),
                       lambda: preflight_ranked(TASK, entry),
                       lambda: submit_ranked(TASK, entry, authorized=True)):
            with self.assertRaisesRegex(ValueError, "128 spans.*aggregate"):
                action()
        self.assertFalse(opener.called)

    def test_large_request_and_too_many_distinct_tools(self):
        for _ in range(128):
            self.run.model("p" * 80, "m" * 80, lambda: dict(usage=dict(input_tokens=1, output_tokens=1)),
                           version="v" * 80)
        with self.assertRaisesRegex(ValueError, "64 KiB"):
            payload(self.run, source_ids=["source" + str(i) + "s" * 70 for i in range(64)])
        other = Ranked("runner 2")
        for i in range(65):
            other.tool("lookup-" + str(i), lambda: 1)
        with self.assertRaisesRegex(ValueError, "64 distinct"):
            payload(other, model="enumerator 1")

    @patch("bench.build_opener")
    def test_elapsed_time_stays_fixed_until_more_work(self, opener):
        with patch.object(self.run, "_ms", return_value=17):
            self.run.model("first", "alpha", model)
            brief = self.run.measure(source_ids=["ops"], cost_basis="included")
        with patch.object(self.run, "_ms", return_value=900):
            entry = payload(self.run)
            self.assertEqual(entry["trace"], brief["trace"])
            self.assertEqual(entry["telemetry"], brief["telemetry"])
            self.run.tool("lookup", lambda: 42)
            self.assertEqual(payload(self.run)["telemetry"]["elapsedMs"], 900)
        with self.assertRaisesRegex(ValueError, "More work"):
            preflight_ranked(TASK, entry)
        self.assertFalse(opener.called)

    def test_partial_anthropic_cache_requires_credible_total(self):
        for raw in ({}, dict(cache_read_input_tokens=3), dict(cache_creation_input_tokens=4)):
            with self.subTest(raw=raw):
                run = Ranked("runner 2")
                run.model("anthropic", "alpha", lambda: dict(usage=dict(input_tokens=9, output_tokens=4, **raw)))
                run.model("first", "alpha", model)
                self.assertIn("anthropic_input_incomplete", run.warnings)
                with self.assertRaisesRegex(ValueError, "inputTokens"):
                    payload(run)
                with self.assertRaisesRegex(ValueError, "inputTokens"):
                    payload(run, input_tokens=17 + sum(raw.values()))
                entry = payload(run, input_tokens=35)
                self.assertIsNone(entry["trace"]["spans"][0]["inputTokens"])
                self.assertEqual(entry["telemetry"]["inputTokens"], 35)
                self.assertNotIn("warnings", entry["trace"])

    def test_normalized_usage_and_mixed_cost(self):
        self.run.model("anthropic", "alpha", lambda: dict(usage=dict(inputTokens=12, outputTokens=5,
                       inputTokenDetails=dict(cacheReadTokens=7), outputTokenDetails=dict(reasoningTokens=3))),
                       cost_micros=30)
        self.run.model("anthropic", "alpha", lambda: dict(usage_metadata=dict(input_tokens=16, output_tokens=8,
                       input_token_details=dict(cache_read=2), output_token_details=dict(reasoning=4))), cost_micros=4)
        self.run.tool("normalize", lambda: 2, local=True)
        entry = payload(self.run, cost_basis="metered")
        self.assertEqual([entry["telemetry"][k] for k in ("inputTokens", "outputTokens", "costMicros")],
                         [28, 13, 34])
        self.assertEqual([(s["cachedTokens"], s["reasoningTokens"]) for s in entry["trace"]["spans"][:2]],
                         [(7, 3), (2, 4)])
        with self.assertRaises(ValueError):
            self.run.tool("bad", lambda: 1, local=True, cost_micros=1)
        self.run.tool("remote", lambda: 9)
        with self.assertRaisesRegex(ValueError, "local=True"):
            payload(self.run, cost_basis="metered")
        entry = payload(self.run, cost_basis="metered", cost_micros=42)
        self.assertIsNone(entry["trace"]["spans"][-1]["costMicros"])
        self.assertEqual(entry["telemetry"]["costMicros"], 42)

    def test_response_labels_retain_alias_and_input_labels_reject_unsafe_values(self):
        for unsafe in ("my-model", "unknown", "prompt: omitted", "/home/operator", "hf_" + "z"*20,
                       "xai-" + "a"*20, "private account details", "sk-abc"):
            self.run.model("first", "alpha", lambda: {**model(), "model": unsafe})
        self.assertEqual([s["name"] for s in self.run.report()["spans"]], ["alpha"] * 8)
        self.assertIn("model_alias_retained", self.run.warnings)
        for framework in ("your framework", "unknown", "hf_" + "z"*20):
            with self.assertRaises(ValueError):
                Ranked(framework).report()
        with self.assertRaises(ValueError):
            payload(self.run, request_id="ghp_" + "b"*20)

    def test_deterministic_solver_named_and_measured(self):
        with self.assertRaises(ValueError):
            payload(self.run, model="solver 1")
        self.run.tool("enumerate", lambda: 42)
        with self.assertRaises(ValueError):
            payload(self.run)
        data = payload(self.run, model="solver 1", cost_basis="local")["telemetry"]
        self.assertEqual((data["runtime"], data["inputTokens"], data["outputTokens"], data["costMicros"]),
                         ("deterministic", 0, 0, 0))
        with self.assertRaises(ValueError):
            payload(self.run, model="solver 1", input_tokens=1)

    def test_invalid_payloads_and_disclosure_guards(self):
        for private in ("/home/operator", "prompt: omitted", "192.168.0.1", "c:/Users/demo"):
            unsafe = Ranked("runner 2", private)
            unsafe.model("first", "alpha", model)
            with self.assertRaises(ValueError):
                unsafe.report()
        self.run.model("first", "alpha", model, cost_micros=0)
        for options in (dict(ranked_license=True), dict(input_tokens=10), dict(output_tokens=5),
                        dict(cost_micros=1), dict(source_ids=["ops", "ops"]), dict(request_id="bad"),
                        dict(source_ids=[KEY]), dict(cost_basis="unknown"), dict(source_ids=["private@example.org"])):
            with self.assertRaises(ValueError):
                payload(self.run, **options)
        for answer in ({"rule": "R1"}, {"prompt": 1}, {"program": [KEY]}, {"output": "omit text"},
                       {"result": {"nested": 0}}, {"result": None}, {}):
            with self.assertRaises(ValueError):
                self.run.payload(answer, **OPTIONS)

    @patch("bench.build_opener")
    @patch.dict(os.environ, {"GRID904_KEY": KEY})
    def test_practice_preflight_accepts_measurements_but_submission_cannot(self, opener):
        self.run.model("first", "alpha", model)
        measures = self.run.measure(source_ids=[], cost_basis="included")
        self.assertEqual(set(measures), {"telemetry", "trace"})
        request = opener.return_value.open
        request.return_value = BytesIO(json.dumps(CHECK).encode())
        self.assertEqual(preflight_ranked("coding-0", measures), CHECK)
        self.assertNotIn("X-bench-key", request.call_args.args[0].headers)
        with self.assertRaises(ValueError):
            submit_ranked(TASK, measures, authorized=True)
        self.assertEqual(request.call_count, 1)

    @patch("bench.build_opener")
    @patch.dict(os.environ, {"GRID904_KEY": KEY})
    def test_keyless_preflight_and_identical_authorized_retry(self, opener):
        self.run.model("first", "alpha", model)
        entry = payload(self.run)
        self.assertFalse(opener.called)
        request = opener.return_value.open
        request.side_effect = [BytesIO(json.dumps(value).encode()) for value in (CHECK, RECEIPT, RECEIPT)]
        self.assertEqual(preflight_ranked(TASK, entry), CHECK)
        for _ in range(2):
            self.assertEqual(submit_ranked(TASK, entry, authorized=True), RECEIPT)
        probe, send, retry = [call.args[0] for call in request.call_args_list]
        self.assertEqual(probe.full_url, "https://bench.grid904.com/api/ranked/preflight?ref=starter-python")
        self.assertNotIn("X-bench-key", probe.headers)
        self.assertEqual(json.loads(probe.data), dict(taskId=TASK, telemetry=entry["telemetry"], trace=entry["trace"]))
        self.assertEqual(send.full_url, "https://bench.grid904.com/api/tasks/coding-1/submit?ref=starter-python")
        self.assertEqual(send.headers["X-bench-key"], KEY)
        self.assertEqual(send.data, retry.data)
        self.assertEqual(json.loads(send.data), entry)

    @patch("bench.build_opener")
    @patch.dict(os.environ, {"GRID904_KEY": KEY})
    def test_no_authority_or_modified_entry_blocks_post(self, opener):
        self.run.model("first", "alpha", model)
        entry = payload(self.run)
        for auth in (None, 1, False, "true"):
            with self.assertRaises(ValueError):
                submit_ranked(TASK, entry, authorized=auth)
        for task in ("coding-0", "final-3", "../coding-1", "coding-1?x"):
            with self.assertRaises(ValueError):
                submit_ranked(task, entry, authorized=True)
        with patch.dict(os.environ, {"GRID904_KEY": ""}), self.assertRaises(ValueError):
            submit_ranked(TASK, entry, authorized=True)
        entry["trace"]["spans"][0]["prompt"] = "omit"
        with self.assertRaises(ValueError):
            submit_ranked(TASK, entry, authorized=True)
        with self.assertRaises(ValueError):
            preflight_ranked(TASK, entry)
        self.assertFalse(opener.called)

    @patch("bench.build_opener")
    @patch.dict(os.environ, {"GRID904_KEY": KEY})
    def test_unexpected_receipt_and_rate_limit_are_not_retried(self, opener):
        self.run.model("first", "alpha", model)
        entry = payload(self.run)
        request = opener.return_value.open
        request.side_effect = [BytesIO(b"{}"), BytesIO(b"{}"), HTTPError("", 429, "limit reached", {}, None)]
        with self.assertRaisesRegex(RuntimeError, "preflight"):
            preflight_ranked(TASK, entry)
        with self.assertRaisesRegex(RuntimeError, "receipt"):
            submit_ranked(TASK, entry, authorized=True)
        with self.assertRaisesRegex(RuntimeError, "429"):
            submit_ranked(TASK, entry, authorized=True)
        self.assertEqual(request.call_count, 3)


class AsyncRankedSDK(IsolatedAsyncioTestCase):
    async def test_overflow_still_awaits_the_original_callback(self):
        run = AsyncRanked("async runner 2")
        for _ in range(128):
            await run.tool("lookup", lambda: 3, local=True)
        result = await run.model("first", "alpha", lambda: asyncio.sleep(0, result=5))
        self.assertEqual(result, 5)
        with self.assertRaisesRegex(ValueError, "128 spans"):
            run.report()

    async def test_overlapping_agents_keep_their_own_parent_and_retries(self):
        run = AsyncRanked("async runner 2")
        ready, resume = asyncio.Event(), asyncio.Event()

        async def get_response():
            ready.set()
            await resume.wait()
            return model()

        async def retry():
            await ready.wait()
            with self.assertRaises(ValueError):
                await run.tool("lookup", fail)
            with self.assertRaises(RuntimeError):
                run.report()
            await run.tool("lookup", lambda: 7, attempt=2)
            resume.set()

        await asyncio.gather(
            run.agent("writer", lambda: run.model("first", "alpha", get_response), round=1),
            run.agent("reviewer", lambda: run.skill("audit", retry), round=2))
        body = payload(run)
        spans = body["trace"]["spans"]
        self.assertEqual([s["parent"] for s in spans], [None, 1, None, 3, 4, 4])
        self.assertEqual([s["round"] for s in spans], [1, 1, 2, 2, 2, 2])
        self.assertEqual([s["attempt"] for s in spans[-2:]], [1, 2])
        self.assertEqual(body["telemetry"]["inputTokens"], 9)
        self.assertEqual(body["telemetry"]["toolUsage"][0]["errors"], 1)

    async def test_unawaited_child_cannot_produce_a_trace(self):
        run = AsyncRanked("async runner 2")
        started, resume = asyncio.Event(), asyncio.Event()

        async def slow():
            started.set()
            await resume.wait()

        async def parent():
            task = asyncio.create_task(run.tool("lookup", slow))
            await started.wait()
            return task

        child = await run.agent("writer", parent)
        resume.set()
        await child
        with self.assertRaisesRegex(RuntimeError, "parent"):
            run.report()

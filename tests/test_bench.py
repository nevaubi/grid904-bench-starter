"""Run with python -m unittest discover -s tests"""
import json
import os
from io import BytesIO
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

import bench
import planner
from compare import compare


class Client(TestCase):
    def setUp(self):
        self.task = "reasoning-0"
        self.answer = planner.run(planner.fixture())
        self.key = "g904_" + "1" * 64
        self.packet = planner.fixture()
        self.receipt = {"taskId": self.task, "ranked": False, "score": 70, "checks": []}

    def test_reject_non_practice_before_request(self):
        with patch("bench._request") as send:
            for task_id in ["finance-1", "final-2", "law-0/../law-1", "coding-0?name=x", "law-0 "]:
                with self.assertRaises(ValueError):
                    bench.get_task(task_id)
                with self.assertRaises(ValueError):
                    bench.record_practice(task_id, self.answer, "stable-001")
                with self.assertRaises(ValueError):
                    bench.preview(task_id, self.answer)
            send.assert_not_called()

    def test_preview_never_uses_key(self):
        result = {**self.receipt, "preview": True}
        with patch.dict(os.environ, GRID904_KEY=self.key), patch("bench.build_opener") as opener:
            mock = opener.return_value.open
            mock.side_effect = [BytesIO(json.dumps(x).encode()) for x in [self.packet, result]]
            self.assertEqual(bench.preview(self.task, self.answer), result)
            a, b = [v.args[0] for v in mock.call_args_list]
            self.assertEqual(a.get_method(), "GET")
            self.assertEqual(b.full_url, "https://bench.grid904.com/api/preview/reasoning-0?ref=starter-python")
            self.assertEqual(json.loads(b.data), {"answer": self.answer})
            self.assertNotIn(self.key, str([a.headers, b.headers]))

    def test_record(self):
        with patch.dict(os.environ, GRID904_KEY=self.key), patch("bench._request") as send:
            send.side_effect = [self.packet, self.receipt]
            result = bench.record_practice(self.task, self.answer, "stable-001")
            self.assertFalse(result["ranked"])
            send.assert_called_with("/api/tasks/reasoning-0/submit",
                                    {"answer": self.answer, "idempotencyKey": "stable-001"}, self.key)

    def test_missing_key(self):
        with patch.dict(os.environ, GRID904_KEY=""), self.assertRaises(ValueError):
            bench.record_practice(self.task, self.answer, "stable-001")

    def test_mismatched_packet(self):
        with patch("bench._request", return_value={**self.packet, "status": "open"}):
            with self.assertRaises(RuntimeError):
                bench.get_task(self.task)

    def test_extra_fields_and_credentials(self):
        for d in [{"apiKey": self.key}, {"stations": [self.key]}, {"value": {"x": "nested"}}]:
            with patch("bench._request", return_value=self.packet) as send:
                with self.assertRaises(ValueError):
                    bench.preview(self.task, {**self.answer, **d})
                self.assertEqual(send.call_count, 1)  # GET only

    def test_oversized_body(self):
        with patch("bench.build_opener") as opener, self.assertRaises(ValueError):
            bench._request("/api/preview/coding-0", {"program": ["x" * 65536]})
        opener.assert_not_called()

    def test_rate_limit(self):
        with patch("bench.build_opener") as opener:
            opener.return_value.open.side_effect = HTTPError("", 429, "slow down", None, None)
            with self.assertRaisesRegex(RuntimeError, "429"):
                bench.get_task("coding-0")

    def test_redirect_policy(self):
        self.assertIsNone(bench._NoRedirect().redirect_request(None))


class Planning(TestCase):
    def test_comparison(self):
        case = compare("python", planner.fixture())
        self.assertEqual((case["overlap_blind_value"], case["verified_value"]), (13, 27))
        self.assertEqual(case["improvement"], 14)

    def test_invalid_totals(self):
        case = planner.fixture()
        with self.assertRaisesRegex(ValueError, "totals"):
            planner.verify(planner.read(case), {**planner.run(case), "cost": 0})

    def test_suboptimal(self):
        data = planner.read(planner.fixture())
        with self.assertRaisesRegex(ValueError, "suboptimal"):
            planner.verify(data, planner.plan(data, greedy=True))

    def test_infeasible(self):
        data = planner.read(planner.fixture())
        with self.assertRaisesRegex(ValueError, "budget"):
            planner.plan({**data, "budget": 1})

    def test_tiebreak(self):
        data = planner.read(planner.fixture())
        data["weights"] = dict.fromkeys(data["weights"], 0)
        self.assertEqual(planner.plan(data)["cost"], 6)

    def test_closed_or_ranked(self):
        with self.assertRaises(ValueError):
            planner.read({**planner.fixture(), "id": "reasoning-1"})

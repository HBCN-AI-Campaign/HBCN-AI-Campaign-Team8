"""Backend <-> runtime wire contract, driven through a real httpx MockTransport.

The page depends on three things this file pins down without a live runtime:
the run transport budget is derived from what the runtime reports, partial or
failed runs still end in an explicit no-answer result, and the runtime's own
timeout/failure split survives into the text the user reads. Upstream text is
never echoed: unmapped warnings collapse to our own neutral copy.
"""
import asyncio
import json
import unittest
from unittest.mock import patch

import httpx

from app.assistant_execution import (
    _RUNTIME_FAILURE_FALLBACK,
    _RUNTIME_FAILURE_REASONS,
    execute_events,
    run_transport_timeout,
)
from app.assistant_readiness import ASSISTANT_PROTOCOL

FALLBACK = httpx.Timeout(45.0, connect=5.0)


def collect(frames, *, ready=None, failure=None, spy_timeout=None):
    """Run execute_events against a MockTransport standing in for the runtime.

    ``failure`` is raised for the /runs request so transport errors take the same
    path they would against a real runtime.
    """
    requests = []

    async def handler(request):
        requests.append(request)
        if request.url.path == "/readyz":
            payload = {"status": "ready", "configured": True, "assistant_protocol": ASSISTANT_PROTOCOL}
            payload.update(ready or {})
            return httpx.Response(200, json=payload)
        if failure is not None:
            raise failure
        body = "".join("data: " + json.dumps(frame) + "\n\n" for frame in frames)
        return httpx.Response(200, text=body)

    async def run():
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        patches = [
            patch("app.assistant_execution.httpx.AsyncClient", return_value=client),
            patch("app.assistant_execution.settings.ASSISTANT_RUNTIME_URL", "http://runtime"),
            patch("app.assistant_execution.settings.ASSISTANT_RUNTIME_TOKEN", "runtime-token"),
        ]
        if spy_timeout is not None:
            patches.append(patch("app.assistant_execution.run_transport_timeout", side_effect=spy_timeout))
        for item in patches:
            item.start()
        try:
            return [event async for event in execute_events(
                "核对合成材料", {}, "审核指引", retrieve=lambda *_: [], configured=lambda: True,
            )]
        finally:
            for item in reversed(patches):
                item.stop()

    return asyncio.run(run()), requests


def warning_text(events):
    warnings = [event["message"] for event in events if event["event"] == "warning"]
    assert warnings, events
    return warnings[0]


class RunTransportBudgetTests(unittest.TestCase):
    def test_reported_budget_wins_over_the_local_fallback(self):
        derived = run_transport_timeout({"run_timeout_ms": 40_000}, FALLBACK)
        self.assertEqual(derived.read, 45.0)
        self.assertEqual(derived.read, 40.0 + 5.0)

    def test_one_hour_budget_is_not_clamped_to_four_minutes(self):
        timeout = run_transport_timeout({'run_timeout_ms': 3_600_000}, FALLBACK)
        self.assertEqual(timeout.read, 3605)
        self.assertEqual(timeout.connect, 5)

    def test_absent_or_nonsense_budget_keeps_the_fallback(self):
        for readiness in ({}, {"run_timeout_ms": None}, {"run_timeout_ms": 0},
                          {"run_timeout_ms": -1}, {"run_timeout_ms": "40000"}):
            with self.subTest(readiness=readiness):
                self.assertIs(run_transport_timeout(readiness, FALLBACK), FALLBACK)

    def test_execute_events_sizes_the_run_from_the_runtime_probe(self):
        seen = []
        events, _ = collect([{"event": "assistant_result", "answer": "人工核对结论。"}],
                            ready={"request_timeout_ms": 8_000},
                            spy_timeout=lambda readiness, fallback: seen.append(readiness) or fallback)
        self.assertTrue(events)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0]["run_timeout_ms"], 8_000)
        self.assertEqual(seen[0]["model"], None)


class FailureClassificationTests(unittest.TestCase):
    def test_runtime_timeout_and_failure_keep_their_own_reasons(self):
        for upstream, expected in _RUNTIME_FAILURE_REASONS.items():
            with self.subTest(upstream=upstream):
                events, _ = collect([{"event": "step", "step": {"key": "compose", "status": "error"}},
                                     {"event": "warning", "message": upstream}])
                self.assertEqual(warning_text(events), expected)
                self.assertIsNone(events[-1]["answer"])
                self.assertEqual(events[-1]["citations"], [])

    def test_timeout_reason_is_not_the_generic_one(self):
        self.assertNotEqual(_RUNTIME_FAILURE_REASONS["OpenCode agent run timed out"],
                            _RUNTIME_FAILURE_REASONS["OpenCode agent run did not complete"])

    def test_unmapped_upstream_warning_is_replaced_not_echoed(self):
        secret = "upstream pool exhausted at 10.0.0.7:5432"
        events, _ = collect([{"event": "warning", "message": secret}])
        self.assertEqual(warning_text(events), _RUNTIME_FAILURE_FALLBACK)
        self.assertNotIn("10.0.0.7", json.dumps(events))

    def test_transport_timeout_is_reported_as_a_timeout(self):
        events, _ = collect([], failure=httpx.ReadTimeout("read timed out"))
        self.assertIn("超时", warning_text(events))
        self.assertIsNone(events[-1]["answer"])

    def test_transport_failure_still_ends_in_an_explicit_no_answer(self):
        events, _ = collect([], failure=httpx.ConnectError("refused"))
        self.assertEqual(warning_text(events), _RUNTIME_FAILURE_FALLBACK)
        self.assertIsNone(events[-1]["answer"])

    def test_missing_result_frame_never_fakes_an_answer(self):
        events, _ = collect([{"event": "step", "step": {"key": "compose", "status": "completed"}}])
        self.assertEqual(events[-1]["event"], "assistant_result")
        self.assertIsNone(events[-1]["answer"])
        self.assertEqual(events[-1]["citations"], [])

    def test_unconfigured_runtime_never_posts_a_run(self):
        async def run():
            patches = [patch("app.assistant_execution.settings.ASSISTANT_RUNTIME_URL", ""),
                       patch("app.assistant_execution.settings.ASSISTANT_RUNTIME_TOKEN", "")]
            for item in patches:
                item.start()
            try:
                return [event async for event in execute_events(
                    "核对材料", {}, "指引", retrieve=lambda *_: [], configured=lambda: False)]
            finally:
                for item in reversed(patches):
                    item.stop()
        events = asyncio.run(run())
        self.assertIsNone(events[-1]["answer"])
        self.assertEqual(len(events), 2)


class ProtocolFrameTests(unittest.TestCase):
    def test_unknown_frames_are_ignored_and_result_frames_still_parse(self):
        events, requests = collect([
            {"event": "future_event", "payload": {"unknown": True}},
            {"event": "tool", "tool": {"status": "completed"}},
            {"event": "assistant_result", "answer": "币种为上币，金额为 100。"},
        ])
        self.assertEqual(requests[-1].headers["Authorization"], "Bearer runtime-token")
        self.assertEqual(events[-1]["answer"], "币种为上币，金额为 100。")
        self.assertEqual([event["event"] for event in events if event["event"] == "assistant_result"],
                         ["assistant_result"])

    def test_malformed_data_frame_does_not_abort_the_stream(self):
        async def handler(request):
            if request.url.path == "/readyz":
                return httpx.Response(200, json={"status": "ready", "configured": True,
                                                 "assistant_protocol": ASSISTANT_PROTOCOL})
            return httpx.Response(200, text='data: {not json\n\n'
                                            'data: {"event": "assistant_result", "answer": "结论。"}\n\n')

        async def run():
            client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            with patch("app.assistant_execution.httpx.AsyncClient", return_value=client), patch(
                "app.assistant_execution.settings.ASSISTANT_RUNTIME_URL", "http://runtime"
            ), patch("app.assistant_execution.settings.ASSISTANT_RUNTIME_TOKEN", "runtime-token"):
                return [event async for event in execute_events(
                    "核对材料", {}, "指引", retrieve=lambda *_: [], configured=lambda: True)]

        events = asyncio.run(run())
        self.assertEqual(events[-1]["answer"], "结论。")


if __name__ == "__main__":
    unittest.main()
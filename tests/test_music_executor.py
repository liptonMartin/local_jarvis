import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import ANY, patch

from jarvis import music_executor
from jarvis.music import MusicAction, MusicStatus, decode_request, decode_status, encode_message, now_ms


@unittest.skipUnless(sys.platform == "win32", "Windows PowerShell adapter")
class WindowsAdapterTests(unittest.TestCase):
    def test_cold_wave_guards_and_single_dispatch(self):
        fixture = Path(__file__).with_name("music_wave_fixture.ps1")
        result = subprocess.run(
            [str(music_executor._windows_powershell()), "-NoProfile", "-NonInteractive",
             "-File", str(fixture)],
            capture_output=True,
            timeout=12,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))


class MusicProtocolTests(unittest.TestCase):
    def setUp(self):
        self.request_id = "84ac716fee794ec8a007a8943103f3b8"
        self.deadline = now_ms() + 1000
        self.fields = {
            "request_id": self.request_id, "action": "next", "deadline_ms": self.deadline,
        }
        self.payload = encode_message(self.fields)

    def test_request_requires_exact_ascii_json_line(self):
        self.assertEqual(decode_request(self.payload), (self.request_id, MusicAction.NEXT, self.deadline))
        malformed = [
            encode_message(self.fields | {"uri": "fixture://example"}),
            encode_message(self.fields | {"action": "pause"}),
            encode_message(self.fields | {"request_id": "../fixture"}),
            encode_message(self.fields | {"deadline_ms": True}),
            self.payload[:-2] + b',"action":"next"}\n',
            self.payload + b"\n",
            self.payload.rstrip(),
            b" " * 256 + self.payload,
            b"\xff" + self.payload,
        ]
        for payload in malformed:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                decode_request(payload)

    def test_wave_and_resume_round_trip(self):
        for action in (MusicAction.WAVE, MusicAction.RESUME):
            with self.subTest(action=action):
                payload = encode_message(self.fields | {"action": action})
                self.assertEqual(decode_request(payload), (self.request_id, action, self.deadline))

    def test_response_requires_correlated_status(self):
        response = encode_message({"request_id": self.request_id, "status": "playing"})
        self.assertEqual(decode_status(response, self.request_id), MusicStatus.PLAYING)
        with self.assertRaises(ValueError):
            decode_status(response, "other")

    def test_replay_never_invokes_adapter_again(self):
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(music_executor.sys, "platform", "win32"),
            patch.object(music_executor, "_receipt_directory", return_value=Path(temporary) / "receipts"),
            patch.object(music_executor, "_invoke_adapter", return_value=MusicStatus.PLAYING) as adapter,
        ):
            cancel = Event()
            first = music_executor.handle_request(self.payload, self.request_id, self.deadline, cancel)
            second = music_executor.handle_request(self.payload, self.request_id, self.deadline, cancel)
            self.assertEqual((first, second), (MusicStatus.PLAYING, MusicStatus.UNCONFIRMED))
            adapter.assert_called_once_with(self.payload, self.request_id, self.deadline, cancel, ANY)

    def test_explicit_receipt_path_and_diagnostic(self):
        diagnostics = []
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(music_executor.sys, "platform", "win32"),
            patch.object(music_executor, "_receipt_directory") as default_dir,
            patch.object(music_executor, "_invoke_adapter", return_value=MusicStatus.PLAYING) as adapter,
        ):
            receipts = Path(temporary) / "music" / "receipts"
            first = music_executor.handle_request(
                self.payload, self.request_id, self.deadline, Event(),
                receipt_dir=receipts, report=diagnostics.append,
            )
            blocked = receipts / self.request_id
            self.assertTrue(blocked.is_file())
            second = music_executor.handle_request(
                self.payload, self.request_id, self.deadline, Event(),
                receipt_dir=blocked, report=diagnostics.append,
            )
            self.assertEqual((first, second), (MusicStatus.PLAYING, MusicStatus.UNAVAILABLE))
            self.assertEqual(diagnostics, ["receipt_unavailable"])
            default_dir.assert_not_called()
            adapter.assert_called_once()

    def test_expired_far_future_and_cancelled_requests_never_reserve_or_dispatch(self):
        with (
            patch.object(music_executor.sys, "platform", "win32"),
            patch.object(music_executor, "_receipt_directory") as directory,
            patch.object(music_executor, "_invoke_adapter") as adapter,
        ):
            for deadline, is_cancelled in [(now_ms() - 1, False), (now_ms() + 120_000, False), (self.deadline, True)]:
                with self.subTest(deadline=deadline, cancelled=is_cancelled):
                    cancelled = Event()
                    if is_cancelled:
                        cancelled.set()
                    status = music_executor.handle_request(self.payload, self.request_id, deadline, cancelled)
                    self.assertEqual(status, MusicStatus.UNAVAILABLE)
            directory.assert_not_called()
            adapter.assert_not_called()

    def test_standalone_expired_request_replies_and_exits_with_stdin_still_open(self):
        payload = encode_message(self.fields | {"deadline_ms": 0})
        with subprocess.Popen(
            [sys.executable, "-m", "jarvis.music_executor"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as broker:
            assert broker.stdin is not None and broker.stdout is not None
            try:
                broker.stdin.write(payload)
                broker.stdin.flush()
                self.assertEqual(broker.wait(timeout=5), 0)
                self.assertEqual(decode_status(broker.stdout.read(), self.request_id), MusicStatus.UNAVAILABLE)
            finally:
                if broker.poll() is None:
                    broker.kill()

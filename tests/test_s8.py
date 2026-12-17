import asyncio
import contextlib
import io
import math
import struct
import time
import unittest
from pathlib import Path

import numpy as np
from scipy.signal import fftconvolve

from jarvis.audio import Frame, SPEECH_BLOCK, SPEECH_RATE
from jarvis.config import load_config
from jarvis.conversation import Conversation
from jarvis.duplex import (
    BargeInDetector,
    EchoCanceller,
    PlaybackReference,
)
from jarvis.interfaces import ChatMessage, ReplyUnavailable
from jarvis.output import LocalSpeechOutput
from jarvis.speech import (
    current_threshold,
    observe_frame,
    reset_activity,
    voiced,
)
from jarvis.voice import Turn, run_voice, say

ROOT = Path(__file__).resolve().parents[1]
GAIN_IMPULSE = (
    (0, 0.65), (7, 0.22), (31, -0.14), (113, 0.08), (407, 0.04),
)


class Events:
    def __init__(self):
        self.items = []

    def event(self, name, **fields):
        self.items.append((name, fields))

    def named(self, name):
        return [fields for key, fields in self.items if key == name]


def silent_frame(start=0, at=None):
    return Frame(start, start / SPEECH_RATE if at is None else at,
                 bytes(SPEECH_BLOCK * 2))


def voiced_frame(start=0, at=None, amplitude=1500):
    return Frame(start, start / SPEECH_RATE if at is None else at,
                 struct.pack("<h", amplitude) * SPEECH_BLOCK)


def synth_reference(seconds=3.2, seed=11, amplitude=2500.0):
    rate = SPEECH_RATE
    rng = np.random.default_rng(seed)
    count = int(seconds * rate)
    signal = np.convolve(rng.normal(0, 1, count), np.hanning(31) / np.hanning(31).sum(),
                         mode="same")
    envelope = 0.5 + 0.5 * np.sin(2 * np.pi * 2.3 * np.arange(count) / rate) ** 2
    signal = signal * envelope / np.std(signal) * amplitude
    return np.clip(np.rint(signal), -24000, 24000).astype(np.int16)


def make_echo(reference, gain=1.0, seed=7):
    rate = SPEECH_RATE
    rng = np.random.default_rng(seed)
    delay = int(0.18 * rate)
    impulse = np.zeros(delay + 500, dtype=np.float32)
    for offset, weight in GAIN_IMPULSE:
        impulse[delay + offset] = weight
    echo = fftconvolve(reference.astype(np.float32), impulse * gain)[:len(reference)]
    noise = rng.normal(0, 12, len(echo))
    return np.clip(np.rint(echo + noise), -32768, 32767).astype(np.int16)


class EchoControlTests(unittest.TestCase):
    def test_absent_echo_enters_bypass_and_still_detects_human_speech(self):
        reference = synth_reference(seconds=3.2, amplitude=8000)
        rng = np.random.default_rng(13)
        low_noise = np.clip(np.rint(rng.normal(0, 0.5, len(reference))), -5, 5)
        human = np.convolve(
            rng.normal(0, 1, len(reference)),
            np.hanning(31) / np.hanning(31).sum(),
            mode="same",
        )
        human = human / np.std(human) * 150.0
        onset = 2.0
        mic = low_noise.astype(np.float32)
        start = int(onset * SPEECH_RATE)
        mic[start:start + SPEECH_RATE] += human[:SPEECH_RATE]
        mic = np.clip(np.rint(mic), -32768, 32767).astype(np.int16)
        playback = PlaybackReference()
        playback.start(reference.tobytes(), 0.0)
        canceller = EchoCanceller(playback)
        detector = BargeInDetector()
        reset_activity()
        self.addCleanup(reset_activity)
        events = []
        bypass_at = None
        for offset in range(0, len(mic) - SPEECH_BLOCK, SPEECH_BLOCK):
            frame = Frame(offset, offset / SPEECH_RATE,
                          mic[offset:offset + SPEECH_BLOCK].tobytes())
            clean = canceller.process(frame)
            if not canceller.blocked:
                observe_frame(clean.pcm)
            if canceller._bypass and bypass_at is None:
                bypass_at = offset / SPEECH_RATE
            found = detector.feed(
                clean, echo_blocked=canceller.blocked,
                echo_threshold=canceller.barge_threshold(),
                threshold=current_threshold(),
            )
            if found is not None:
                events.append(found)
                break
        self.assertIsNotNone(bypass_at)
        self.assertLess(bypass_at, onset)
        self.assertTrue(canceller._bypass)
        self.assertLess(current_threshold(), 100.0)
        self.assertEqual(len(events), 1)
        self.assertGreaterEqual(events[0].onset_at, onset - 0.03)
        self.assertLess(events[0].onset_at, onset + 0.2)

    def test_adaptive_vad_raises_with_steady_noise(self):
        reset_activity()
        self.addCleanup(reset_activity)
        observe_frame(bytes(SPEECH_BLOCK * 2))
        self.assertAlmostEqual(current_threshold(), 70.0)
        self.assertTrue(voiced(struct.pack("<h", 150) * SPEECH_BLOCK))
        reset_activity()
        noise = struct.pack("<h", 250) * SPEECH_BLOCK
        for _ in range(240):
            observe_frame(noise)
        self.assertGreater(current_threshold(), 350.0)
        self.assertFalse(voiced(struct.pack("<h", 300) * SPEECH_BLOCK))
        self.assertTrue(voiced(struct.pack("<h", 450) * SPEECH_BLOCK))

    def test_echo_only_at_several_gains_never_barges(self):
        reference = synth_reference()
        for gain in (0.35, 1.0, 2.0):
            with self.subTest(gain=gain):
                mic = make_echo(reference, gain, seed=9)
                playback = PlaybackReference()
                playback.start(reference.tobytes(), 0.0)
                canceller = EchoCanceller(playback)
                detector = BargeInDetector()
                events = []
                residual = []
                ready_at = None
                blocked_before_ready = False
                for start in range(0, len(mic) - SPEECH_BLOCK, SPEECH_BLOCK):
                    frame = Frame(start, start / SPEECH_RATE,
                                  mic[start:start + SPEECH_BLOCK].tobytes())
                    clean = canceller.process(frame)
                    if canceller.blocked and not canceller._ready:
                        blocked_before_ready = True
                    if canceller._ready and ready_at is None:
                        ready_at = start / SPEECH_RATE
                    event = detector.feed(
                        clean, echo_blocked=canceller.blocked,
                        echo_threshold=canceller.barge_threshold(),
                    )
                    if event is not None:
                        events.append(event)
                    residual.append(np.frombuffer(clean.pcm, dtype="<i2").astype(np.float32))
                self.assertTrue(blocked_before_ready)
                self.assertIsNotNone(ready_at)
                self.assertLess(ready_at, 1.2)
                self.assertEqual(events, [])
                self.assertTrue(canceller._ready)
                self.assertAlmostEqual(canceller.delay_ms, 170.0, delta=5.0)
                self.assertGreater(canceller.estimate_suppression_db or 0.0, 15.0)
                res = np.concatenate(residual)
                a = int((ready_at + 0.1) * SPEECH_RATE)
                b = int(3.0 * SPEECH_RATE)
                mic_rms = math.sqrt(float(np.mean(mic[a:b].astype(np.float64) ** 2)))
                res_rms = math.sqrt(float(np.mean(res[a:b].astype(np.float64) ** 2)))
                self.assertGreater(20 * math.log10(mic_rms / max(res_rms, 1.0)), 15.0)

    def test_user_speech_over_echo_triggers_and_keeps_pre_roll(self):
        reference = synth_reference()
        echo = make_echo(reference, 1.0, seed=10)
        rng = np.random.default_rng(12)
        human = np.convolve(
            rng.normal(0, 1, len(reference)),
            np.hanning(31) / np.hanning(31).sum(),
            mode="same",
        )
        human = human / np.std(human) * 1200.0
        onset_sample = int(2.0 * SPEECH_RATE)
        mic = echo.astype(np.float32).copy()
        mic[onset_sample:onset_sample + SPEECH_RATE] += human[:SPEECH_RATE]
        mic = np.clip(np.rint(mic), -32768, 32767).astype(np.int16)
        playback = PlaybackReference()
        playback.start(reference.tobytes(), 0.0)
        canceller = EchoCanceller(playback)
        detector = BargeInDetector()
        event = None
        before = []
        for start in range(0, len(mic) - SPEECH_BLOCK, SPEECH_BLOCK):
            frame = Frame(start, start / SPEECH_RATE,
                          mic[start:start + SPEECH_BLOCK].tobytes())
            clean = canceller.process(frame)
            found = detector.feed(
                clean, echo_blocked=canceller.blocked,
                echo_threshold=canceller.barge_threshold(),
            )
            if found is not None:
                event = found
                break
            before.append(found)
        self.assertIsNotNone(event)
        self.assertIsNotNone(canceller._ready)
        self.assertGreaterEqual(event.onset_sample, onset_sample - SPEECH_BLOCK * 2)
        self.assertLess(event.onset_sample, onset_sample + SPEECH_RATE // 2)
        self.assertTrue(any(frame.end > event.onset_sample for frame in event.frames))
        self.assertTrue(any(frame.start < event.onset_sample for frame in event.frames))
        self.assertGreaterEqual(len(event.frames), 8)
        self.assertTrue(all(item is None for item in before))

    def test_threshold_and_gap_reject_short_or_quiet_events(self):
        detector = BargeInDetector(onset_ms=160, gap_ms=160, pre_roll_ms=250)
        fired = []
        for index in range(4):
            fired.append(detector.feed(voiced_frame(index * SPEECH_BLOCK)))
        self.assertEqual(fired, [None] * 4)
        self.assertTrue(detector.pending_voiced())
        for index in range(4, 12):
            fired.append(detector.feed(silent_frame(index * SPEECH_BLOCK)))
        self.assertTrue(all(item is None for item in fired))
        self.assertFalse(detector.pending_voiced())
        # Quiet speech below a raised echo threshold is not an interruption.
        quiet = []
        for index in range(12, 20):
            frame = voiced_frame(index * SPEECH_BLOCK, amplitude=350)
            quiet.append(detector.feed(frame, echo_threshold=500.0))
        self.assertEqual(quiet, [None] * 8)
        event = None
        for index in range(20, 30):
            event = detector.feed(voiced_frame(index * SPEECH_BLOCK))
            if event is not None:
                break
        self.assertIsNotNone(event)
        self.assertGreaterEqual(len(event.frames), 8)
        self.assertEqual(event.voiced_samples, 160 * SPEECH_RATE // 1000)

    def test_default_onset_ignores_a_160_ms_transient_and_accepts_240_ms(self):
        detector = BargeInDetector()
        fired = [detector.feed(voiced_frame(index * SPEECH_BLOCK))
                 for index in range(8)]
        self.assertEqual(fired, [None] * 8)
        self.assertTrue(detector.pending_voiced())
        event = None
        for index in range(8, 12):
            event = detector.feed(voiced_frame(index * SPEECH_BLOCK))
            if event is not None:
                break
        self.assertIsNotNone(event)
        self.assertEqual(event.voiced_samples, 240 * SPEECH_RATE // 1000)

    def test_detector_resets_on_discontinuity_and_can_trigger_repeatedly(self):
        detector = BargeInDetector(onset_ms=100, gap_ms=100)
        for index in range(4):
            detector.feed(voiced_frame(index * SPEECH_BLOCK))
        self.assertTrue(detector.pending_voiced())
        broken = Frame(0, 0.0, struct.pack("<h", 1500) * SPEECH_BLOCK, discontinuity=True)
        self.assertIsNone(detector.feed(broken))
        self.assertFalse(detector.pending_voiced())
        events = []
        for cycle in range(2):
            start = 10 * cycle * SPEECH_BLOCK
            for index in range(6):
                event = detector.feed(voiced_frame(start + index * SPEECH_BLOCK))
                if event is not None:
                    events.append(event)
                    break
            for index in range(6):
                detector.feed(silent_frame(start + (6 + index) * SPEECH_BLOCK))
        self.assertEqual(len(events), 2)

    def test_reference_timeline_truncates_finished_playback(self):
        reference = PlaybackReference(rate=1000, keep_seconds=5)
        samples = struct.pack("<4h", 100, 200, 300, 400)
        entry = reference.start(samples, 1.0)
        self.assertTrue(reference.overlaps(0.9, 1.2))
        self.assertFalse(reference.overlaps(2.0, 2.1))
        target = reference.extract(1.001, 2)
        self.assertEqual(list(target), [200.0, 300.0])
        reference.finish(entry, dac_end=1.002)
        clipped = reference.extract(1.001, 2)
        self.assertEqual(list(clipped), [200.0, 0.0])
        self.assertAlmostEqual(reference.latest_end(), 1.002)


class LedgerAndConversationTests(unittest.TestCase):
    def test_interrupt_keeps_only_confirmed_heard_text_and_ignores_stale(self):
        clock = type("Clock", (), {"monotonic": lambda self: 0.0})()
        events = Events()
        conversation = Conversation(
            "Persona", clock, 20, events, session_factory=lambda: "s1",
        )
        conversation.start()
        request = conversation.begin_request("question", "Р Р°СЃСЃРєР°Р¶Рё РёСЃС‚РѕСЂРёСЋ")
        self.assertTrue(conversation.first_phrase(request))
        self.assertTrue(conversation.interrupt_turn(request, "РџРµСЂРІР°СЏ С„СЂР°Р·Р°."))
        self.assertEqual(conversation.state, "LISTENING")
        self.assertIsNone(conversation.active_request)
        self.assertFalse(conversation.first_phrase(request))
        self.assertFalse(conversation.finish_turn(request, "Р—Р°РїРѕР·РґР»Р°СЏ С„СЂР°Р·Р°."))
        self.assertFalse(conversation.interrupt_turn(request, "Р•С‰С‘"))
        follow_up = conversation.begin_request("question", "РЎС‚РѕРї, РґР°РІР°Р№ РєРѕСЂРѕС‡Рµ")
        self.assertEqual(follow_up.messages, (
            ChatMessage("system", "Persona"),
            ChatMessage("user", "Р Р°СЃСЃРєР°Р¶Рё РёСЃС‚РѕСЂРёСЋ"),
            ChatMessage("assistant", "РџРµСЂРІР°СЏ С„СЂР°Р·Р°."),
            ChatMessage("user", "РЎС‚РѕРї, РґР°РІР°Р№ РєРѕСЂРѕС‡Рµ"),
        ))
        self.assertTrue(conversation.finish_turn(follow_up, "РљРѕСЂРѕС‚РєРѕ."))
        second = conversation.begin_request("question", "Р’С‚РѕСЂРѕР№ РІРѕРїСЂРѕСЃ")
        self.assertTrue(conversation.interrupt_turn(second, "   "))
        third = conversation.begin_request("question", "РўСЂРµС‚РёР№ РІРѕРїСЂРѕСЃ")
        self.assertNotIn(ChatMessage("assistant", ""), third.messages)
        self.assertEqual(third.messages[-2:], (
            ChatMessage("user", "Р’С‚РѕСЂРѕР№ РІРѕРїСЂРѕСЃ"),
            ChatMessage("user", "РўСЂРµС‚РёР№ РІРѕРїСЂРѕСЃ"),
        ))
        self.assertIn({"state": "LISTENING", "session_id": "s1", "turn_id": 1,
                       "reason": "barge_in"}, events.named("STATE"))

    def test_aborted_phrase_is_not_reported_as_spoken(self):
        class Output:
            async def speak(self, text):
                return text != "Р’С‚РѕСЂР°СЏ С„СЂР°Р·Р°."

            async def close(self):
                pass

        from jarvis.interfaces import Cancellation
        from jarvis.streaming import stream_answer

        class Provider:
            async def stream(self, messages, cancel):
                yield "РџРµСЂРІР°СЏ С„СЂР°Р·Р°. "
                yield "Р’С‚РѕСЂР°СЏ С„СЂР°Р·Р°."

        spoken = []
        with contextlib.redirect_stdout(io.StringIO()):
            asyncio.run(stream_answer(
                Provider(), [ChatMessage("system", "P"), ChatMessage("user", "Q")],
                Cancellation.create().event, Output().speak, Events(),
                show_dialogue=False, on_spoken=spoken.append,
            ))
        self.assertEqual(spoken, ["РџРµСЂРІР°СЏ С„СЂР°Р·Р°."])

    def test_say_reports_aborted_playback(self):
        class Output:
            async def speak(self, text):
                return False

        class Events:
            def event(self, name, **fields):
                pass

        result = asyncio.run(say(Output(), "Р¤СЂР°Р·Р°", Events()))
        self.assertFalse(result)

    def _local_output(self, player):
        synthesizer = type("Synth", (), {"render": lambda self, text: b"\0\0" * 160})()
        return LocalSpeechOutput(synthesizer, player)

    def test_local_speech_output_returns_false_after_stop(self):
        class Player:
            def __init__(self):
                self.stopped = False

            async def play(self, pcm):
                await asyncio.sleep(0)
                return not self.stopped

            async def stop(self):
                self.stopped = True

        async def scenario():
            player = Player()
            output = self._local_output(player)
            played = await output.speak("Р¤СЂР°Р·Р°")
            self.assertTrue(played)
            await output.stop()
            stopped = await output.speak("Р•С‰С‘")
            self.assertFalse(stopped)
            await output.close()
            return True

        self.assertTrue(asyncio.run(scenario()))


class BargeInIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def config(self):
        return load_config(ROOT / "config.example.yaml")

    async def test_barge_cancels_late_reply_and_keeps_heard_context(self):
        events = Events()
        config = self.config()
        clock = type("Clock", (), {"monotonic": lambda self: 100.0})()
        conversation = Conversation(
            "Persona", clock, 20, events, session_factory=lambda: "s1",
        )
        conversation.start()
        first_spoken = asyncio.Event()
        output_spoken = []
        stop_calls = []

        class Output:
            async def speak(self, text):
                output_spoken.append(text)
                if text == "РџРµСЂРІР°СЏ С„СЂР°Р·Р°.":
                    first_spoken.set()
                return True

            async def stop(self):
                stop_calls.append(True)

            async def close(self):
                pass

        class Provider:
            def __init__(self):
                self.requests = []
                self.cancel_events = []

            async def stream(self, messages, cancel):
                self.requests.append(list(messages))
                self.cancel_events.append(cancel)
                if len(self.requests) == 1:
                    yield "РџРµСЂРІР°СЏ С„СЂР°Р·Р°. "
                    while not cancel.is_set():
                        await asyncio.sleep(0.01)
                    return
                yield "РљРѕСЂРѕС‚РєРѕ."

            async def close(self):
                pass

        provider = Provider()

        class Source:
            def __init__(self):
                self.stage = 0
                self.frames = []

            async def read(self):
                if self.stage == 0:
                    self.stage = 1
                    return silent_frame(0, time.monotonic())
                if self.stage == 1:
                    await asyncio.wait_for(first_spoken.wait(), 2)
                    t = time.monotonic()
                    start = SPEECH_BLOCK
                    self.frames = [
                        voiced_frame(start + index * SPEECH_BLOCK, t)
                        for index in range(12)
                    ]
                    self.frames.append(silent_frame(start + 12 * SPEECH_BLOCK, time.monotonic()))
                    self.stage = 2
                if self.frames:
                    return self.frames.pop(0)
                raise EOFError

            def discard_pending(self):
                pass

            def close(self):
                pass

        class Turns:
            def __init__(self):
                self.calls = 0
                self.capture_calls = 0
                self.captured = []
                self.after_capture = False

            def feed(self, frame):
                self.calls += 1
                if self.after_capture:
                    self.after_capture = False
                    return Turn("question", "СЃС‚РѕРї РґР°РІР°Р№ РєРѕСЂРѕС‡Рµ")
                if self.calls == 1:
                    return Turn("question", "СЂР°СЃСЃРєР°Р¶Рё РёСЃС‚РѕСЂРёСЋ")
                return None

            def start_capture(self, frames):
                self.capture_calls += 1
                self.captured = list(frames)
                self.after_capture = True
                return None

            def reset(self):
                pass

        turns = Turns()
        with contextlib.redirect_stdout(io.StringIO()):
            status = await asyncio.wait_for(run_voice(
                Source(), Output(), provider, turns, config, "Persona", events,
                conversation=conversation, escape=lambda: False,
            ), 3)
        self.assertEqual(status, 0)
        self.assertEqual(output_spoken, ["РџРµСЂРІР°СЏ С„СЂР°Р·Р°.", "РљРѕСЂРѕС‚РєРѕ."])
        self.assertEqual(len(stop_calls), 1)
        self.assertEqual(len(provider.requests), 2)
        self.assertTrue(provider.cancel_events[0].is_set())
        self.assertEqual(provider.requests[1], [
            ChatMessage("system", "Persona"),
            ChatMessage("user", "СЂР°СЃСЃРєР°Р¶Рё РёСЃС‚РѕСЂРёСЋ"),
            ChatMessage("assistant", "РџРµСЂРІР°СЏ С„СЂР°Р·Р°."),
            ChatMessage("user", "СЃС‚РѕРї РґР°РІР°Р№ РєРѕСЂРѕС‡Рµ"),
        ])
        self.assertEqual(conversation.history, (
            ChatMessage("user", "СЂР°СЃСЃРєР°Р¶Рё РёСЃС‚РѕСЂРёСЋ"),
            ChatMessage("assistant", "РџРµСЂРІР°СЏ С„СЂР°Р·Р°."),
            ChatMessage("user", "СЃС‚РѕРї РґР°РІР°Р№ РєРѕСЂРѕС‡Рµ"),
            ChatMessage("assistant", "РљРѕСЂРѕС‚РєРѕ."),
        ))
        self.assertEqual(turns.capture_calls, 1)
        self.assertTrue(turns.captured)
        self.assertLess(turns.captured[0].start, turns.captured[-1].start)
        barge_events = events.named("BARGE_IN")
        self.assertEqual(len(barge_events), 1)
        self.assertEqual(barge_events[0]["heard_phrases"], 1)
        self.assertGreaterEqual(float(barge_events[0]["onset_to_detect_ms"]), 0.0)
        self.assertGreaterEqual(float(barge_events[0]["onset_to_stop_ms"]), 0.0)
        self.assertTrue(any(event["state"] == "LISTENING"
                            for event in events.named("STATE")))

    async def test_barge_is_ignored_for_speaker_echo_only(self):
        events = Events()
        config = self.config()
        clock = type("Clock", (), {"monotonic": lambda self: 100.0})()
        conversation = Conversation(
            "Persona", clock, 20, events, session_factory=lambda: "s1",
        )
        conversation.start()
        reference = synth_reference(seconds=1.8)
        mic = make_echo(reference, 1.0, seed=15)
        playback = PlaybackReference()
        playback.start(reference.tobytes(), 0.0)
        canceller = EchoCanceller(playback)
        detector = BargeInDetector()
        output_spoken = []
        stop_calls = []
        release_reply = asyncio.Event()

        class Output:
            async def speak(self, text):
                output_spoken.append(text)
                return True

            async def stop(self):
                stop_calls.append(True)

            async def close(self):
                pass

        class Provider:
            async def stream(self, messages, cancel):
                yield "Р•РґРёРЅСЃС‚РІРµРЅРЅС‹Р№ РѕС‚РІРµС‚. "
                await release_reply.wait()

            async def close(self):
                pass

        class Source:
            def __init__(self):
                self.index = 0

            async def read(self):
                if self.index == 0:
                    self.index += 1
                    return silent_frame(0, time.monotonic())
                if self.index - 1 >= len(mic) // SPEECH_BLOCK:
                    raise EOFError
                start = self.index * SPEECH_BLOCK
                self.index += 1
                if self.index - 1 == len(mic) // SPEECH_BLOCK - 1:
                    release_reply.set()
                shot = mic[start:start + SPEECH_BLOCK].tobytes()
                return Frame(start, start / SPEECH_RATE, shot)

            def discard_pending(self):
                pass

            def close(self):
                pass

        class Turns:
            def __init__(self):
                self.calls = 0

            def feed(self, frame):
                self.calls += 1
                if self.calls == 1:
                    return Turn("question", "РІРѕРїСЂРѕСЃ")
                return None

            def start_capture(self, frames):
                return None

            def reset(self):
                pass

        with contextlib.redirect_stdout(io.StringIO()):
            status = await asyncio.wait_for(run_voice(
                Source(), Output(), Provider(), Turns(), config, "Persona", events,
                conversation=conversation, echo=canceller, barge=detector,
                escape=lambda: False,
            ), 4)
        self.assertEqual(status, 0)
        self.assertEqual(events.named("BARGE_IN"), [])
        self.assertEqual(output_spoken, ["Р•РґРёРЅСЃС‚РІРµРЅРЅС‹Р№ РѕС‚РІРµС‚."])
        self.assertEqual(stop_calls, [])
        self.assertEqual(conversation.history, (
            ChatMessage("user", "РІРѕРїСЂРѕСЃ"),
            ChatMessage("assistant", "Р•РґРёРЅСЃС‚РІРµРЅРЅС‹Р№ РѕС‚РІРµС‚."),
        ))
        self.assertTrue(canceller._ready)

    async def test_repeated_barge_keeps_each_heard_part_and_discards_old_work(self):
        events = Events()
        config = self.config()
        clock = type("Clock", (), {"monotonic": lambda self: 100.0})()
        conversation = Conversation(
            "Persona", clock, 20, events, session_factory=lambda: "s1",
        )
        conversation.start()
        first_spoken = asyncio.Event()
        second_spoken = asyncio.Event()
        output_spoken = []
        stop_calls = []

        class Output:
            async def speak(self, text):
                output_spoken.append(text)
                if text == "РџРµСЂРІР°СЏ С„СЂР°Р·Р°.":
                    first_spoken.set()
                if text == "Р’С‚РѕСЂР°СЏ С„СЂР°Р·Р°.":
                    second_spoken.set()
                return True

            async def stop(self):
                stop_calls.append(True)

            async def close(self):
                pass

        class Provider:
            def __init__(self):
                self.requests = []
                self.cancel_events = []

            async def stream(self, messages, cancel):
                self.requests.append(list(messages))
                self.cancel_events.append(cancel)
                number = len(self.requests)
                if number == 1:
                    yield "РџРµСЂРІР°СЏ С„СЂР°Р·Р°. "
                    while not cancel.is_set():
                        await asyncio.sleep(0.01)
                    return
                if number == 2:
                    yield "Р’С‚РѕСЂР°СЏ С„СЂР°Р·Р°. "
                    while not cancel.is_set():
                        await asyncio.sleep(0.01)
                    return
                yield "Р“РѕС‚РѕРІРѕ."

            async def close(self):
                pass

        provider = Provider()

        class Source:
            def __init__(self):
                self.stage = 0
                self.frames = []

            async def read(self):
                if self.stage == 0:
                    self.stage = 1
                    return silent_frame(0, time.monotonic())
                if not self.frames and self.stage in (1, 2):
                    event = first_spoken if self.stage == 1 else second_spoken
                    await asyncio.wait_for(event.wait(), 2)
                    t = time.monotonic()
                    start = SPEECH_BLOCK * (1 + 14 * (self.stage - 1))
                    self.frames = [
                        voiced_frame(start + index * SPEECH_BLOCK, t)
                        for index in range(12)
                    ]
                    self.frames.append(
                        silent_frame(start + 12 * SPEECH_BLOCK, time.monotonic())
                    )
                    self.stage += 1
                if self.frames:
                    return self.frames.pop(0)
                raise EOFError

            def discard_pending(self):
                pass

            def close(self):
                pass

        class Turns:
            def __init__(self):
                self.started = False
                self.questions = ["СЃС‚РѕРї РґР°РІР°Р№ РєРѕСЂРѕС‡Рµ", "С…РІР°С‚РёС‚"]
                self.capture_calls = 0
                self.after_capture = False

            def feed(self, frame):
                if self.after_capture:
                    self.after_capture = False
                    return Turn("question", self.questions.pop(0))
                if not self.started:
                    self.started = True
                    return Turn("question", "СЂР°СЃСЃРєР°Р¶Рё РёСЃС‚РѕСЂРёСЋ")
                return None

            def start_capture(self, frames):
                self.capture_calls += 1
                self.after_capture = True
                return None

            def reset(self):
                pass

        turns = Turns()
        with contextlib.redirect_stdout(io.StringIO()):
            status = await asyncio.wait_for(run_voice(
                Source(), Output(), provider, turns, config, "Persona", events,
                conversation=conversation, escape=lambda: False,
            ), 4)
        self.assertEqual(status, 0)
        self.assertEqual(output_spoken, ["РџРµСЂРІР°СЏ С„СЂР°Р·Р°.", "Р’С‚РѕСЂР°СЏ С„СЂР°Р·Р°.", "Р“РѕС‚РѕРІРѕ."])
        self.assertEqual(len(stop_calls), 2)
        self.assertEqual(turns.capture_calls, 2)
        self.assertEqual(len(provider.requests), 3)
        self.assertTrue(provider.cancel_events[0].is_set())
        self.assertTrue(provider.cancel_events[1].is_set())
        self.assertEqual(provider.requests[1], [
            ChatMessage("system", "Persona"),
            ChatMessage("user", "СЂР°СЃСЃРєР°Р¶Рё РёСЃС‚РѕСЂРёСЋ"),
            ChatMessage("assistant", "РџРµСЂРІР°СЏ С„СЂР°Р·Р°."),
            ChatMessage("user", "СЃС‚РѕРї РґР°РІР°Р№ РєРѕСЂРѕС‡Рµ"),
        ])
        self.assertEqual(provider.requests[2], [
            ChatMessage("system", "Persona"),
            ChatMessage("user", "СЂР°СЃСЃРєР°Р¶Рё РёСЃС‚РѕСЂРёСЋ"),
            ChatMessage("assistant", "РџРµСЂРІР°СЏ С„СЂР°Р·Р°."),
            ChatMessage("user", "СЃС‚РѕРї РґР°РІР°Р№ РєРѕСЂРѕС‡Рµ"),
            ChatMessage("assistant", "Р’С‚РѕСЂР°СЏ С„СЂР°Р·Р°."),
            ChatMessage("user", "С…РІР°С‚РёС‚"),
        ])
        self.assertEqual(conversation.history, (
            ChatMessage("user", "СЂР°СЃСЃРєР°Р¶Рё РёСЃС‚РѕСЂРёСЋ"),
            ChatMessage("assistant", "РџРµСЂРІР°СЏ С„СЂР°Р·Р°."),
            ChatMessage("user", "СЃС‚РѕРї РґР°РІР°Р№ РєРѕСЂРѕС‡Рµ"),
            ChatMessage("assistant", "Р’С‚РѕСЂР°СЏ С„СЂР°Р·Р°."),
            ChatMessage("user", "С…РІР°С‚РёС‚"),
            ChatMessage("assistant", "Р“РѕС‚РѕРІРѕ."),
        ))
        self.assertEqual(len(events.named("BARGE_IN")), 2)


if __name__ == "__main__":
    unittest.main()

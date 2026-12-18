import asyncio
import contextlib
import http.client
import io
import struct
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from jarvis.audio import Frame, SPEECH_BLOCK, SPEECH_RATE
from jarvis.config import load_config
from jarvis.interfaces import ChatMessage, ReplyUnavailable
from jarvis.music import MusicAction, MusicStatus
from jarvis.output import ERROR_PHRASES
from jarvis.speech import Continuation, Transcript, Wake, WakeDetector, Word
from jarvis.voice import WAKE_REPLIES, Question, Turn, VoiceTurns, music_intent, run_voice

ROOT = Path(__file__).resolve().parents[1]
NAME = Word("джарвис", 150, 517)


def frames(blocks, *, start=0):
    for index, sample in enumerate(blocks):
        offset = start + index * SPEECH_BLOCK
        yield Frame(offset, offset / SPEECH_RATE, struct.pack("<h", sample) * SPEECH_BLOCK)


class Events:
    def __init__(self):
        self.items = []

    def event(self, name, **fields):
        self.items.append((name, fields))

    def named(self, name):
        return [fields for key, fields in self.items if key == name]


class Decoder:
    def __init__(self, feed=None, final=""):
        self.frames = []
        self.script = feed or (lambda _: Transcript())
        self.final = final

    def feed(self, frame):
        self.frames.append(frame)
        return self.script(frame)

    def finish(self):
        return Transcript(self.final, final=True)


class VoiceTests(unittest.TestCase):
    def make_turns(self, *, words=(NAME,), question="", wake_lag=8):
        self.config = load_config(ROOT / "config.example.yaml")
        self.events = Events()
        self.wake = Decoder(lambda frame: Transcript("wake", words, final=True)
                            if frame.end == wake_lag * SPEECH_BLOCK else Transcript())
        self.recognition = Decoder(final=question)
        self.turns = VoiceTurns(
            lambda origin: self.recognition if origin == NAME.end else self.wake,
            self.config, self.events
        )

    def feed(self, blocks):
        return [turn for frame in frames(blocks) if (turn := self.turns.feed(frame))]

    def test_isolated_name_produces_one_greeting_without_question_decoder(self):
        self.make_turns()
        self.assertEqual(self.feed([1200, 1200] + [0] * 30), [Turn("greeting")])
        self.assertEqual(len(self.events.named("WAKE")), 1)
        self.assertEqual(self.events.named("CONTINUATION"), [{"detected": "false"}])
        self.assertEqual(self.recognition.frames, [])

    def test_continuation_replays_exact_suffix_across_split_and_live_frames(self):
        self.make_turns(words=(NAME, Word("почему", 530, 1200)), question="Почему небо голубое?")
        source = list(frames([1500, 1700] + [1800] * 13 + [0] * 50))
        result = [turn for frame in source if (turn := self.turns.feed(frame))]
        self.assertEqual(result, [Turn("question", "почему небо голубое")])
        captured = self.recognition.frames
        self.assertEqual(captured[0].start, NAME.end)
        self.assertTrue(all(a.end == b.start for a, b in zip(captured, captured[1:])))
        self.assertEqual(b"".join(frame.pcm for frame in captured),
                         b"".join(frame.pcm for frame in source)[NAME.end * 2:captured[-1].end * 2])
        self.assertEqual(len(self.events.named("WAKE")), 1)

    def test_energy_detects_continuation_when_partial_has_only_name(self):
        self.make_turns(question="Сколько будет два плюс два?")
        self.assertEqual(self.feed([1800] * 18 + [0] * 50),
                         [Turn("question", "сколько будет два плюс два")])
        self.assertEqual(self.events.named("CONTINUATION"), [{"detected": "true"}])

    def test_music_commands_match_complete_utterances_after_wake(self):
        phrases = {
            "включи музыку": MusicAction.DEFAULT,
            "запусти музыку": MusicAction.DEFAULT,
            "включи, пожалуйста, музыку": MusicAction.DEFAULT,
            "включи песню": MusicAction.DEFAULT,
            "включи мою волну": MusicAction.WAVE,
            "продолжи трек": MusicAction.RESUME,
            "включи избранное": MusicAction.LIKED,
            "моя волна": MusicAction.WAVE,
            "запусти избранное": MusicAction.LIKED,
            "включи следующий трек": MusicAction.NEXT,
            "следующий трек": MusicAction.NEXT,
            "поставь музыку на паузу": MusicAction.PAUSE,
            "выключи музыку": MusicAction.PAUSE,
            "отключи музыку": MusicAction.PAUSE,
            "не выключай музыку": None,
            "пожалуйста, включи песню про дождь": None,
            "что значит «включи музыку»?": None,
            "включи музыку или избранное": None,
            "следующий": MusicAction.NEXT,
            "переключи": MusicAction.NEXT,
            "не включи музыку": None,
            "повтори включи музыку": None,
            "переключи на другую тему": None,
        }
        for text, action in phrases.items():
            with self.subTest(text=text):
                self.make_turns(question=text)
                (turn,) = self.feed([1500] * 16 + [0] * 52)
                self.assertEqual(turn.music_action, action)

    def test_active_dialogue_requires_wake_prefix_and_silence_for_music(self):
        self.make_turns()
        self.wake.script = lambda _: Transcript()
        for text, action, blocks in (
            ("следующий", None, [1500] * 10 + [0] * 52),
            ("джарвис следующий", MusicAction.NEXT, [1500] * 10 + [0] * 52),
            ("джарвис следующий", None, [1500] * 610),
        ):
            with self.subTest(text=text, blocks=len(blocks)):
                self.turns.reset(active=True)
                self.wake.final = text
                (turn,) = self.feed(blocks)
                self.assertEqual(turn.music_action, action)

    def test_music_follow_up_is_scoped_to_the_listening_turn(self):
        self.make_turns()
        self.wake.script = lambda _: Transcript()
        idle = [0] * 25
        speech = [1500] * 10 + [0] * 52
        self.wake.script = lambda frame: Transcript("wake", (NAME,), final=True) \
            if frame.end == 8 * SPEECH_BLOCK else Transcript()
        self.assertEqual(self.feed([1500] * 2 + idle), [Turn("greeting")])
        self.turns.allow_music_follow_up()
        self.wake.final = "включи музыку"
        start = (len(idle) + 2) * SPEECH_BLOCK
        (turn,) = [turn for frame in frames(speech, start=start)
                   if (turn := self.turns.feed(frame))]
        self.assertEqual(turn.music_action, MusicAction.DEFAULT)
        (turn,) = [turn for frame in frames(speech, start=start + len(speech) * SPEECH_BLOCK)
                   if (turn := self.turns.feed(frame))]
        self.assertIsNone(turn.music_action)

    def test_short_music_endpoint_requires_final_intent_and_rechecks_the_tail(self):
        finished_at = 28 * SPEECH_BLOCK

        def final_command(frame):
            if frame.end == finished_at:
                return Transcript("включи музыку", final=True)
            return Transcript()

        for final, expected in (("", MusicAction.DEFAULT), ("в браузере", None)):
            with self.subTest(final=final):
                question = Question(0, lambda _: Decoder(final_command, final), music_intent)
                turn, end = next((result, frame.end) for frame in frames([1500] * 10 + [0] * 55)
                                 if (result := question.feed(frame)))
                self.assertEqual(turn.music_action, expected)
                self.assertEqual(end, 46 * SPEECH_BLOCK)

        decoder = Decoder(lambda _: Transcript("включи музыку"), final="включи музыку")
        question = Question(0, lambda _: decoder, music_intent)
        self.assertFalse(any(question.feed(frame) for frame in frames([1500] * 10 + [0] * 46)))

    def test_continuation_onset_before_gap_can_confirm_after_the_gap(self):
        continuation = Continuation(Wake(0, (), None), 350)
        incoming = list(frames([1200] * 3, start=17 * SPEECH_BLOCK))
        self.assertEqual([continuation.feed(frame) for frame in incoming], [None, None, True])
        late = Continuation(Wake(0, (), None), 350)
        self.assertFalse(late.feed(next(frames([1200], start=18 * SPEECH_BLOCK))))

    def test_split_name_rejected_on_invalid_prefix_and_capture_discontinuity(self):
        self.make_turns(words=(Word("привет", 100, 140), NAME))
        self.assertEqual(self.feed([1300] * 8 + [0] * 50), [])
        self.assertEqual(self.events.named("WAKE"), [])
        detector = WakeDetector(lambda _: self.wake, "джарвис")
        self.assertIsNone(detector.feed(next(frames([1200]))))
        broken = next(frames([1300], start=2 * SPEECH_BLOCK))
        self.assertIsNone(detector.feed(broken))

    def test_partial_name_must_stabilize_before_wake(self):
        decoder = Decoder(lambda _: Transcript("джарвис", (NAME,)))
        detector = WakeDetector(lambda _: decoder, "джарвис")
        events = [wake for frame in frames([1500] * 6) if (wake := detector.feed(frame))]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].end, NAME.end)

    def test_pause_and_decoder_endpoints_remain_inside_one_question(self):
        first = True
        def decode(frame):
            nonlocal first
            if first and frame.start >= 5 * SPEECH_BLOCK:
                first = False
                return Transcript("Что означает", final=True)
            return Transcript("пока")
        decoder = Decoder(decode, "слово пока в этом контексте")
        question = Question(0, lambda _: decoder)
        turn = next(turn for frame in frames([1200] * 10 + [0] * 35 + [1300] * 12 + [0] * 50)
                    if (turn := question.feed(frame)))
        self.assertEqual(turn, Turn("question", "что означает слово пока в этом контексте"))

    def test_full_exit_phrases_and_quoted_word(self):
        for text in ("Всё, спасибо!", "Пока.", "Джарвис, отбой", "отбой"):
            with self.subTest(text=text):
                self.make_turns(words=(NAME, Word("next", 530, 1200)), question=text)
                self.assertEqual(self.feed([1500] * 12 + [0] * 52), [Turn("exit")])
        self.make_turns(question="Что означает «пока»?")
        self.assertEqual(self.feed([1500] * 16 + [0] * 52),
                         [Turn("question", "что означает пока")])

    def test_empty_and_bounded_capture(self):
        question = Question(0, lambda _: Decoder())
        self.assertEqual(next(turn for frame in frames([0] * 50)
                              if (turn := question.feed(frame))), Turn("empty"))
        decoder = Decoder(final="вопрос")
        question = Question(0, lambda _: decoder)
        self.assertEqual(next(turn for frame in frames([1400] * 650)
                              if (turn := question.feed(frame))), Turn("question", "вопрос"))
        self.assertEqual(decoder.frames[-1].end, SPEECH_RATE * 12)

    def test_external_idle_reset_returns_to_wake_state(self):
        self.make_turns()
        self.assertEqual(self.feed([1200, 1200] + [0] * 25), [Turn("greeting")])
        start = 27 * SPEECH_BLOCK
        for frame in frames([0] * 1002, start=start):
            self.assertIsNone(self.turns.feed(frame))
        self.assertTrue(self.turns.active)
        self.turns.reset()
        origin = start + 1002 * SPEECH_BLOCK
        self.wake.script = lambda frame: Transcript(
            "джарвис", (Word("джарвис", origin + 150, origin + 517),), final=True
        ) if frame.end >= origin + 8 * SPEECH_BLOCK else Transcript()
        result = [turn for frame in frames([1200, 1200] + [0] * 25, start=origin)
                  if (turn := self.turns.feed(frame))]
        self.assertEqual(result, [Turn("greeting")])
        self.assertEqual(len(self.events.named("WAKE")), 2)


class OfflineLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_wake_rotates_and_follow_up_uses_question_only(self):
        config = load_config(ROOT / "config.example.yaml")
        events = Events()
        sequence = iter([Turn("greeting")] * 9 + [Turn("question", "почему небо голубое")])
        heard = []
        requests = []
        candidates = []
        choices = iter((*WAKE_REPLIES, WAKE_REPLIES[0]))

        def choose(pool):
            candidates.append(tuple(pool))
            picked = next(choices)
            self.assertIn(picked, pool)
            return picked

        class Source:
            async def read(self):
                item = next(sequence, None)
                if item is None:
                    raise EOFError
                return item

            def close(self):
                pass

            def discard_pending(self):
                pass

        async def speak(text):
            heard.append(text)

        async def stream(messages, cancel):
            requests.append(messages)
            yield "Офлайн."

        async def close():
            pass

        with patch("jarvis.voice.random.choice", side_effect=choose), \
                contextlib.redirect_stdout(io.StringIO()):
            status = await run_voice(
                Source(), SimpleNamespace(speak=speak, close=close),
                SimpleNamespace(stream=stream, close=close),
                SimpleNamespace(feed=lambda turn: turn, reset=lambda: None),
                config, "Persona", events, local_wake=True, escape=lambda: False,
            )

        self.assertEqual(status, 0)
        self.assertEqual(heard, [*WAKE_REPLIES, WAKE_REPLIES[0], "Офлайн."])
        self.assertEqual(candidates[0], WAKE_REPLIES)
        for previous, candidate in zip(WAKE_REPLIES, candidates[1:]):
            self.assertEqual(set(candidate), set(WAKE_REPLIES) - {previous})
        self.assertEqual(requests, [(ChatMessage("system", "Persona"),
                                     ChatMessage("user", "почему небо голубое"))])
        self.assertEqual([item["kind"] for item in events.named("LATENCY")],
                         ["local_greeting"] * 9 + ["question"])

    async def test_music_actions_dispatch_after_acknowledgement_starts(self):
        config = load_config(ROOT / "config.example.yaml")
        events = Events()
        sequence = iter([
            Turn("question", "включи музыку", music_action=MusicAction.DEFAULT),
            Turn("question", "включи избранное", music_action=MusicAction.LIKED),
            Turn("question", "следующий", music_action=MusicAction.NEXT),
            Turn("question", "обычный вопрос"),
            Turn("exit"),
        ])
        calls = []
        prompts = []
        played = []
        order = []

        async def execute(action):
            calls.append(action)
            order.append(("dispatch", action))
            return {
                MusicAction.DEFAULT: MusicStatus.PLAYING,
                MusicAction.LIKED: MusicStatus.UNAVAILABLE,
                MusicAction.NEXT: MusicStatus.UNCONFIRMED,
            }[action]

        class Source:
            async def read(self):
                try:
                    return next(sequence)
                except StopIteration:
                    raise EOFError from None

            def discard_pending(self):
                pass

            def close(self):
                pass

        class Output:
            supports_start_notification = True

            async def speak(self, text, *, on_start=None):
                played.append(text)
                if on_start is not None:
                    order.append(("start", text))
                    on_start()
                    await asyncio.sleep(0)
                    order.append(("drain", text))

            async def close(self):
                pass

        class Provider:
            async def stream(self, messages, cancel):
                prompts.extend(messages)
                yield "Офлайн"

            async def close(self):
                pass

        with contextlib.redirect_stdout(io.StringIO()):
            status = await run_voice(
                Source(), Output(), Provider(),
                SimpleNamespace(feed=lambda turn: turn, reset=lambda: None),
                config, "Persona", events, music_executor=execute, escape=lambda: False,
            )

        self.assertEqual(status, 0)
        self.assertEqual(calls, [MusicAction.DEFAULT, MusicAction.LIKED, MusicAction.NEXT])
        self.assertEqual(prompts, [ChatMessage("system", "Persona"),
                                   ChatMessage("user", "обычный вопрос")])
        self.assertEqual(played, ["Включаю", "Включаю избранное",
                                  ERROR_PHRASES["music_unavailable"], "Переключаю",
                                  ERROR_PHRASES["music_unconfirmed"], "Офлайн"])
        self.assertEqual(order, [
            ("start", "Включаю"), ("dispatch", MusicAction.DEFAULT), ("drain", "Включаю"),
            ("start", "Включаю избранное"), ("dispatch", MusicAction.LIKED),
            ("drain", "Включаю избранное"),
            ("start", "Переключаю"), ("dispatch", MusicAction.NEXT), ("drain", "Переключаю"),
        ])
        self.assertEqual(len(events.named("MUSIC_ACTION")), 3)

    async def test_escape_cancels_local_music_without_dialogue(self):
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def execute(action):
            self.assertEqual(action, MusicAction.NEXT)
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        class Source:
            first = True

            async def read(self):
                if self.first:
                    self.first = False
                    return Turn("question", "следующий", music_action=MusicAction.NEXT)
                if cancelled.is_set():
                    raise EOFError
                return None

            def discard_pending(self):
                pass

            def close(self):
                pass

        async def close():
            pass

        async def speak(text):
            self.assertEqual(text, "Переключаю")

        output = SimpleNamespace(speak=speak, close=close)
        provider = SimpleNamespace(stream=lambda *_: self.fail("Unexpected dialogue"), close=close)
        status = await asyncio.wait_for(run_voice(
            Source(), output, provider,
            SimpleNamespace(feed=lambda turn: turn, reset=lambda: None),
            load_config(ROOT / "config.example.yaml"), "Persona", Events(),
            music_executor=execute, escape=lambda: started.is_set() and not cancelled.is_set(),
        ), timeout=1)
        self.assertEqual(status, 0)
        self.assertTrue(cancelled.is_set())

    async def test_both_wakes_exit_and_no_network_or_ambient_prompts(self):
        config = load_config(ROOT / "config.example.yaml")
        events = Events()
        sequence = iter([None, Turn("greeting"), Turn("exit"), None,
                         Turn("question", "почему небо голубое"), Turn("exit")])
        prompts = []
        played = []
        closed = []

        class Source:
            async def read(self):
                try:
                    return next(sequence)
                except StopIteration:
                    raise EOFError from None

            def discard_pending(self):
                pass

            def close(self):
                closed.append("input")

        class Output:
            async def speak(self, text):
                played.append(text)

            async def close(self):
                closed.append("output")

        class Provider:
            async def stream(self, messages, cancel):
                prompts.append(list(messages))
                yield "Офлайн"

            async def close(self):
                closed.append("provider")

        with patch("jarvis.deepseek.https_chat_stream",
                   side_effect=AssertionError("Unexpected network")), \
                patch.object(http.client.HTTPSConnection, "request",
                             side_effect=AssertionError("Unexpected network")), \
                contextlib.redirect_stdout(io.StringIO()):
            status = await run_voice(Source(), Output(), Provider(),
                                     SimpleNamespace(feed=lambda x: x, reset=lambda: None),
                                     config, "Persona", events)
        self.assertEqual(status, 0)
        self.assertEqual(prompts, [
            [ChatMessage("system", "Persona"),
             ChatMessage("user", "Коротко поприветствуй собеседника.")],
            [ChatMessage("system", "Persona"),
             ChatMessage("user", "почему небо голубое")],
        ])
        self.assertEqual(played, ["Офлайн", "Офлайн"])
        self.assertEqual(closed, ["input", "output", "provider"])
        self.assertEqual(len(events.named("IDLE")), 3)

    async def test_local_error_messages_and_next_wake(self):
        failures = iter(("offline", "quota", "authorization", "timeout", None))
        turns = SimpleNamespace(feed=lambda frame: frame, reset=lambda: None)
        events = Events()
        spoken = []

        class Source:
            left = 5

            async def read(self):
                if not self.left:
                    raise EOFError
                self.left -= 1
                return Turn("greeting")

            def discard_pending(self):
                pass

            def close(self):
                pass

        class Output:
            async def speak(self, text):
                spoken.append(text)

            async def close(self):
                pass

        class Provider:
            async def stream(self, messages, cancel):
                failure = next(failures)
                if failure:
                    raise ReplyUnavailable(failure)
                yield "Офлайн"

            async def close(self):
                pass

        with contextlib.redirect_stdout(io.StringIO()):
            status = await run_voice(Source(), Output(), Provider(), turns,
                                     load_config(ROOT / "config.example.yaml"), "Persona", events)
        self.assertEqual(status, 0)
        self.assertEqual([event["code"] for event in events.named("ERROR")],
                         ["offline", "quota", "authorization", "timeout"])
        self.assertEqual(spoken, [ERROR_PHRASES[event["code"]] for event in events.named("ERROR")]
                         + ["Офлайн"])

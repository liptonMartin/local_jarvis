import asyncio
import contextlib
import io
import json
import shutil
import struct
import unittest
import uuid
from pathlib import Path

from jarvis.audio import Frame, SPEECH_BLOCK
from jarvis.config import ConfigError, load_config
from jarvis.conversation import Conversation, DialogueTranscript, GREETING_PROMPT
from jarvis.interfaces import ChatMessage, ReplyUnavailable
from jarvis.keyboard import EscapeKey
from jarvis.output import ERROR_PHRASES
from jarvis.voice import Turn, run_voice

ROOT = Path(__file__).resolve().parents[1]


def workspace_tempdir(test):
    directory = ROOT / ".jarvis-local" / f"test-s7-{uuid.uuid4().hex}"
    directory.mkdir(parents=True)
    test.addCleanup(shutil.rmtree, directory, ignore_errors=True)
    return directory


class FakeClock:
    def __init__(self, now=0.0):
        self.now = now

    def monotonic(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Events:
    def __init__(self):
        self.items = []

    def event(self, name, **fields):
        self.items.append((name, fields))

    def named(self, name):
        return [fields for key, fields in self.items if key == name]


def silent_frame():
    return Frame(0, 0.0, bytes(SPEECH_BLOCK * 2))


def voiced_frame():
    return Frame(0, 0.0, struct.pack("<h", 1500) * SPEECH_BLOCK)


class ScriptedSource:
    def __init__(self, items, clock):
        self.items = list(items)
        self.clock = clock
        self.discarded = 0
        self.closed = False

    async def read(self):
        if not self.items:
            raise EOFError
        delta, frame = self.items.pop(0)
        self.clock.advance(delta)
        return frame

    def discard_pending(self):
        self.discarded += 1

    def close(self):
        self.closed = True


class ScriptedProvider:
    def __init__(self, responses, clock=None, advance_seconds=0.0):
        self.responses = list(responses)
        self.clock = clock
        self.advance_seconds = advance_seconds
        self.requests = []
        self.closed = False

    async def stream(self, messages, cancel):
        self.requests.append(list(messages))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        if self.clock is not None and self.advance_seconds:
            self.clock.advance(self.advance_seconds)
        yield response

    async def close(self):
        self.closed = True


class HangingProvider:
    def __init__(self):
        self.requests = []
        self.closed = False

    async def stream(self, messages, cancel):
        self.requests.append(list(messages))
        await asyncio.Event().wait()
        yield ""

    async def close(self):
        self.closed = True


class ScriptedTurns:
    def __init__(self, script):
        self.script = list(script)
        self.reset_calls = 0
        self.feeds = 0

    def feed(self, frame):
        self.feeds += 1
        if self.script:
            return self.script.pop(0)
        return None

    def reset(self):
        self.reset_calls += 1


class Output:
    def __init__(self):
        self.spoken = []
        self.closed = False

    async def speak(self, text):
        self.spoken.append(text)

    async def close(self):
        self.closed = True


class ConversationTests(unittest.TestCase):
    def make_conversation(self, *, idle_seconds=20, transcript=None,
                          sessions=("s1", "s2", "s3", "s4")):
        ids = iter(sessions)
        self.clock = FakeClock()
        self.events = Events()
        conversation = Conversation(
            "Persona", self.clock, idle_seconds, self.events,
            transcript=transcript, session_factory=lambda: next(ids),
        )
        conversation.start()
        return conversation

    def test_history_and_state_transitions_keep_only_the_active_session(self):
        conversation = self.make_conversation()
        self.assertEqual(conversation.state, "IDLE")
        greeting = conversation.begin_request("greeting", GREETING_PROMPT)
        self.assertEqual(greeting.messages, (
            ChatMessage("system", "Persona"),
            ChatMessage("user", GREETING_PROMPT),
        ))
        self.assertEqual(greeting.session_id, "s1")
        self.assertTrue(conversation.first_phrase(greeting))
        self.assertEqual(conversation.state, "SPEAKING")
        self.assertTrue(conversation.finish_turn(greeting, "Привет!"))
        self.assertEqual(conversation.state, "LISTENING")
        follow_up = conversation.begin_request("question", "Как дела?")
        self.assertEqual(follow_up.messages, (
            ChatMessage("system", "Persona"),
            ChatMessage("user", GREETING_PROMPT),
            ChatMessage("assistant", "Привет!"),
            ChatMessage("user", "Как дела?"),
        ))
        self.assertEqual(follow_up.session_id, "s1")
        conversation.finish_turn(follow_up, "Хорошо.")
        conversation.reset_session("voice_exit")
        self.assertEqual(conversation.state, "IDLE")
        self.assertIsNone(conversation.session_id)
        self.assertEqual(conversation.history, ())
        immediate = conversation.begin_request("question", "Новый вопрос")
        self.assertEqual(immediate.session_id, "s2")
        self.assertEqual(immediate.messages, (
            ChatMessage("system", "Persona"),
            ChatMessage("user", "Новый вопрос"),
        ))
        states = [event["state"] for event in self.events.named("STATE")]
        self.assertEqual(states[:8], [
            "IDLE", "WAKE", "REQUESTING", "SPEAKING",
            "LISTENING", "REQUESTING", "LISTENING", "IDLE",
        ])

    def test_timer_races_pause_and_long_playback(self):
        conversation = self.make_conversation()
        request = conversation.begin_request("question", "Первый вопрос")
        self.clock.now = 50.0
        conversation.finish_turn(request, "Первый ответ")
        self.clock.now = 69.9
        self.assertFalse(conversation.check_idle())
        self.assertEqual(conversation.state, "LISTENING")
        self.clock.now = 70.0
        self.assertTrue(conversation.check_idle())
        self.assertEqual(conversation.state, "IDLE")
        self.assertIsNone(conversation.session_id)

        second = conversation.begin_request("question", "Второй вопрос")
        conversation.finish_turn(second, "Второй ответ")
        self.clock.now += 19.9
        self.assertFalse(conversation.check_idle())
        conversation.pause_idle()
        self.clock.now += 30.0
        self.assertFalse(conversation.check_idle())
        conversation.resume_idle()
        self.clock.now += 19.9
        self.assertFalse(conversation.check_idle())
        self.clock.now += 0.1
        self.assertTrue(conversation.check_idle())
        self.assertEqual([event["reason"] for event in self.events.named("STATE")
                          if event.get("reason") == "silence"], ["silence", "silence"])

    def test_stale_events_are_ignored_and_new_session_has_no_old_context(self):
        conversation = self.make_conversation()
        request = conversation.begin_request("question", "Старый вопрос")
        conversation.finish_turn(request, "Старый ответ")
        old_session = conversation.session_id
        conversation.reset_session("escape")
        self.assertEqual(conversation.state, "IDLE")
        self.assertFalse(conversation.first_phrase(request))
        self.assertFalse(conversation.finish_turn(request, "Поздний ответ"))
        self.assertFalse(conversation.fail_request(request))
        self.assertEqual(conversation.history, ())
        fresh = conversation.begin_request("question", "Новый вопрос")
        self.assertNotEqual(fresh.session_id, old_session)
        self.assertEqual(fresh.messages, (
            ChatMessage("system", "Persona"),
            ChatMessage("user", "Новый вопрос"),
        ))

    def test_transcript_is_opt_in_and_not_used_as_memory(self):
        directory = workspace_tempdir(self) / "dialogue"
        transcript = DialogueTranscript(directory)
        conversation = self.make_conversation(transcript=transcript)
        greeting = conversation.begin_request("greeting", GREETING_PROMPT)
        conversation.finish_turn(greeting, "Привет!")
        question = conversation.begin_request("question", "Как дела?")
        conversation.finish_turn(question, "Хорошо.")
        conversation.reset_session("voice_exit")
        fresh = conversation.begin_request("question", "Новый вопрос")
        conversation.finish_turn(fresh, "Новый ответ.")
        self.assertEqual(fresh.messages, (
            ChatMessage("system", "Persona"),
            ChatMessage("user", "Новый вопрос"),
        ))
        files = sorted(directory.glob("*.jsonl"))
        self.assertEqual([path.name for path in files],
                         ["session-s1.jsonl", "session-s2.jsonl"])
        first = [json.loads(line) for line in files[0].read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(item["role"], item["text"]) for item in first], [
            ("assistant", "Привет!"),
            ("user", "Как дела?"),
            ("assistant", "Хорошо."),
        ])
        second = [json.loads(line) for line in files[1].read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(item["role"], item["text"]) for item in second], [
            ("user", "Новый вопрос"),
            ("assistant", "Новый ответ."),
        ])
        self.assertFalse(any(path.suffix in {".wav", ".pcm"} for path in directory.iterdir()))

        reloaded = Conversation(
            "Persona", FakeClock(), 20, Events(),
            transcript=transcript, session_factory=lambda: "s9",
        )
        reloaded.start()
        request = reloaded.begin_request("question", "Другой вопрос")
        self.assertEqual(request.messages, (
            ChatMessage("system", "Persona"),
            ChatMessage("user", "Другой вопрос"),
        ))

    def test_transcript_config_is_default_off_and_validated(self):
        self.assertFalse(load_config(ROOT / "config.example.yaml").debug_transcripts)
        payload = json.loads((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
        payload["conversation"]["debug_transcripts"] = True
        directory = workspace_tempdir(self)
        path = directory / "config.yaml"
        path.write_text(json.dumps(payload), encoding="utf-8")
        self.assertTrue(load_config(path).debug_transcripts)
        payload["conversation"]["debug_transcripts"] = "yes"
        path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(ConfigError, "debug_transcripts"):
            load_config(path)

    def test_escape_key_adapter_uses_injected_poll(self):
        self.assertTrue(EscapeKey(lambda: True).pressed())
        self.assertFalse(EscapeKey(lambda: False).pressed())


class VoiceConversationTests(unittest.IsolatedAsyncioTestCase):
    def make_runtime(self, conversation=None, escape=None):
        self.clock = FakeClock()
        self.events = Events()
        config = load_config(ROOT / "config.example.yaml")
        if conversation is None:
            conversation = Conversation(
                "Persona", self.clock, config.idle_seconds, self.events,
                session_factory=lambda: "session",
            )
            conversation.start()
        self.conversation = conversation
        self.output = Output()
        self.provider = ScriptedProvider(["Ответ."], self.clock)
        self.source = ScriptedSource([(0, silent_frame())], self.clock)
        self.turns = ScriptedTurns([])
        self.config = config
        self.escape = escape or (lambda: False)
        return config, conversation

    async def run_turn(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return await run_voice(
                self.source, self.output, self.provider, self.turns,
                self.config, "Persona", self.events,
                conversation=self.conversation, escape=self.escape,
            )

    async def test_new_speech_at_19_9_keeps_the_session_and_adds_context(self):
        self.clock = FakeClock()
        self.events = Events()
        conversation = Conversation(
            "Persona", self.clock, 20, self.events,
            session_factory=lambda: "session",
        )
        conversation.start()
        config = load_config(ROOT / "config.example.yaml")
        self.conversation = conversation
        self.output = Output()
        self.provider = ScriptedProvider(["Привет!", "Продолжаем."], self.clock)
        self.source = ScriptedSource([
            (0, silent_frame()),
            (10, silent_frame()),
            (9.9, voiced_frame()),
        ], self.clock)
        self.turns = ScriptedTurns([
            Turn("greeting"),
            Turn("question", "продолжение"),
        ])
        self.config = config
        self.escape = lambda: False
        status = await self.run_turn()
        self.assertEqual(status, 0)
        self.assertEqual(self.output.spoken, ["Привет!", "Продолжаем."])
        self.assertEqual(self.provider.requests, [
            [ChatMessage("system", "Persona"), ChatMessage("user", GREETING_PROMPT)],
            [ChatMessage("system", "Persona"),
             ChatMessage("user", GREETING_PROMPT),
             ChatMessage("assistant", "Привет!"),
             ChatMessage("user", "продолжение")],
        ])
        self.assertEqual(conversation.session_id, "session")
        self.assertEqual(conversation.state, "LISTENING")
        self.assertEqual(self.turns.reset_calls, 0)

    async def test_timer_expiry_at_20_0_resets_the_session(self):
        config, conversation = self.make_runtime()
        self.provider = ScriptedProvider(["Привет!"], self.clock)
        self.source = ScriptedSource([
            (0, silent_frame()),
            (10, silent_frame()),
            (9.9, silent_frame()),
            (0.1, silent_frame()),
        ], self.clock)
        self.turns = ScriptedTurns([Turn("greeting")])
        status = await self.run_turn()
        self.assertEqual(status, 0)
        self.assertTrue(any(event.get("reason") == "silence"
                            for event in self.events.named("IDLE")))
        self.assertEqual(conversation.state, "IDLE")
        self.assertIsNone(conversation.session_id)
        self.assertEqual(conversation.history, ())
        self.assertGreaterEqual(self.turns.reset_calls, 1)

    async def test_long_playback_starts_the_timer_after_reply(self):
        config, conversation = self.make_runtime()
        self.provider = ScriptedProvider(["Длинный ответ."], self.clock,
                                         advance_seconds=50)
        self.source = ScriptedSource([
            (0, silent_frame()),
            (69.9 - 50, silent_frame()),
            (0.1, silent_frame()),
        ], self.clock)
        self.turns = ScriptedTurns([Turn("greeting")])
        status = await self.run_turn()
        self.assertEqual(status, 0)
        self.assertTrue(any(event.get("reason") == "silence"
                            for event in self.events.named("IDLE")))
        self.assertEqual(conversation.state, "IDLE")
        self.assertIsNone(conversation.session_id)

    async def test_escape_cancels_turn_clears_history_and_returns_to_idle(self):
        config, conversation = self.make_runtime()
        self.provider = HangingProvider()
        # Full-duplex capture keeps delivering frames while the reply is pending.
        self.source = ScriptedSource(
            [(0, silent_frame()), (0, silent_frame()), (0, silent_frame())],
            self.clock,
        )
        self.turns = ScriptedTurns([Turn("greeting")])
        calls = 0

        def escape():
            nonlocal calls
            calls += 1
            return calls == 4

        self.escape = escape
        status = await asyncio.wait_for(self.run_turn(), 2)
        self.assertEqual(status, 0)
        self.assertEqual(self.output.spoken, [])
        self.assertEqual(conversation.state, "IDLE")
        self.assertIsNone(conversation.session_id)
        self.assertEqual(conversation.history, ())
        self.assertTrue(any(event.get("reason") == "escape"
                            for event in self.events.named("IDLE")))
        self.assertEqual(len(self.provider.requests), 1)

    async def test_reply_error_resets_session_and_next_wake_recovers(self):
        config, conversation = self.make_runtime()
        self.provider = ScriptedProvider(
            [ReplyUnavailable("offline"), "Готово."], self.clock
        )
        self.source = ScriptedSource([
            (0, silent_frame()),
            (1, silent_frame()),
        ], self.clock)
        self.turns = ScriptedTurns([
            Turn("greeting"),
            Turn("question", "Новый вопрос"),
        ])
        status = await self.run_turn()
        self.assertEqual(status, 0)
        self.assertEqual(self.output.spoken,
                         [ERROR_PHRASES["offline"], "Готово."])
        self.assertEqual(self.provider.requests, [
            [ChatMessage("system", "Persona"),
             ChatMessage("user", GREETING_PROMPT)],
            [ChatMessage("system", "Persona"),
             ChatMessage("user", "Новый вопрос")],
        ])
        self.assertEqual(conversation.state, "LISTENING")
        self.assertEqual(conversation.history, (
            ChatMessage("user", "Новый вопрос"),
            ChatMessage("assistant", "Готово."),
        ))

    async def test_voice_exit_starts_a_fresh_session_without_old_context(self):
        config, conversation = self.make_runtime()
        self.provider = ScriptedProvider(["Первый ответ.", "Второй ответ."], self.clock)
        self.source = ScriptedSource([
            (0, silent_frame()),
            (1, silent_frame()),
            (1, silent_frame()),
        ], self.clock)
        self.turns = ScriptedTurns([
            Turn("question", "Первый вопрос"),
            Turn("exit"),
            Turn("question", "Второй вопрос"),
        ])
        status = await self.run_turn()
        self.assertEqual(status, 0)
        self.assertEqual(self.provider.requests, [
            [ChatMessage("system", "Persona"),
             ChatMessage("user", "Первый вопрос")],
            [ChatMessage("system", "Persona"),
             ChatMessage("user", "Второй вопрос")],
        ])
        self.assertEqual(self.provider.requests[0][1].content, "Первый вопрос")
        self.assertTrue(any(event.get("reason") == "voice_exit"
                            for event in self.events.named("IDLE")))
        self.assertEqual(conversation.state, "LISTENING")

    async def test_empty_utterance_resets_without_a_provider_call(self):
        config, conversation = self.make_runtime()
        self.provider = ScriptedProvider(["Первый ответ.", "Новый ответ."], self.clock)
        self.source = ScriptedSource([
            (0, silent_frame()),
            (1, silent_frame()),
            (1, silent_frame()),
        ], self.clock)
        self.turns = ScriptedTurns([
            Turn("question", "Первый вопрос"),
            Turn("empty"),
            Turn("question", "Новый вопрос"),
        ])
        status = await self.run_turn()
        self.assertEqual(status, 0)
        self.assertEqual(self.provider.requests, [
            [ChatMessage("system", "Persona"),
             ChatMessage("user", "Первый вопрос")],
            [ChatMessage("system", "Persona"),
             ChatMessage("user", "Новый вопрос")],
        ])
        self.assertTrue(any(event.get("reason") == "empty"
                            for event in self.events.named("IDLE")))
        self.assertEqual(conversation.history, (
            ChatMessage("user", "Новый вопрос"),
            ChatMessage("assistant", "Новый ответ."),
        ))

    async def test_debug_transcript_is_written_only_when_injected(self):
        directory = workspace_tempdir(self) / "dialogue"
        self.clock = FakeClock()
        self.events = Events()
        conversation = Conversation(
            "Persona", self.clock, 20, self.events,
            transcript=DialogueTranscript(directory),
            session_factory=lambda: "session",
        )
        conversation.start()
        config = load_config(ROOT / "config.example.yaml")
        self.conversation = conversation
        self.output = Output()
        self.provider = ScriptedProvider(["Ответ."], self.clock)
        self.source = ScriptedSource([(0, silent_frame())], self.clock)
        self.turns = ScriptedTurns([Turn("question", "Вопрос")])
        self.config = config
        self.escape = lambda: False
        status = await self.run_turn()
        self.assertEqual(status, 0)
        files = list(directory.glob("*.jsonl"))
        self.assertEqual(len(files), 1)
        records = [json.loads(line) for line in
                   files[0].read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(item["role"], item["text"]) for item in records], [
            ("user", "Вопрос"),
            ("assistant", "Ответ."),
        ])


if __name__ == "__main__":
    unittest.main()

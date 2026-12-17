import asyncio
import contextlib
import http.client
import io
import json
import os
import shutil
import socket
import threading
import time
import unittest
import uuid
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from email.message import Message
from pathlib import Path
from typing import get_args
from unittest.mock import patch

from jarvis import cli
from jarvis.config import ConfigError, load_config
from jarvis.deepseek import API_HOST, API_PATH, Deadlines, DeepSeekProvider
from jarvis.interfaces import ChatMessage, ErrorCode, ReplyUnavailable
from jarvis.keystore import (
    CredentialError,
    load_key,
    read_hidden_key,
    save_key,
    store_key_interactive,
)
from jarvis.output import ERROR_PHRASES

ROOT = Path(__file__).resolve().parents[1]
SYSTEM = ChatMessage("system", "Ты Джарвис. Отвечай кратко.")
USER = ChatMessage("user", "Привет")
MESSAGES = [SYSTEM, USER]
FIXTURE_KEY = "sk-fixture-key-not-real"


def workspace_tempdir(test):
    directory = ROOT / ".jarvis-local" / f"test-s6-{uuid.uuid4().hex}"
    directory.mkdir(parents=True)
    test.addCleanup(shutil.rmtree, directory, ignore_errors=True)
    return directory


class FakeResponse:
    def __init__(self, body=b"", *, status=200,
                 content_type="text/event-stream"):
        self._stream = io.BytesIO(body)
        self.status = status
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        self.closed = False

    def readline(self, limit=-1):
        return self._stream.readline(limit)

    def read(self, limit=-1):
        return self._stream.read(limit)

    def close(self):
        self.closed = True


class BlockingResponse:
    """Return a fixed SSE prefix, then block like an open network stream."""

    def __init__(self, prefix=b""):
        self._stream = io.BytesIO(prefix)
        self.status = 200
        self.headers = Message()
        self.headers["Content-Type"] = "text/event-stream"
        self._closed = threading.Event()
        self.closed = False

    def readline(self, limit=-1):
        line = self._stream.readline(limit)
        if line:
            return line
        while not self._closed.is_set():
            self._closed.wait(0.01)
        return b""

    def read(self, limit=-1):
        return b""

    def close(self):
        self.closed = True
        self._closed.set()


def sse(payload):
    return b"data: " + json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n\n"


def delta_event(content=None, *, finish=None, usage=None, reasoning=None,
                tool_calls=None):
    delta = {}
    if content is not None:
        delta["content"] = content
    if reasoning is not None:
        delta["reasoning_content"] = reasoning
    if tool_calls is not None:
        delta["tool_calls"] = tool_calls
    payload = {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    if usage is not None:
        payload["usage"] = usage
    return sse(payload)


DONE = b"data: [DONE]\n\n"


def recording_transport(response, records):
    @contextmanager
    def transport(host, path, body, headers, timeout, handle):
        records.append({
            "host": host,
            "path": path,
            "body": json.loads(body.decode("utf-8")),
            "headers": dict(headers),
            "timeout": timeout,
        })
        handle.set_closer(response.close)
        try:
            yield response
        finally:
            response.close()
    return transport


def sequence_transport(responses, records):
    pending = list(responses)

    def transport(host, path, body, headers, timeout, handle):
        response = pending.pop(0)
        records.append({
            "host": host,
            "path": path,
            "body": json.loads(body.decode("utf-8")),
            "headers": dict(headers),
            "timeout": timeout,
        })
        handle.set_closer(response.close)

        @contextmanager
        def opened():
            try:
                yield response
            finally:
                response.close()

        return opened()

    return transport


async def collect(provider, messages=MESSAGES, cancel=None):
    cancel = cancel or asyncio.Event()
    chunks = []
    async for chunk in provider.stream(messages, cancel):
        chunks.append(chunk)
    return chunks


async def collect_until_error(provider, messages=MESSAGES):
    chunks = []
    try:
        async for chunk in provider.stream(messages, asyncio.Event()):
            chunks.append(chunk)
    except ReplyUnavailable as error:
        return chunks, error
    raise AssertionError("The provider did not raise ReplyUnavailable")


class RequestContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_chat_completions_request_contract(self):
        records = []
        usage = []
        body = delta_event("Привет") + delta_event(
            "!", finish="stop",
            usage={"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6,
                   "secret": "not-forwarded"},
        ) + DONE
        response = FakeResponse(body)
        provider = DeepSeekProvider(
            FIXTURE_KEY,
            transport=recording_transport(response, records),
            on_usage=usage.append,
        )
        chunks = await collect(provider)
        self.assertEqual(chunks, ["Привет", "!"])
        self.assertEqual(len(records), 1)
        request = records[0]
        self.assertEqual(request["host"], API_HOST)
        self.assertEqual(request["path"], API_PATH)
        self.assertEqual(request["headers"]["Authorization"], f"Bearer {FIXTURE_KEY}")
        self.assertEqual(request["headers"]["Content-Type"], "application/json")
        self.assertEqual(request["headers"]["Accept"], "text/event-stream")
        self.assertEqual(set(request["body"]), {"model", "messages", "stream", "thinking"})
        self.assertEqual(request["body"]["model"], "deepseek-flash")
        self.assertIs(request["body"]["stream"], True)
        self.assertEqual(request["body"]["thinking"], {"type": "disabled"})
        self.assertEqual(request["body"]["messages"], [
            {"role": "system", "content": SYSTEM.content},
            {"role": "user", "content": USER.content},
        ])
        self.assertNotIn("tools", request["body"])
        self.assertEqual(usage, [{"prompt_tokens": 4, "completion_tokens": 2,
                                  "total_tokens": 6}])

    async def test_history_is_active_only_and_requests_are_stateless(self):
        records = []
        first = [SYSTEM, ChatMessage("user", "Первый вопрос")]
        second = [SYSTEM, ChatMessage("assistant", "Первый ответ"),
                  ChatMessage("user", "Второй вопрос")]
        responses = [
            FakeResponse(delta_event("Ответ") + DONE),
            FakeResponse(delta_event("Ответ") + DONE),
        ]
        provider = DeepSeekProvider(
            FIXTURE_KEY, transport=sequence_transport(responses, records)
        )
        self.assertEqual(await collect(provider, first), ["Ответ"])
        self.assertEqual(await collect(provider, second), ["Ответ"])
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["body"]["messages"], [
            {"role": "system", "content": SYSTEM.content},
            {"role": "user", "content": "Первый вопрос"},
        ])
        self.assertEqual(records[1]["body"]["messages"], [
            {"role": "system", "content": SYSTEM.content},
            {"role": "assistant", "content": "Первый ответ"},
            {"role": "user", "content": "Второй вопрос"},
        ])
        self.assertNotIn("Первый вопрос", json.dumps(records[1]["body"], ensure_ascii=False))

    async def test_provider_key_is_not_replaced_by_environment(self):
        records = []
        response = FakeResponse(delta_event("Ок") + DONE)
        provider = DeepSeekProvider(
            "sk-provider-only",
            transport=recording_transport(response, records),
        )
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-environment"}):
            self.assertEqual(await collect(provider), ["Ок"])
        self.assertEqual(records[0]["headers"]["Authorization"], "Bearer sk-provider-only")

    async def test_invalid_messages_are_local_request_errors_without_network(self):
        def forbidden(*args, **kwargs):
            raise AssertionError("Network was reached for an invalid request")

        provider = DeepSeekProvider(FIXTURE_KEY, transport=forbidden)
        cases = [
            "строка вместо истории",
            [SYSTEM],
            [USER],
            [USER, ChatMessage("system", "Поздняя система")],
            [ChatMessage("tool", "строковый инструмент")],
            [USER, ChatMessage("user", "   ")],
        ]
        for messages in cases:
            with self.subTest(messages=messages):
                with self.assertRaises(ReplyUnavailable) as raised:
                    await collect(provider, messages)
                self.assertEqual(raised.exception.code, "request")

    def test_empty_key_and_invalid_settings_are_rejected(self):
        for key in ("", "   ", "sk with space"):
            with self.subTest(key=key):
                with self.assertRaises(ReplyUnavailable) as raised:
                    DeepSeekProvider(key)
                self.assertEqual(raised.exception.code, "credentials")
                if key:
                    self.assertNotIn(key, str(raised.exception))
        with self.assertRaises(ValueError):
            DeepSeekProvider(FIXTURE_KEY, model="other")
        with self.assertRaises(ValueError):
            DeepSeekProvider(FIXTURE_KEY, thinking="auto")

    async def test_thinking_enabled_is_sent_only_when_configured(self):
        records = []
        response = FakeResponse(
            delta_event("Ответ", reasoning="Скрытое рассуждение") + DONE
        )
        provider = DeepSeekProvider(
            FIXTURE_KEY, thinking="enabled",
            transport=recording_transport(response, records),
        )
        self.assertEqual(await collect(provider), ["Ответ"])
        self.assertEqual(records[0]["body"]["thinking"], {"type": "enabled"})


class SSEContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_comments_reasoning_and_extra_fields_are_ignored(self):
        records = []
        usage = []
        body = (
            b": keep-alive\n\n"
            b"event: message\nid: 1\nretry: 1000\n"
            + delta_event("Раз", reasoning="скрытое рассуждение")
            + delta_event(" два", finish="stop",
                          usage={"prompt_tokens": 3, "completion_tokens": 2,
                                 "total_tokens": 5, "unexpected": "x"})
            + DONE
        )
        provider = DeepSeekProvider(
            FIXTURE_KEY,
            transport=recording_transport(FakeResponse(body), records),
            on_usage=usage.append,
        )
        self.assertEqual(await collect(provider), ["Раз", " два"])
        self.assertEqual(usage, [{"prompt_tokens": 3, "completion_tokens": 2,
                                  "total_tokens": 5}])

    async def test_missing_done_after_text_is_offline(self):
        provider = DeepSeekProvider(
            FIXTURE_KEY,
            transport=recording_transport(
                FakeResponse(delta_event("Часть")), []
            ),
        )
        chunks, error = await collect_until_error(provider)
        self.assertEqual(chunks, ["Часть"])
        self.assertEqual(error.code, "offline")

    async def test_abnormal_finish_and_tool_call_delta_are_typed(self):
        cases = [
            (delta_event("Часть", finish="length") + DONE, ["Часть"], "server"),
            (delta_event("Часть", finish="tool_calls") + DONE, ["Часть"], "protocol"),
            (delta_event("Часть", tool_calls=[{"id": "fixture"}]) + DONE,
             [], "protocol"),
        ]
        for body, expected, code in cases:
            with self.subTest(code=code, expected=expected):
                provider = DeepSeekProvider(
                    FIXTURE_KEY,
                    transport=recording_transport(FakeResponse(body), []),
                )
                chunks, error = await collect_until_error(provider)
                self.assertEqual(chunks, expected)
                self.assertEqual(error.code, code)

    async def test_malformed_streams_and_json_success_are_protocol(self):
        cases = [
            (FakeResponse(b"data: not-json\n\n"), "protocol"),
            (FakeResponse(b"<html>fixture</html>"), "protocol"),
            (FakeResponse(b'{"error": {"message": "fixture"}}', content_type="application/json"),
             "protocol"),
            (FakeResponse(DONE), "protocol"),
        ]
        for response, code in cases:
            with self.subTest(code=code, content_type=response.headers["Content-Type"]):
                provider = DeepSeekProvider(
                    FIXTURE_KEY, transport=recording_transport(response, [])
                )
                chunks, error = await collect_until_error(provider)
                self.assertEqual(chunks, [])
                self.assertEqual(error.code, code)
                self.assertNotIn(FIXTURE_KEY, str(error))

    async def test_http_errors_are_typed_and_sanitized(self):
        cases = [
            (400, "request"),
            (401, "authorization"),
            (402, "balance"),
            (408, "timeout"),
            (429, "rate_limit"),
            (500, "server"),
            (503, "server"),
        ]
        for status, code in cases:
            with self.subTest(status=status):
                records = []
                response = FakeResponse(
                    b'{"error": {"message": "fixture"}}',
                    status=status, content_type="application/json",
                )
                provider = DeepSeekProvider(
                    FIXTURE_KEY, transport=recording_transport(response, records)
                )
                chunks, error = await collect_until_error(provider)
                self.assertEqual(chunks, [])
                self.assertEqual(error.code, code)
                self.assertEqual(error.status, status)
                self.assertNotIn(FIXTURE_KEY, str(error))
                self.assertEqual(len(records), 1)

    async def test_transport_timeout_and_disconnect_are_typed(self):
        cases = [
            (socket.timeout(FIXTURE_KEY), "timeout"),
            (http.client.RemoteDisconnected(FIXTURE_KEY), "offline"),
            (OSError(FIXTURE_KEY), "offline"),
        ]
        for fault, code in cases:
            def failing(*args, **kwargs):
                raise fault

            with self.subTest(code=code):
                provider = DeepSeekProvider(FIXTURE_KEY, transport=failing)
                chunks, error = await collect_until_error(provider)
                self.assertEqual(chunks, [])
                self.assertEqual(error.code, code)
                self.assertNotIn(FIXTURE_KEY, str(error))

    async def test_cancel_before_start_sends_no_request(self):
        def forbidden(*args, **kwargs):
            raise AssertionError("Network was reached after cancellation")

        cancel = asyncio.Event()
        cancel.set()
        provider = DeepSeekProvider(FIXTURE_KEY, transport=forbidden)
        self.assertEqual(await collect(provider, cancel=cancel), [])

    async def test_cancel_mid_stream_closes_request(self):
        cancel = asyncio.Event()
        response = BlockingResponse(delta_event("Первая"))
        records = []
        provider = DeepSeekProvider(
            FIXTURE_KEY, transport=recording_transport(response, records)
        )

        async def consume():
            chunks = []
            async for chunk in provider.stream(MESSAGES, cancel):
                chunks.append(chunk)
                cancel.set()
            return chunks

        chunks = await asyncio.wait_for(consume(), 2)
        self.assertEqual(chunks, ["Первая"])
        self.assertTrue(response.closed)

    async def test_response_and_stream_deadlines_are_typed(self):
        response = BlockingResponse()
        records = []

        def delayed_transport(host, path, body, headers, timeout, handle):
            records.append({"timeout": timeout})
            time.sleep(0.1)
            handle.set_closer(response.close)

            @contextmanager
            def opened():
                try:
                    yield response
                finally:
                    response.close()

            return opened()

        provider = DeepSeekProvider(
            FIXTURE_KEY,
            deadlines=Deadlines(response_seconds=0.02, stream_seconds=0.5),
            transport=delayed_transport,
        )
        with self.assertRaises(ReplyUnavailable) as raised:
            await asyncio.wait_for(collect(provider), 2)
        self.assertEqual(raised.exception.code, "timeout")
        self.assertTrue(records)

        stream_response = BlockingResponse()
        provider = DeepSeekProvider(
            FIXTURE_KEY,
            deadlines=Deadlines(response_seconds=0.5, stream_seconds=0.05),
            transport=recording_transport(stream_response, []),
        )
        with self.assertRaises(ReplyUnavailable) as raised:
            await asyncio.wait_for(collect(provider), 2)
        self.assertEqual(raised.exception.code, "timeout")
        self.assertTrue(stream_response.closed)

    def test_deadlines_must_be_positive(self):
        with self.assertRaises(ValueError):
            Deadlines(response_seconds=0, stream_seconds=1)
        with self.assertRaises(ValueError):
            Deadlines(response_seconds=1, stream_seconds=0)


@unittest.skipUnless(os.name == "nt", "requires Windows DPAPI")
class KeyStorageTests(unittest.TestCase):
    def setUp(self):
        self.directory = workspace_tempdir(self)
        self.path = self.directory / "deepseek.key"

    def test_dpapi_roundtrip_and_no_plaintext_on_disk(self):
        save_key(FIXTURE_KEY, self.path)
        raw = self.path.read_bytes()
        self.assertNotIn(FIXTURE_KEY.encode("utf-8"), raw)
        self.assertEqual(load_key(self.path, environ={}), FIXTURE_KEY)
        self.assertTrue(any(raw))

    def test_environment_is_only_a_fallback_and_stored_key_wins(self):
        self.assertEqual(
            load_key(self.path, environ={"DEEPSEEK_API_KEY": "sk-environment"}),
            "sk-environment",
        )
        save_key(FIXTURE_KEY, self.path)
        self.assertEqual(
            load_key(self.path, environ={"DEEPSEEK_API_KEY": "sk-environment"}),
            FIXTURE_KEY,
        )

    def test_missing_corrupt_and_empty_files_are_secret_free(self):
        with self.assertRaises(CredentialError) as missing:
            load_key(self.path, environ={})
        self.assertIn("--set-deepseek-key", str(missing.exception))

        self.path.write_bytes(b"")
        with self.assertRaises(CredentialError) as empty:
            load_key(self.path, environ={})
        self.assertNotIn(FIXTURE_KEY, str(empty.exception))

        self.path.write_bytes(b"fixture-corrupt")
        with self.assertRaises(CredentialError) as corrupt:
            load_key(self.path, environ={})
        self.assertNotIn("fixture-corrupt", str(corrupt.exception))

    def test_hidden_input_and_interactive_store(self):
        prompts = []

        def hidden(prompt):
            prompts.append(prompt)
            return f"  {FIXTURE_KEY}  "

        with contextlib.redirect_stdout(io.StringIO()) as output:
            saved = store_key_interactive(self.path, reader=hidden)
        self.assertEqual(saved, self.path)
        self.assertEqual(load_key(self.path, environ={}), FIXTURE_KEY)
        self.assertNotIn(FIXTURE_KEY, output.getvalue())
        self.assertEqual(len(prompts), 1)
        self.assertIn("скрыт", prompts[0])

        with patch("jarvis.keystore.getpass.getpass", return_value=FIXTURE_KEY) as getpass:
            read_hidden_key()
        getpass.assert_called_once()

    def test_empty_or_spaced_keys_are_rejected_before_writing(self):
        for key in ("", "   ", "sk with space"):
            with self.subTest(key=key):
                with self.assertRaises(CredentialError):
                    save_key(key, self.path)
        self.assertFalse(self.path.exists())


class ConfigAndCliTests(unittest.IsolatedAsyncioTestCase):
    def test_example_defaults_and_deepseek_settings(self):
        config = load_config(ROOT / "config.example.yaml")
        self.assertEqual(config.provider, "fake")
        self.assertEqual(config.model, "deepseek-flash")
        self.assertEqual(config.thinking, "disabled")
        payload = json.loads((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
        payload["provider"] = "deepseek"
        payload["deepseek"] = {"model": "deepseek-v4-pro", "thinking": "enabled"}
        directory = workspace_tempdir(self)
        path = directory / "config.yaml"
        path.write_text(json.dumps(payload), encoding="utf-8")
        config = load_config(path)
        self.assertEqual(config.provider, "deepseek")
        self.assertEqual(config.model, "deepseek-v4-pro")
        self.assertEqual(config.thinking, "enabled")

        payload["deepseek"]["thinking"] = "sometimes"
        path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(ConfigError, "thinking"):
            load_config(path)

    def test_error_phrases_cover_every_typed_code(self):
        for code in get_args(ErrorCode):
            with self.subTest(code=code):
                self.assertIn(code, ERROR_PHRASES)
                self.assertTrue(ERROR_PHRASES[code])

    def test_set_key_cli_uses_hidden_input_and_dpapi(self):
        directory = workspace_tempdir(self)
        path = directory / "deepseek.key"
        with patch.object(cli, "KEY_PATH", path), \
                patch("jarvis.keystore.getpass.getpass", return_value=FIXTURE_KEY), \
                redirect_stdout(io.StringIO()) as output:
            with self.assertRaises(SystemExit) as raised:
                cli.main(["--set-deepseek-key"])
        self.assertEqual(raised.exception.code, 0)
        self.assertTrue(path.exists())
        self.assertNotIn(FIXTURE_KEY, output.getvalue())
        self.assertEqual(load_key(path, environ={}), FIXTURE_KEY)

    async def test_paid_provider_is_disabled_before_network_or_devices(self):
        directory = workspace_tempdir(self)
        payload = json.loads((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
        payload["provider"] = "deepseek"
        (directory / "persona.ru.txt").write_text("Ты Джарвис.", encoding="utf-8")
        path = directory / "config.yaml"
        path.write_text(json.dumps(payload), encoding="utf-8")
        missing = directory / "absent.key"
        with patch.object(cli, "KEY_PATH", missing), \
                patch.dict(os.environ, {}, clear=True), \
                patch("jarvis.deepseek.https_chat_stream",
                      side_effect=AssertionError("Unexpected network")), \
                redirect_stderr(io.StringIO()) as error:
            status = await cli.run(path, voice=False)
        self.assertEqual(status, 2)
        self.assertIn("Платный DeepSeek отключён", error.getvalue())

    async def test_live_greeting_refuses_fake_provider_before_devices(self):
        with redirect_stderr(io.StringIO()) as error:
            status = await cli.run(ROOT / "config.example.yaml", live_greeting=True)
        self.assertEqual(status, 2)
        self.assertIn("provider: chatgpt", error.getvalue())


if __name__ == "__main__":
    unittest.main()

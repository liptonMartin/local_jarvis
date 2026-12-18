"""Verify the plan request contract and the CLI's billing gate offline."""

import asyncio
import io
import json
import unittest
from contextlib import contextmanager, redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from jarvis import cli
from jarvis.chatgpt import ChatGPTPlanProvider
from jarvis.interfaces import ChatMessage, ReplyUnavailable


MESSAGES = [
    ChatMessage("system", "Отвечай кратко по-русски."),
    ChatMessage("user", "Сколько будет два плюс два?"),
]
DELTA = {"type": "response.output_text.delta", "delta": "Четыре."}
COMPLETE = {"type": "response.completed", "response": {"usage": {"total_tokens": 12}}}


class ChatGPTPlanTests(unittest.IsolatedAsyncioTestCase):
    def provider(self, *events, status=200):
        self.calls = []
        self.usage = []
        wire = b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in events)

        @contextmanager
        def transport(host, path, body, headers, timeout, handle):
            self.calls.append((host, path, json.loads(body), headers["Authorization"]))
            with io.BytesIO(wire) as response:
                response.status = status
                yield response

        return ChatGPTPlanProvider("gpt-6-luna", transport=transport,
                                   token_loader=lambda: "fixture-token",
                                   on_usage=self.usage.append)

    async def test_stateless_responses_request(self):
        provider = self.provider(DELTA, COMPLETE)
        history = [*MESSAGES, ChatMessage("assistant", "Четыре."), ChatMessage("user", "Повтори.")]
        self.assertEqual([part async for part in provider.stream(history, asyncio.Event())],
                         ["Четыре."])
        self.assertEqual(self.calls, [("api.openai.com", "/v1/responses", {
            "model": "gpt-6-luna",
            "instructions": MESSAGES[0].content,
            "input": [{"role": item.role, "content": item.content} for item in history[1:]],
            "store": False,
            "stream": True,
        }, "Bearer fixture-token")])
        self.assertEqual(self.usage, [{"total_tokens": 12}])

    async def test_truncated_response_and_plan_limit_fail_without_retry(self):
        cases = (
            ({"status": 401}, "plan_authorization"),
            ({"status": 403}, "plan_authorization"),
            ({"status": 402}, "plan_limit"),
            ({"status": 429}, "plan_limit"),
            ({}, "offline"),
        )
        for provider_args, code in cases:
            with self.subTest(code=code):
                provider = self.provider(DELTA, **provider_args)
                with self.assertRaisesRegex(ReplyUnavailable, code):
                    async for _ in provider.stream(MESSAGES, asyncio.Event()):
                        pass
                self.assertEqual(len(self.calls), 1)

    async def test_cli_requires_confirmation_before_building_a_live_provider(self):
        with patch.object(cli, "ChatGPTPlanProvider", side_effect=AssertionError("unexpected provider")), \
                redirect_stderr(io.StringIO()) as stderr:
            status = await cli.run(Path("config.chatgpt.example.yaml"), voice=True)
        self.assertEqual(status, 2)
        self.assertIn("--confirm-plan-only", stderr.getvalue())

    def test_confirmed_provider_uses_explicit_jarvis_profile_directory(self):
        config = SimpleNamespace(provider="chatgpt", model="gpt-6-luna")
        profile = Path("fixture-jarvis-state")
        with patch.object(cli, "plan_access_token", return_value="fixture-token") as load_token:
            provider = cli.build_provider(
                config, None, confirm_plan_only=True, plan_state_dir=profile)
            self.assertEqual(provider._authorization(), "fixture-token")
        load_token.assert_called_once_with(state_dir=profile)

    def test_confirmed_config_selects_only_chatgpt(self):
        config = SimpleNamespace(provider="chatgpt", model="gpt-6-luna")
        self.assertIsInstance(cli.build_provider(config, None, confirm_plan_only=True),
                              ChatGPTPlanProvider)

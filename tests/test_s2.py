import asyncio
import json
import os
import shutil
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

from jarvis.config import ConfigError, load_config
from jarvis.fakes import FakeTextStream
from jarvis.interfaces import Cancellation


ROOT = Path(__file__).resolve().parents[1]


def workspace_tempdir(test):
    directory = ROOT / ".jarvis-local" / f"test-s2-{uuid.uuid4().hex}"
    directory.mkdir(parents=True)
    test.addCleanup(shutil.rmtree, directory, ignore_errors=True)
    return directory


class ConfigTests(unittest.TestCase):
    def test_example_config_loads(self):
        config = load_config(ROOT / "config.example.yaml")
        self.assertEqual(config.provider, "fake")
        self.assertEqual(config.recognizer, "vosk")
        self.assertEqual(config.voice, "ru_RU-denis-medium")
        self.assertEqual(config.continuation_gap_ms, 350)

    def test_rejects_live_provider(self):
        payload = json.loads((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
        payload["provider"] = "chatgpt_plan"
        directory = workspace_tempdir(self)
        path = directory / "config.yaml"
        path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(ConfigError, "provider: fake или deepseek"):
            load_config(path)

    def test_rejects_unsupported_model(self):
        payload = json.loads((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
        payload["deepseek"]["model"] = "not-in-catalog"
        directory = workspace_tempdir(self)
        path = directory / "config.yaml"
        path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(ConfigError, "не поддерживается"):
            load_config(path)

    def test_rejects_invalid_settings(self):
        payload = json.loads((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
        payload["speech"]["continuation_gap_ms"] = -1
        directory = workspace_tempdir(self)
        path = directory / "config.yaml"
        path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(ConfigError, "continuation_gap_ms"):
            load_config(path)


class FakeProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_stream_and_cancellation(self):
        provider = FakeTextStream()
        cancellation = Cancellation.create()
        chunks = [chunk async for chunk in provider.stream("тест", cancellation.event)]
        self.assertIn("автономном режиме", "".join(chunks))
        cancellation.cancel()
        chunks = [chunk async for chunk in provider.stream("не продолжать", cancellation.event)]
        self.assertEqual(chunks, [])


class CliSmokeTests(unittest.TestCase):
    def test_piped_session_exits_cleanly_without_network_or_devices(self):
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(ROOT / "src")
        environment["PYTHONUTF8"] = "1"
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "jarvis.cli"],
            input="Привет\nвыход\n",
            text=True,
            encoding="utf-8",
            capture_output=True,
            cwd=ROOT,
            env=environment,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("автономном режиме", result.stdout)
        self.assertIn("[SHUTDOWN] devices=none provider=fake", result.stdout)


if __name__ == "__main__":
    unittest.main()

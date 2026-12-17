"""Configuration loading and validation for the terminal skeleton."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path


class ConfigError(ValueError):
    """Raised when configuration is missing or invalid."""


@dataclass(frozen=True)
class AppConfig:
    provider: str
    model: str
    recognizer: str
    voice: str
    language: str
    wake_word: str
    continuation_gap_ms: int
    idle_seconds: int
    persona_file: str
    show_dialogue: bool
    thinking: str
    debug_transcripts: bool


SUPPORTED_MODELS = {"deepseek-flash", "deepseek-v4-pro"}
SUPPORTED_PROVIDERS = {"fake", "deepseek", "chatgpt"}
CHATGPT_PLAN_MODEL = "gpt-6-luna"
THINKING_MODES = {"disabled", "enabled"}


def load_config(path: Path | None = None) -> AppConfig:
    """Load JSON-compatible YAML without a third-party parser dependency."""
    config_path = path or Path(os.environ.get("JARVIS_CONFIG", "config.example.yaml"))
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"Не удалось прочитать конфигурацию: {config_path}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Ожидается JSON-совместимый YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("Корень конфигурации должен быть объектом")

    provider = raw.get("provider")
    if provider not in SUPPORTED_PROVIDERS:
        raise ConfigError("Разрешены provider: fake или deepseek, либо chatgpt")
    thinking = "disabled"
    if provider == "chatgpt":
        chatgpt = raw.get("chatgpt")
        if not isinstance(chatgpt, dict) or chatgpt.get("model") != CHATGPT_PLAN_MODEL:
            raise ConfigError(f"Для ChatGPT требуется chatgpt.model: {CHATGPT_PLAN_MODEL}")
        model = CHATGPT_PLAN_MODEL
    else:
        deepseek = raw.get("deepseek")
        if not isinstance(deepseek, dict):
            raise ConfigError("Требуется раздел deepseek")
        model = deepseek.get("model")
        if not isinstance(model, str) or model not in SUPPORTED_MODELS:
            raise ConfigError("Модель DeepSeek не поддерживается")
        thinking = deepseek.get("thinking", "disabled")
        if not isinstance(thinking, str) or thinking not in THINKING_MODES:
            raise ConfigError("deepseek.thinking должен быть disabled или enabled")
    speech = raw.get("speech")
    conversation = raw.get("conversation")
    terminal = raw.get("terminal")
    if not all(isinstance(x, dict) for x in (speech, conversation, terminal)):
        raise ConfigError("Требуются разделы speech, conversation и terminal")
    gap = speech.get("continuation_gap_ms")
    idle = conversation.get("idle_seconds")
    if not isinstance(gap, int) or isinstance(gap, bool) or not 0 <= gap <= 5000:
        raise ConfigError("speech.continuation_gap_ms должен быть целым числом от 0 до 5000")
    if not isinstance(idle, int) or isinstance(idle, bool) or not 1 <= idle <= 3600:
        raise ConfigError("conversation.idle_seconds должен быть целым числом от 1 до 3600")
    if speech.get("recognizer") != "vosk":
        raise ConfigError("Для локального речевого пути S1 проверен кандидат vosk")
    if speech.get("voice") != "ru_RU-denis-medium":
        raise ConfigError("Для локального речевого пути S1 проверен голос ru_RU-denis-medium")
    wake = speech.get("wake_word")
    if speech.get("language") != "ru" or not isinstance(wake, str) or wake.strip().casefold() != "джарвис":
        raise ConfigError("Требуются speech.language: ru и speech.wake_word: Джарвис")
    if not isinstance(terminal.get("show_dialogue"), bool):
        raise ConfigError("terminal.show_dialogue должен быть логическим значением")
    debug_transcripts = conversation.get("debug_transcripts", False)
    if not isinstance(debug_transcripts, bool):
        raise ConfigError("conversation.debug_transcripts должен быть логическим значением")
    persona = conversation.get("persona_file")
    if not isinstance(persona, str) or not persona.strip():
        raise ConfigError("conversation.persona_file должен быть непустым путём")
    return AppConfig(provider, model, "vosk", "ru_RU-denis-medium", "ru",
                     speech["wake_word"], gap, idle, persona,
                     terminal["show_dialogue"], thinking, debug_transcripts)

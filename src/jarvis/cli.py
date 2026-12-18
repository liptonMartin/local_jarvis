"""Terminal entry points for offline text and local voice."""

from __future__ import annotations

import argparse
import asyncio
import sys
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from datetime import datetime
from functools import partial
from pathlib import Path
from tempfile import NamedTemporaryFile

from .config import ConfigError, load_config
from .chatgpt import ChatGPTPlanProvider, plan_access_token
from .fakes import FakeSpeechInput, FakeSpeechOutput, FakeTextStream
from .interfaces import Cancellation, ChatMessage, ConsoleTelemetry, ReplyUnavailable
from .keystore import CredentialError, store_key_interactive
from .metrics import TurnTiming
from .output import ERROR_PHRASES

KEY_PATH = Path(".jarvis-local/deepseek.key")
DIALOGUE_LOG_DIR = Path(".jarvis-local/dialogue")


class LoggedConsole:
    """Mirror console output to the opt-in text log without redirecting input."""

    def __init__(self, console, log):
        self.console = console
        self.log = log

    def write(self, text: str) -> int:
        written = self.console.write(text)
        self.log.write(text)
        return written

    def flush(self) -> None:
        self.console.flush()
        self.log.flush()


def build_provider(config, telemetry, *, confirm_plan_only: bool = False, plan_state_dir: Path | None = None):
    if config.provider == "fake":
        return FakeTextStream()
    if config.provider == "deepseek":
        raise ConfigError("Платный DeepSeek отключён. Используй config.chatgpt.example.yaml.")
    if not confirm_plan_only:
        raise ConfigError(
            "Проверь в ChatGPT Settings → Usage, что платные кредиты отключены "
            "и баланс нулевой, затем запусти с --confirm-plan-only."
        )

    def on_usage(usage: dict[str, int]) -> None:
        telemetry.event("USAGE", **usage)

    token_loader = partial(plan_access_token, state_dir=plan_state_dir)
    return ChatGPTPlanProvider(config.model, on_usage=on_usage, token_loader=token_loader)


async def run(config_path: Path | None = None, *, voice: bool = False,
              live_greeting: bool = False,
              speech_cache: Path = Path(".jarvis-local/speech"),
              input_device: int | None = None,
              output_device: int | None = None,
              input_name: str | None = None,
              output_name: str | None = None,
              confirm_plan_only: bool = False,
              plan_state_dir: Path | None = None) -> int:
    try:
        config = load_config(config_path)
        persona_path = (config_path.parent if config_path else Path.cwd()) / config.persona_file
        persona = persona_path.read_text(encoding="utf-8").strip()
        if not persona:
            raise ConfigError("Файл персоны пуст")
    except (ConfigError, OSError) as exc:
        print(f"Ошибка конфигурации: {exc}", file=sys.stderr)
        return 2

    telemetry = ConsoleTelemetry()
    try:
        provider = build_provider(
            config, telemetry, confirm_plan_only=confirm_plan_only, plan_state_dir=plan_state_dir,
        )
    except ConfigError as exc:
        print(f"Ошибка конфигурации: {exc}", file=sys.stderr)
        return 2
    try:
        if voice:
            return await run_voice_preview(
                config, persona, speech_cache, provider, telemetry,
                input_device=input_device, output_device=output_device,
                input_name=input_name, output_name=output_name,
                music_receipt_dir=plan_state_dir / "music" / "receipts" if plan_state_dir else None,
            )
        if live_greeting:
            return await run_live_greeting(
                config, persona, speech_cache, provider, telemetry,
                output_device=output_device,
                output_name=output_name,
            )

        if config.provider == "fake":
            print("Local Jarvis · S2 · автономный режим (fake)")
            print("Сеть и аудиоустройства не используются. Ctrl+C — выход.")
        else:
            print(f"Local Jarvis · подписка ChatGPT · модель {config.model}")
        telemetry.event("STARTING", provider=config.provider, model=config.model)
        telemetry.event("IDLE", recognizer=config.recognizer, voice=config.voice)
        input_adapter = FakeSpeechInput()
        output_adapter = FakeSpeechOutput()
        try:
            while True:
                try:
                    prompt = (await input_adapter.listen()).strip()
                except EOFError:
                    print("Ввод завершён.")
                    break
                if not prompt:
                    continue
                if prompt.casefold() in {"выход", "отбой", "exit", "quit"}:
                    print("Сеанс завершён.")
                    break
                if config.show_dialogue:
                    print(f"Вы: {prompt}")
                telemetry.event("REQUESTING")
                cancel = Cancellation.create()
                messages = [
                    ChatMessage("system", persona),
                    ChatMessage("user", prompt),
                ]
                answer_parts: list[str] = []
                try:
                    async for chunk in provider.stream(messages, cancel.event):
                        answer_parts.append(chunk)
                except ReplyUnavailable as error:
                    telemetry.event("ERROR", code=error.code)
                    print(ERROR_PHRASES.get(error.code, ERROR_PHRASES["request"]),
                          file=sys.stderr)
                    telemetry.event("IDLE", reason="reply_error")
                    continue
                finally:
                    cancel.cancel()
                answer = "".join(answer_parts).strip()
                if config.show_dialogue:
                    print(f"Джарвис: {answer}")
                await output_adapter.speak(answer)
                telemetry.event("IDLE")
        except KeyboardInterrupt:
            print("\nОстановка по Ctrl+C.")
        finally:
            await input_adapter.close()
            await output_adapter.close()
            telemetry.event("SHUTDOWN", devices="none", provider=config.provider)
        return 0
    finally:
        await provider.close()


async def run_live_greeting(config, persona: str, cache: Path, provider, telemetry,
                            *, output_device: int | None = None,
                            output_name: str | None = None) -> int:
    if config.provider != "chatgpt":
        print("Для живого приветствия нужен provider: chatgpt.", file=sys.stderr)
        return 2
    from .audio import AudioUnavailable, resolve_wasapi_device
    from .interfaces import ChatMessage, Cancellation, ReplyUnavailable
    from .output import ERROR_PHRASES, LocalSpeechOutput, PiperSynthesizer, WasapiPlayer
    from .streaming import stream_answer
    from .voice import say

    telemetry.event("STARTING", mode="live_greeting", provider=config.provider)
    print("Живое приветствие: откроются динамики по умолчанию, прозвучит короткая фраза.")
    try:
        import sounddevice as sd

        if output_name is not None:
            output_device = resolve_wasapi_device(
                sd, "output", index=output_device, name=output_name
            )
        synthesizer = PiperSynthesizer(cache / f"{config.voice}.onnx")
        output = LocalSpeechOutput(
            synthesizer, WasapiPlayer(sd, telemetry, device=output_device)
        )
    except Exception:
        telemetry.event("ERROR", code="speech_setup")
        print("Проверь локальные зависимости и файл голоса Piper.", file=sys.stderr)
        return 2
    cancel = Cancellation.create()
    timeline = TurnTiming(kind="live_greeting")
    messages = [
        ChatMessage("system", persona),
        ChatMessage("user", "Коротко поприветствуй собеседника."),
    ]

    async def speak_phrase(text: str) -> None:
        await say(output, text, telemetry, timeline=timeline)

    try:
        await stream_answer(
            provider, messages, cancel.event, speak_phrase,
            telemetry, show_dialogue=config.show_dialogue,
            timeline=timeline,
        )
    except ReplyUnavailable as error:
        cancel.cancel()
        telemetry.event("ERROR", code=error.code)
        timeline.emit(telemetry, error=error.code)
        print(ERROR_PHRASES.get(error.code, ERROR_PHRASES["request"]), file=sys.stderr)
        return 1
    except (AudioUnavailable, ValueError):
        cancel.cancel()
        telemetry.event("ERROR", code="output")
        timeline.emit(telemetry, error="output")
        print("Динамики недоступны или не удалось воспроизвести фразу.", file=sys.stderr)
        return 1
    else:
        timeline.emit(telemetry)
    finally:
        cancel.cancel()
        try:
            await output.close()
        finally:
            telemetry.event("SHUTDOWN", mode="live_greeting", provider=config.provider)
    return 0


async def run_voice_preview(config, persona: str, cache: Path, provider, telemetry,
                            *, input_device: int | None = None,
                            output_device: int | None = None,
                            input_name: str | None = None,
                            output_name: str | None = None,
                            music_receipt_dir: Path | None = None) -> int:
    from .audio import AudioUnavailable, WasapiInput, resolve_wasapi_device
    from .duplex import BargeInDetector, EchoCanceller, PlaybackReference
    from .output import ERROR_PHRASES, LocalSpeechOutput, PiperSynthesizer, WasapiPlayer
    from .music import execute_music
    from .speech import VoskModel
    from .voice import MUSIC_ACKNOWLEDGEMENTS, WAKE_REPLIES, VoiceTurns, run_voice, say

    telemetry.event("STARTING", mode="voice", provider=config.provider)
    try:
        import sounddevice as sd

        model = VoskModel(cache / "vosk-model-small-ru-0.22", config.wake_word)
        synthesizer = PiperSynthesizer(cache / f"{config.voice}.onnx")
        local_phrases = (*WAKE_REPLIES, *MUSIC_ACKNOWLEDGEMENTS.values())
        prepared = {text: synthesizer.render(text) for text in local_phrases}
        if not all(prepared.values()):
            raise ValueError("Empty local reply")
        if input_name is not None:
            input_device = resolve_wasapi_device(
                sd, "input", index=input_device, name=input_name
            )
        if output_name is not None:
            output_device = resolve_wasapi_device(
                sd, "output", index=output_device, name=output_name
            )
        source = WasapiInput(sd, device=input_device)
    except Exception:
        telemetry.event("ERROR", code="speech_setup")
        print("Проверь локальные зависимости и файлы моделей Vosk и Piper.", file=sys.stderr)
        return 2
    reference = PlaybackReference()
    output = LocalSpeechOutput(
        synthesizer, WasapiPlayer(
            sd, telemetry, reference=reference, device=output_device, keep_open=True
        ), prepared=prepared,
    )
    echo = EchoCanceller(reference)
    barge = BargeInDetector()
    try:
        await output.prepare()
        source.open()
    except AudioUnavailable:
        try:
            telemetry.event("ERROR", code="input")
            print(ERROR_PHRASES["input"])
            await say(output, ERROR_PHRASES["input"], telemetry)
        finally:
            await output.close()
            telemetry.event("SHUTDOWN", mode="voice", provider=config.provider)
        return 1
    if config.provider == "fake":
        print("Local Jarvis · локальная речь · автономный режим (fake). Ctrl+C — выход.")
    else:
        print(f"Local Jarvis · локальная речь · подписка ChatGPT · {config.model}. Ctrl+C — выход.")
    turns = VoiceTurns(model.decoder, config, telemetry,
                       wake_decoder_factory=model.wake_decoder)
    music_executor = None
    if config.provider == "chatgpt" and sys.platform == "win32":
        music_executor = partial(
            execute_music, receipt_dir=music_receipt_dir,
            report=lambda code: telemetry.event("MUSIC_EXECUTOR", code=code),
        )
    return await run_voice(
        source, output, provider, turns, config, persona, telemetry,
        echo=echo, barge=barge, local_wake=True,
        music_executor=music_executor,
    )


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="jarvis")
    parser.add_argument("--config", type=Path, default=None, help="Path to JSON-compatible YAML config")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--voice", action="store_true", help="Open local WASAPI microphone and speakers")
    mode.add_argument("--live-greeting", action="store_true",
                      help="Speak one live generated greeting through WASAPI output (no microphone)")
    parser.add_argument("--set-deepseek-key", action="store_true",
                        help="Read the DeepSeek API key with hidden input and store it with Windows DPAPI")
    parser.add_argument("--speech-cache", type=Path, default=Path(".jarvis-local/speech"),
                        help="Directory containing installed local voice models")
    parser.add_argument("--plan-state-dir", type=Path,
                        help="Reuse the Local Jarvis DPAPI profile from this directory")
    parser.add_argument("--confirm-plan-only", action="store_true",
                        help="Confirm that ChatGPT paid credits are disabled and the balance is zero")
    parser.add_argument("--session-log", action="store_true",
                        help="Save console dialogue and diagnostics under .jarvis-local/dialogue")
    parser.add_argument("--session-log-dir", type=Path, default=DIALOGUE_LOG_DIR,
                        help="Directory for the opt-in local text log")
    parser.add_argument("--input-device", type=int, default=None,
                        help="WASAPI input index; default is the system default input")
    parser.add_argument("--output-device", type=int, default=None,
                        help="WASAPI output index; default is the system default output")
    parser.add_argument("--input-name", default=None,
                        help="Case-insensitive substring of a WASAPI input device name")
    parser.add_argument("--output-name", default=None,
                        help="Case-insensitive substring of a WASAPI output device name")
    args = parser.parse_args(argv)
    if args.session_log and args.set_deepseek_key:
        parser.error("--session-log cannot be combined with --set-deepseek-key")
    if args.set_deepseek_key:
        try:
            path = store_key_interactive(KEY_PATH)
        except (KeyboardInterrupt, EOFError):
            print("Ввод ключа отменён.")
            raise SystemExit(1) from None
        except (CredentialError, OSError) as exc:
            print(f"Не удалось сохранить ключ DeepSeek: {exc}", file=sys.stderr)
            raise SystemExit(2) from None
        print(f"Ключ DeepSeek сохранён в {path}. Ввод был скрыт.")
        raise SystemExit(0)
    with ExitStack() as stack:
        if args.session_log:
            try:
                args.session_log_dir.mkdir(parents=True, exist_ok=True)
                started = datetime.now().astimezone()
                log = stack.enter_context(NamedTemporaryFile(
                    mode="w", encoding="utf-8", buffering=1, delete=False,
                    dir=args.session_log_dir, prefix=started.strftime("jarvis-%Y%m%d-%H%M%S-"),
                    suffix=".log",
                ))
            except OSError:
                print("Не удалось открыть локальный журнал Jarvis.", file=sys.stderr)
                raise SystemExit(2) from None
            stack.enter_context(redirect_stdout(LoggedConsole(sys.stdout, log)))
            stack.enter_context(redirect_stderr(LoggedConsole(sys.stderr, log)))
            log_path = args.session_log_dir / Path(log.name).name
            print(f"Локальный журнал: {log_path}", flush=True)
            print(f"Запуск: {started.isoformat(timespec='seconds')}", flush=True)
        try:
            code = asyncio.run(run(
                args.config, voice=args.voice, live_greeting=args.live_greeting,
                speech_cache=args.speech_cache,
                input_device=args.input_device, output_device=args.output_device,
                input_name=args.input_name, output_name=args.output_name,
                confirm_plan_only=args.confirm_plan_only, plan_state_dir=args.plan_state_dir,
            ))
        except KeyboardInterrupt:
            code = 0
    raise SystemExit(code)


if __name__ == "__main__":
    main()

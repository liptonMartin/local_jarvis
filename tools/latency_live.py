"""Intentional live latency and acceptance checks through the local voice loop.

The default run waits for one wake and plays one reply on the selected WASAPI
devices. Acceptance modes exercise fixed prompts or local stories. The Escape
check uses a local story and speakers with no microphone. The tool prints
sanitized events and metrics. Run after explaining the devices, phrase and
duration and obtaining explicit owner consent (D45). Pass --live to proceed.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from dataclasses import replace
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace

from jarvis.audio import FRAME_MS, Frame, SPEECH_BLOCK, WasapiInput, resolve_wasapi_device
from jarvis.cli import build_provider
from jarvis.config import ConfigError, load_config
from jarvis.conversation import GREETING_PROMPT
from jarvis.duplex import BargeInDetector, EchoCanceller, PlaybackReference
from jarvis.music import MusicAction, MusicStatus
from jarvis.output import ERROR_PHRASES, LocalSpeechOutput, PiperSynthesizer, WasapiPlayer
from jarvis.speech import MIN_VOICE_THRESHOLD, VoskModel, frame_rms, normalize
from jarvis.voice import MUSIC_ACKNOWLEDGEMENTS, WAKE_REPLIES, Turn, VoiceTurns, run_voice

PRINTED = {
    "WAKE", "ENDPOINT", "REQUEST", "FIRST_DELTA", "FIRST_PHRASE",
    "PLAYBACK_PREWARM", "PLAYBACK_START", "PLAYBACK_DRAIN", "LATENCY", "ERROR",
    "USAGE", "SHUTDOWN", "IDLE", "INPUT_GAP", "CONTINUATION", "BARGE_IN", "PLAYBACK_STOP",
    "MUSIC_ACTION",
}
STORY = (
    "На крыльце стоял синий зонт.",
    "В дальнем окне медленно качался красный фонарь, освещая пустой двор, мокрую "
    "дорожку вдоль кирпичной стены и старую скамейку под раскидистым клёном у ворот.",
    "В конверте лежало письмо, которое никто не решался открыть до утра.",
)
ESCAPE_PHRASE = "В дальнем окне медленно качался красный фонарь, освещая весь пустой двор."
REHEARSALS = {"m4", "m5-standalone", "m5-playback", "m5-escape"}
COMMAND_CUES = {
    "m4": (1, "Стоп, давай короче"),
    "m5-playback": (0, "Джарвис, отбой"),
}


class Telemetry:
    def __init__(self, scenario: str | None = None):
        self.items: list[tuple[str, dict]] = []
        self.command_cue = COMMAND_CUES.get(scenario)

    def event(self, name: str, **fields: object) -> None:
        self.items.append((name, fields))
        if name in PRINTED:
            details = " ".join(f"{key}={value}" for key, value in fields.items())
            print(f"[{name}]" + (f" {details}" if details else ""), flush=True)
        if name == "PLAYBACK_START" and self.command_cue is not None:
            prior_drains, command = self.command_cue
            if len(self.named("PLAYBACK_DRAIN")) == prior_drains:
                self.items.append(("SPEAK_CUE", {"dac_monotonic": fields["dac_monotonic"]}))
                print(f"\n>>> ГОВОРИТЕ СЕЙЧАС   «{command}» <<<\n", flush=True)
                self.command_cue = None

    def named(self, name: str) -> list[dict]:
        return [fields for key, fields in self.items if key == name]

    def first_endpoint_after(self, marker: str) -> str | None:
        events = iter(self.items)
        if any(name == marker for name, _ in events):
            return next((fields.get("kind") for name, fields in events
                         if name == "ENDPOINT"), None)
        return None

    def stopped_audible_phrase(self, *, reason: str) -> bool:
        """Require a stop inside an undrained phrase of the interrupted turn."""
        dac_at = None
        stopped = False
        interrupted = False
        for name, fields in self.items:
            if name == "PLAYBACK_START":
                dac_at = float(fields["dac_monotonic"])
                stopped = interrupted = False
            elif name == "PLAYBACK_DRAIN":
                dac_at = None
            elif name == "PLAYBACK_STOP" and dac_at is not None:
                stopped = float(fields["stop_monotonic"]) > dac_at
            elif name == "LATENCY" and fields.get("reason") == reason:
                interrupted = fields["interrupted"]
            if dac_at is not None and stopped and interrupted:
                return True
        return False

    def question_drained(self) -> bool:
        return not self.named("ERROR") and any(
            event["kind"] == "question" and not event["interrupted"]
            and "first_audible_to_drain_ms" in event
            for event in self.named("LATENCY")
        )


class OneTurnSource:
    def __init__(self, source, telemetry: Telemetry, listen_seconds: float,
                 hard_seconds: float):
        self.source = source
        self.telemetry = telemetry
        self.listen_seconds = listen_seconds
        self.hard_seconds = hard_seconds
        self.started_at: float | None = None

    async def read(self):
        now = time.monotonic()
        if self.started_at is None:
            self.started_at = now
        if self.telemetry.named("LATENCY"):
            raise EOFError
        if not self.telemetry.named("WAKE") and now - self.started_at > self.listen_seconds:
            raise EOFError
        if now - self.started_at > self.hard_seconds:
            raise EOFError
        return await self.source.read()

    def discard_pending(self) -> None:
        self.source.discard_pending()

    def close(self) -> None:
        self.source.close()


class ReleaseTwoRehearsal(OneTurnSource):
    """Run the voice pipeline with guarded stand-ins for music and dialogue."""

    cues = (
        "Джарвис",
        "включи музыку",
        "Джарвис, включи музыку",
        "Джарвис, почему небо голубое?",
    )
    expected_kinds = ("local_greeting", "music", "music", "question")

    def __init__(self, source, telemetry, scenario):
        seconds = 35 if scenario == "attached" else 60
        super().__init__(source, telemetry, listen_seconds=seconds, hard_seconds=seconds)
        if scenario == "attached":
            self.cues = self.cues[2:]
            self.expected_kinds = self.expected_kinds[2:]
        self.phase = -1
        self.actions = []
        self.questions = 0
        self.question_exact = False

    async def read(self):
        now = time.monotonic()
        if self.started_at is None:
            self.started_at = now
        completed = self.telemetry.named("LATENCY")
        phase = len(completed)
        kinds = tuple(turn["kind"] for turn in completed)
        if (kinds != self.expected_kinds[:phase]
                or phase == len(self.cues) or now - self.started_at >= self.hard_seconds):
            raise EOFError
        if self.phase != phase:
            self.phase = phase
            print(f"PROMPT {phase + 1} «{self.cues[phase]}»", flush=True)
        return await self.source.read()

    async def stream(self, messages, cancel):
        self.questions += 1
        self.question_exact = (
            self.phase == len(self.cues) - 1 and self.questions == 1
            and normalize(messages[-1].content) == "почему небо голубое"
        )
        if self.question_exact:
            yield "Небо голубое из-за рассеяния солнечного света."

    async def execute(self, action):
        self.actions.append(action)
        if self.phase < len(self.expected_kinds) and self.expected_kinds[self.phase] == "music" \
                and action == MusicAction.DEFAULT:
            return MusicStatus.PLAYING
        return MusicStatus.UNAVAILABLE


class AcceptanceSource(OneTurnSource):
    """Gate the acceptance prompts and sample the real, warmed input loop."""

    def __init__(self, source, telemetry, scenario):
        super().__init__(source, telemetry, listen_seconds=25, hard_seconds=110)
        import psutil

        self.process = psutil.Process()
        self.scenario = scenario
        self.armed = scenario != "m1"
        self.idle_start = None
        self.unrelated_start = None
        self.idle_cpu = 0.0
        self.idle_rss = 0
        self.active_rss = 0
        self.negative_frames = 0
        self.pre_wake_count = 0
        self.next_sample = 0.0
        self.pre_wake_above_floor_frames = 0
        self.pre_wake_peak_rms = 0.0

    async def read(self):
        now = time.monotonic()
        if self.started_at is None:
            self.started_at = now
        elapsed = now - self.started_at
        if self.scenario == "m1" and not self.armed:
            if self.telemetry.named("WAKE"):
                self.pre_wake_count = len(self.telemetry.named("WAKE"))
                raise EOFError
            if elapsed >= 10 and self.idle_start is None and self.unrelated_start is None:
                self.idle_start = now
                self.idle_cpu = time.process_time()
                self.idle_rss = self.process.memory_info().rss
            if self.idle_start is not None and self.unrelated_start is None:
                self.sample_rss(now)
                if now - self.idle_start >= 60:
                    cpu = 100 * (time.process_time() - self.idle_cpu) / (
                        (now - self.idle_start) * (os.cpu_count() or 1)
                    )
                    print(f"RESOURCES idle_cpu_pct={cpu:.3f} idle_rss_mb={self.idle_rss / 1e6:.1f}",
                          flush=True)
                    print("PROMPT unrelated", flush=True)
                    self.unrelated_start = now
            if self.unrelated_start is not None and now - self.unrelated_start >= 15:
                self.armed = True
                print(f"PROMPT isolated unrelated_voiced_frames={self.negative_frames}", flush=True)
            if not self.armed:
                frame = await self.source.read()
                if self.unrelated_start is not None:
                    self.negative_frames += frame_rms(frame.pcm) >= 70.0
                return frame

        self.sample_rss(now)
        if self.scenario in REHEARSALS:
            reasons = {item.get("reason") for item in self.telemetry.named("IDLE")}
            question_finished = any(
                item["kind"] == "question" and not item["interrupted"]
                for item in self.telemetry.named("LATENCY")
            )
            if self.scenario == "m4":
                done = question_finished
            elif self.scenario == "m5-playback":
                endpoint = self.telemetry.first_endpoint_after("BARGE_IN")
                done = endpoint not in {None, "exit"} or "voice_exit" in reasons
            else:
                endpoint = self.telemetry.first_endpoint_after("PLAYBACK_DRAIN")
                done = endpoint not in {None, "exit"} or "voice_exit" in reasons
            if done or elapsed >= 33:
                raise EOFError
            return await self.source.read()
        has_reply = bool(self.telemetry.named("LATENCY"))
        voice_exit = any(item.get("reason") == "voice_exit" for item in self.telemetry.named("IDLE"))
        if self.scenario == "m2-exit" and has_reply and not voice_exit:
            if elapsed >= 35:
                raise EOFError
            return await self.source.read()
        if self.scenario == "m1":
            limit = 110
        elif self.telemetry.named("WAKE"):
            limit = 60 if self.scenario == "m2" else 35
        else:
            limit = 25
        if has_reply or elapsed >= limit:
            raise EOFError
        frame = await self.source.read()
        if self.scenario == "m2" and not self.telemetry.named("WAKE"):
            rms = frame_rms(frame.pcm)
            self.pre_wake_above_floor_frames += rms >= MIN_VOICE_THRESHOLD
            self.pre_wake_peak_rms = max(self.pre_wake_peak_rms, rms)
        return frame

    def sample_rss(self, now):
        if now >= self.next_sample:
            rss = self.process.memory_info().rss
            if self.armed:
                self.active_rss = max(self.active_rss, rss)
            else:
                self.idle_rss = max(self.idle_rss, rss)
            self.next_sample = now + 0.5


class ExpectedProvider:
    """Forward at most the one expected synthetic test turn."""

    def __init__(self, provider, source, scenario):
        self.provider = provider
        self.source = source
        self.expected = normalize(GREETING_PROMPT if scenario == "m1" else "Почему небо голубое?")
        self.sent = 0

    async def stream(self, messages, cancel):
        matches = self.source.armed and normalize(messages[-1].content) == self.expected
        print(f"EXPECTED_REQUEST match={int(matches)} sent_before={self.sent}", flush=True)
        if matches and not self.sent:
            self.sent += 1
            async for delta in self.provider.stream(messages, cancel):
                yield delta

    async def close(self):
        await self.provider.close()


class StoryProvider:
    """Offline test story and playback-confirmed history check."""

    def __init__(self, telemetry, scenario):
        self.telemetry = telemetry
        self.scenario = scenario
        self.sent = 0  # No cloud requests from this fixture.
        self.story_started = False
        self.heard_context_matches = False
        self.follow_up_matches = False
        self.retained_phrases = 0

    async def stream(self, messages, cancel):
        prompt = normalize(messages[-1].content)
        if not self.story_started and prompt == normalize(GREETING_PROMPT):
            self.story_started = True
            if self.scenario == "m5-standalone":
                yield STORY[0]
            elif self.scenario == "m5-escape":
                yield ESCAPE_PHRASE
            elif self.scenario == "m5-playback":
                yield STORY[1]
            else:
                yield " ".join(STORY)
            return
        events = self.telemetry.named("BARGE_IN")
        if events:
            count = events[-1]["heard_phrases"]
            assistant = [entry.content for entry in messages if entry.role == "assistant"]
            expected = " ".join(STORY[:count])
            matches = assistant == ([expected] if expected else [])
            prompt_matches = prompt in {"стоп давай короче", "давай короче"}
            self.heard_context_matches = matches
            self.follow_up_matches = prompt_matches
            self.retained_phrases = count
            print(f"HEARD_CONTEXT match={int(matches)} retained_phrases={count} "
                  f"story_phrases={len(STORY)} prompt_match={int(prompt_matches)} "
                  f"prompt_exact={int(prompt == 'стоп давай короче')}", flush=True)
            if prompt_matches and self.scenario == "m4":
                yield "Коротко. " + ("На крыльце стоял зонт." if count else
                                      "Я ещё не успел ничего сказать.")
                return
        print("REHEARSAL unexpected_prompt", flush=True)

    async def close(self):
        pass


class EscapePlaybackSource:
    """Pace silent frames so the production loop can poll the focused console."""

    def __init__(self, telemetry):
        self.telemetry = telemetry
        self.started = time.monotonic()
        self.offset = 0

    async def read(self):
        if self.telemetry.named("LATENCY") or time.monotonic() - self.started >= 33:
            raise EOFError
        await asyncio.sleep(FRAME_MS / 1000)
        frame = Frame(self.offset, time.monotonic(), bytes(2 * SPEECH_BLOCK))
        self.offset += SPEECH_BLOCK
        return frame

    def discard_pending(self):
        pass

    def close(self):
        pass


class EscapePlaybackTurn:
    """Seed one local story without a microphone or recognition prerequisite."""

    def __init__(self):
        self.pending = True

    def feed(self, frame):
        if self.pending:
            self.pending = False
            return Turn("greeting")

    def reset(self):
        self.pending = False


async def run_escape_playback(sd, args, config, persona, telemetry, provider, synthesizer):
    device = resolve_wasapi_device(sd, "output", index=args.output_device,
                                  name=args.output_name, prefer_builtin=True)
    output = LocalSpeechOutput(synthesizer, WasapiPlayer(sd, telemetry, device=device))
    print(f"Live: input=none output={sd.query_devices(device)['name']} provider=fake", flush=True)
    if args.wait_for_start and not ready_to_start(args.acceptance):
        await output.close()
        await provider.close()
        return 0
    print("READY scenario=m5-escape", flush=True)
    source = EscapePlaybackSource(telemetry)
    await run_voice(source, output, provider, EscapePlaybackTurn(), config, persona, telemetry)
    escaped = any(event.get("reason") == "escape" for event in telemetry.named("IDLE"))
    passed = escaped and telemetry.stopped_audible_phrase(reason="escape")
    print(f"ESCAPE_PLAYBACK pass={int(passed)}", flush=True)
    return int(not passed)


def ready_to_start(scenario: str | None) -> bool:
    print(f"WAIT scenario={scenario or 'latency'}", flush=True)
    try:
        return input().strip() == ""
    except EOFError:
        return False


async def run_live(args) -> int:
    if not args.live:
        print("Open the microphone and speakers only with --live after explicit owner consent.")
        return 2
    import sounddevice as sd

    telemetry = Telemetry(args.acceptance)
    try:
        config = load_config(args.config)
        persona_path = args.config.parent / config.persona_file
        persona = persona_path.read_text(encoding="utf-8").strip()
        if not persona:
            raise ConfigError("Файл персоны пуст")
    except (ConfigError, OSError) as exc:
        print(f"Ошибка конфигурации: {exc}")
        return 2
    config = replace(config, show_dialogue=False)
    if args.release_two and (config.provider != "fake" or args.acceptance):
        print("The second-release rehearsal requires the fake configuration on its own.")
        return 2
    if args.acceptance == "m2" and config.provider != "chatgpt":
        print("M2 requires the ChatGPT plan configuration.")
        return 2
    if args.acceptance in REHEARSALS and config.provider != "fake":
        print("Rehearsal scenarios require the offline fake configuration.")
        return 2
    if args.acceptance == "m5-escape" and not sys.stdin.isatty():
        print("Focus an interactive Windows terminal to run the Escape playback check.")
        return 2
    try:
        provider = (StoryProvider(telemetry, args.acceptance) if args.acceptance in REHEARSALS
                    else build_provider(config, telemetry, confirm_plan_only=args.confirm_plan_only))
    except ConfigError as exc:
        print(f"Ошибка конфигурации: {exc}")
        return 2
    if config.provider == "chatgpt":
        if find_spec("jarvis_plan") is None:
            print("Run from the project root with PYTHONPATH=src;. on Windows.")
            await provider.close()
            return 2
        try:
            import_module("jarvis_plan.auth")
            import_module("jarvis_plan.provider")
            import_module("jarvis_plan.storage")
        except ImportError:
            telemetry.event("ERROR", code="plan_setup")
            print(ERROR_PHRASES["plan_setup"])
            await provider.close()
            return 2

    cache = args.speech_cache
    try:
        synthesizer = PiperSynthesizer(cache / f"{config.voice}.onnx")
        if args.acceptance == "m5-escape":
            return await run_escape_playback(sd, args, config, persona, telemetry, provider,
                                             synthesizer)
        model = VoskModel(cache / "vosk-model-small-ru-0.22", config.wake_word)
        input_device = resolve_wasapi_device(
            sd, "input", index=args.input_device, name=args.input_name,
            prefer_builtin=True,
        )
        output_device = resolve_wasapi_device(
            sd, "output", index=args.output_device, name=args.output_name,
            prefer_builtin=True,
        )
        source = WasapiInput(sd, device=input_device)
    except Exception:
        telemetry.event("ERROR", code="speech_setup")
        print("Проверь локальные зависимости и файлы моделей Vosk и Piper.")
        await provider.close()
        return 2
    prepared = {}
    if args.release_two:
        prepared = {text: synthesizer.render(text)
                    for text in (*WAKE_REPLIES, *MUSIC_ACKNOWLEDGEMENTS.values())}
    reference = PlaybackReference()
    output = LocalSpeechOutput(
        synthesizer,
        WasapiPlayer(sd, telemetry, reference=reference, device=output_device,
                     keep_open=args.release_two),
        prepared=prepared,
    )
    if args.wait_for_start and not ready_to_start(args.acceptance):
        await output.close()
        await provider.close()
        return 0
    try:
        if args.release_two:
            await output.prepare()
        source.open()
    except Exception:
        telemetry.event("ERROR", code="input")
        print(ERROR_PHRASES["input"])
        await output.close()
        await provider.close()
        return 1
    input_name = sd.query_devices(input_device)["name"]
    output_name = sd.query_devices(output_device)["name"]
    print(f"Live: input={input_name} output={output_name} provider={config.provider}", flush=True)
    music_executor = None
    if args.release_two:
        wrapped = ReleaseTwoRehearsal(source, telemetry, args.release_two)
        provider = SimpleNamespace(stream=wrapped.stream, close=provider.close)
        music_executor = wrapped.execute
    elif args.acceptance:
        print(f"READY scenario={args.acceptance}", flush=True)
        wrapped = AcceptanceSource(source, telemetry, args.acceptance)
        if args.acceptance not in REHEARSALS:
            provider = ExpectedProvider(provider, wrapped, args.acceptance)
    else:
        print("Скажите «Джарвис» один раз. Инструмент завершится после первого ответа.", flush=True)
        wrapped = OneTurnSource(source, telemetry, args.listen_seconds, args.hard_seconds)
    turns = VoiceTurns(model.decoder, config, telemetry,
                       wake_decoder_factory=model.wake_decoder)
    try:
        status = await run_voice(
            wrapped, output, provider, turns, config, persona, telemetry,
            echo=EchoCanceller(reference), barge=BargeInDetector(),
            local_wake=bool(args.release_two), music_executor=music_executor,
        )
    finally:
        source.close()
    if args.release_two:
        expected_actions = [MusicAction.DEFAULT] * wrapped.expected_kinds.count("music")
        passed = (wrapped.actions == expected_actions
                  and wrapped.question_exact and telemetry.question_drained()
                  and tuple(event["kind"] for event in telemetry.named("LATENCY"))
                  == wrapped.expected_kinds)
        print(f"RELEASE_TWO pass={int(passed)} questions={wrapped.questions} "
              f"actions={len(wrapped.actions)} question_exact={int(wrapped.question_exact)} "
              + " ".join(f"{key}={value}" for key, value in source.capture_stats().items()), flush=True)
        return status or int(not passed)
    if args.acceptance:
        print(f"ACCEPTANCE sent={provider.sent} pre_wakes={wrapped.pre_wake_count} "
              f"active_rss_mb={wrapped.active_rss / 1e6:.1f} "
              + " ".join(f"{key}={value}" for key, value in source.capture_stats().items()), flush=True)
        if args.acceptance == "m2":
            print(f"M2_INPUT pre_wake_above_floor_frames={wrapped.pre_wake_above_floor_frames} "
                  f"pre_wake_peak_rms={wrapped.pre_wake_peak_rms:.1f}", flush=True)
            passed = (provider.sent == 1 and bool(telemetry.named("FIRST_DELTA"))
                      and telemetry.question_drained()
                      and [event["kind"] for event in telemetry.named("ENDPOINT")] == ["question"])
            print(f"M2_REPLY pass={int(passed)}", flush=True)
        if args.acceptance == "m4":
            drained = telemetry.question_drained()
            passed = (provider.heard_context_matches and provider.follow_up_matches
                      and 0 < provider.retained_phrases < len(STORY) and drained
                      and telemetry.stopped_audible_phrase(reason="barge_in"))
            print(f"M4_CONTINUATION pass={int(passed)} reply_drained={int(drained)}", flush=True)
        if args.acceptance in {"m5-standalone", "m5-playback"}:
            exit_seen = any(event.get("reason") == "voice_exit"
                            for event in telemetry.named("IDLE"))
            greeting_drained = any(event.get("kind") == "greeting"
                                   and not event["interrupted"]
                                   and "first_audible_to_drain_ms" in event
                                   for event in telemetry.named("LATENCY"))
            barge_seen = bool(telemetry.named("BARGE_IN"))
            if args.acceptance == "m5-standalone":
                phase_endpoint = telemetry.first_endpoint_after("PLAYBACK_DRAIN")
                expected_phase = greeting_drained and not barge_seen
            else:
                phase_endpoint = telemetry.first_endpoint_after("BARGE_IN")
                expected_phase = barge_seen and telemetry.stopped_audible_phrase(reason="barge_in")
            passed = exit_seen and expected_phase and phase_endpoint == "exit"
            print(f"M5_EXIT pass={int(passed)} phase_endpoint={phase_endpoint or 'none'} "
                  f"exit={int(exit_seen)} greeting_drained={int(greeting_drained)} "
                  f"barge={int(barge_seen)}", flush=True)
    latency = telemetry.named("LATENCY")
    if latency:
        fields = latency[-1]
        print("live_latency " + " ".join(f"{key}={value}" for key, value in fields.items()))
    elif not telemetry.named("WAKE"):
        print("live_latency outcome=no_wake_in_window")
    else:
        print("live_latency outcome=wake_without_completed_turn")
    return status


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true",
                        help="Open the microphone and output after explicit consent")
    parser.add_argument("--acceptance", choices=("m1", "m2", "m2-exit", *sorted(REHEARSALS)),
                        help="Guard a fixed acceptance prompt and report phase evidence")
    parser.add_argument("--release-two", nargs="?", const="all", choices=("all", "attached"),
                        help="Rehearse release two with a fake provider and player")
    parser.add_argument("--wait-for-start", action="store_true",
                        help="Wait for Enter before opening an audio stream")
    parser.add_argument("--config", type=Path, default=Path("config.example.yaml"))
    parser.add_argument("--confirm-plan-only", action="store_true",
                        help="Confirm that ChatGPT paid credits are disabled and the balance is zero")
    parser.add_argument("--speech-cache", type=Path, default=Path(".jarvis-local/speech"))
    parser.add_argument("--input-device", type=int, default=None)
    parser.add_argument("--output-device", type=int, default=None)
    parser.add_argument("--input-name", default=None,
                        help="Case-insensitive substring of a WASAPI input device name")
    parser.add_argument("--output-name", default=None,
                        help="Case-insensitive substring of a WASAPI output device name")
    parser.add_argument("--listen-seconds", type=float, default=15.0)
    parser.add_argument("--hard-seconds", type=float, default=30.0)
    args = parser.parse_args()
    return asyncio.run(run_live(args))


if __name__ == "__main__":
    raise SystemExit(main())

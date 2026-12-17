"""Sanitized live wake-recall trials. This tool opens only the microphone.

It prints the fixed prompt, waits for Enter, then reports only match flags,
turn kind, wake count and timings. No audio is saved, no network or text
provider is used, and no sound is played. Run only after the D45 warning and
explicit owner consent; --live is required.
"""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from jarvis.audio import (
    AudioUnavailable,
    SPEECH_RATE,
    WasapiInput,
    resolve_wasapi_device,
)
from jarvis.config import load_config
from jarvis.speech import VoskModel, normalize, observe_frame, reset_activity
from jarvis.voice import VoiceTurns

REPORT_PATH = Path(".jarvis-local/tmp/wake_trial_report.txt")

PROMPTS = {
    "isolated": "Джарвис",
    "continuous": "Джарвис, почему небо голубое?",
    "negative": "Сегодня тихий вечер",
    "negative_service": "Что такое сервис?",
    "negative_quoted": "Произнеси слово Джарвис",
    "negative_name": "Джарвисон живёт в романе",
}


class Collector:
    def __init__(self):
        self.items: list[tuple[str, dict]] = []

    def event(self, name: str, **fields: object) -> None:
        self.items.append((name, fields))

    def count(self, name: str) -> int:
        return sum(1 for key, _ in self.items if key == name)

    def named(self, name: str) -> list[dict]:
        return [fields for key, fields in self.items if key == name]


class WakeObservation:
    def __init__(self, wake_word: str, origin: int):
        self.wake_word = normalize(wake_word)
        self.origin = origin
        self.index: int | None = None
        self.start_ms: int | None = None
        self.final = False
        self.alternative = False

    def inspect(self, transcript) -> None:
        candidates = [(transcript, False)] + [
            (item, True) for item in transcript.alternatives
        ]
        for item, alternative in candidates:
            for index, word in enumerate(item.words):
                if normalize(word.text) != self.wake_word:
                    continue
                if self.index is None or index < self.index:
                    self.index = index
                    self.start_ms = round((word.start - self.origin) * 1000 / SPEECH_RATE)
                    self.final = transcript.final
                    self.alternative = alternative
                break


class TracingDecoder:
    def __init__(self, inner, observation: WakeObservation):
        self.inner = inner
        self.observation = observation

    def feed(self, frame):
        result = self.inner.feed(frame)
        self.observation.inspect(result)
        return result

    def finish(self):
        result = self.inner.finish()
        self.observation.inspect(result)
        return result


def parse_trials(value: str) -> list[str]:
    trials = [item.strip() for item in value.split(",") if item.strip()]
    unknown = [item for item in trials if item not in PROMPTS]
    if unknown:
        raise SystemExit(f"Unknown trial type: {unknown[0]}")
    return trials


async def run(args) -> int:
    if not args.live:
        print("Open the microphone only with --live after explicit owner consent.")
        return 2
    import sounddevice as sd

    trials = parse_trials(args.trials)
    config = load_config(args.config)
    cache = args.speech_cache
    model = VoskModel(cache / "vosk-model-small-ru-0.22", config.wake_word)
    try:
        index = resolve_wasapi_device(
            sd, "input", index=args.input_device, name=args.input_name,
            prefer_builtin=True,
        )
    except AudioUnavailable:
        print("No matching WASAPI input device; enumerate devices and choose one.")
        return 2
    source = WasapiInput(sd, device=index)
    try:
        source.open()
    except AudioUnavailable:
        print("WASAPI input unavailable: re-enumerate devices and choose the mounted microphone.")
        return 2
    name = sd.query_devices(index)["name"]
    report: list[str] = []
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)

    def emit(text: str) -> None:
        print(text, flush=True)
        report.append(text)
        REPORT_PATH.write_text("\n".join(report) + "\n", encoding="utf-8")

    emit(
        f"Wake trials: input={name} device={index} provider=none "
        f"listen_seconds={args.listen_seconds} trials={len(trials)} "
        f"label={args.label or 'none'}"
    )
    emit(f"Sanitized report: {REPORT_PATH}")
    emit("Микрофон открыт только на время испытаний. Звук не воспроизводится, "
         "запись не сохраняется, сеть не используется.")
    reset_activity()
    passed = 0
    try:
        for number, kind in enumerate(trials, 1):
            phrase = PROMPTS[kind]
            try:
                await asyncio.to_thread(
                    input,
                    f"[{number}/{len(trials)}] Скажи «{phrase}». Enter — слушать: ",
                )
            except EOFError:
                emit("Ввод завершён.")
                break
            source.discard_pending()
            reset_activity()
            for _ in range(8):
                observe_frame((await source.read()).pcm)
            source.discard_pending()
            collector = Collector()
            observation = WakeObservation(config.wake_word, origin=0)

            def wake_factory(origin: int, observation=observation):
                observation.origin = origin
                return TracingDecoder(model.wake_decoder(origin), observation)

            turns = VoiceTurns(
                model.decoder, config, collector,
                wake_decoder_factory=wake_factory,
            )
            turns.reset()
            observed = None
            print("Слушаю...", flush=True)
            try:
                async with asyncio.timeout(args.listen_seconds):
                    while observed is None:
                        frame = await source.read()
                        observe_frame(frame.pcm)
                        observed = turns.feed(frame)
            except TimeoutError:
                pass
            wakes = collector.count("WAKE")
            gaps = collector.count("INPUT_GAP")
            wake = collector.named("WAKE")
            if kind == "isolated":
                matched = observed is not None and observed.kind == "greeting"
            elif kind == "continuous":
                matched = (observed is not None
                           and observed.kind == "question"
                           and normalize(observed.text) == "почему небо голубое")
            else:
                matched = observed is None and wakes == 0
            passed += int(matched)
            details = [
                f"trial={number}",
                f"type={kind}",
                f"matched={'true' if matched else 'false'}",
                f"wake_count={wakes}",
                f"input_gaps={gaps}",
                f"kind={observed.kind if observed is not None else 'none'}",
                f"wake_seen={'true' if observation.index is not None else 'false'}",
            ]
            if observation.index is not None:
                details.extend([
                    f"wake_index={observation.index}",
                    f"wake_start_ms={observation.start_ms}",
                    f"wake_final={'true' if observation.final else 'false'}",
                    f"wake_alt={'true' if observation.alternative else 'false'}",
                ])
            if observed is not None and kind == "continuous":
                details.append(
                    f"text_match={'true' if normalize(observed.text) == 'почему небо голубое' else 'false'}"
                )
            if wake:
                details.append(f"wake_match={wake[-1].get('match', 'unknown')}")
                details.append(f"confirm_delay_ms={wake[-1].get('confirm_delay_ms', 'n/a')}")
            emit(" ".join(details))
            turns.reset()
        emit(f"wake_trials_passed={passed}/{len(trials)}")
    finally:
        source.close()
        emit("[SHUTDOWN] mode=wake_trial provider=none")
    return 0 if passed == len(trials) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true",
                        help="Open the microphone after explicit owner consent")
    parser.add_argument("--input-device", type=int, default=None)
    parser.add_argument("--input-name", default=None,
                        help="Case-insensitive substring of a WASAPI input device name")
    parser.add_argument("--config", type=Path, default=Path("config.example.yaml"))
    parser.add_argument("--speech-cache", type=Path, default=Path(".jarvis-local/speech"))
    parser.add_argument(
        "--trials", default="isolated,isolated,isolated,continuous,continuous,"
                            "continuous,negative,negative_service,negative_quoted,negative_name",
    )
    parser.add_argument("--listen-seconds", type=float, default=7.0)
    parser.add_argument("--label", default="")
    args = parser.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())

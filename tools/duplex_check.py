"""Intentional built-in device check for speaker echo and barge-in timings.

The tool plays synthetic local Russian speech through a WASAPI output, captures
the microphone, applies the same playback-reference echo control and barge-in
detector as the voice loop, and prints sanitized measurements only.  It never
records or saves audio.  Run only after the owner has explicitly approved the
device, phrases and duration (D45); --live is required.
"""

from __future__ import annotations

import argparse
import asyncio
import math
import time
from pathlib import Path

import numpy as np

from jarvis.audio import Frame, SPEECH_RATE, WasapiInput
from jarvis.config import load_config
from jarvis.duplex import BargeInDetector, EchoCanceller, PlaybackReference
from jarvis.output import LocalSpeechOutput, PiperSynthesizer, WasapiPlayer
from jarvis.speech import current_threshold, observe_frame, reset_activity

ECHO_TEXT = (
    "Проверка эха. Сегодня на улице прохладно, но солнце уже выглядывает из-за облаков. "
    "Я расскажу короткую историю о старом маяке на краю скалы."
)
OVERLAP_TEXT = (
    "Проверка перебивания. Я буду говорить длинный ответ, чтобы ты мог перебить меня "
    "в любой момент. Сегодня на улице прохладно, но солнце уже выглядывает из-за облаков. "
    "Каждую ночь смотритель зажигал огонь, чтобы корабли нашли дорогу домой."
)


class Collector:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def event(self, name: str, **fields: object) -> None:
        self.events.append((name, fields))

    def named(self, name: str) -> list[dict]:
        return [fields for key, fields in self.events if key == name]


class ScaledSynthesizer:
    """Apply a playback-level gain to the rendered 48 kHz PCM."""

    def __init__(self, base, gain: float):
        if not 0 < gain <= 1:
            raise ValueError("Playback gain must be in (0, 1]")
        self.base = base
        self.gain = gain

    def render(self, text: str) -> bytes:
        pcm = np.frombuffer(self.base.render(text), dtype="<i2").astype(np.float32)
        scaled = np.clip(np.rint(pcm * self.gain), -32768, 32767).astype("<i2")
        return scaled.tobytes()


def resolve_device(sd, direction: str, explicit: int | None) -> int:
    if explicit is not None:
        return explicit
    hostapis = sd.query_hostapis()
    devices = sd.query_devices()
    candidates = []
    for index, device in enumerate(devices):
        if "WASAPI" not in hostapis[device["hostapi"]]["name"]:
            continue
        channels = device[
            "max_input_channels" if direction == "input" else "max_output_channels"
        ]
        if channels <= 0:
            continue
        name = device["name"].casefold()
        if any(word in name for word in ("наушник", "headphone", "головной телефон", "headset")):
            continue
        candidates.append((index, name))
    preferred = (
        ("микрофон", "microphone", "intel")
        if direction == "input" else ("динамик", "speaker", "realtek")
    )
    for index, name in candidates:
        if any(word in name for word in preferred):
            return index
    if candidates:
        return candidates[0][0]
    for api in hostapis:
        if "WASAPI" in api["name"]:
            return api[
                "default_input_device" if direction == "input" else "default_output_device"
            ]
    raise RuntimeError(f"No WASAPI {direction} device")


def rms(values) -> float:
    values = memoryview(values).cast("h")
    if not values:
        return 0.0
    return math.sqrt(sum(sample * sample for sample in values) / len(values))


async def run_probe(args) -> int:
    if not args.live:
        print("Open the microphone/speakers only with --live after explicit owner consent.")
        return 2
    import sounddevice as sd

    config = load_config(Path("config.example.yaml"))
    input_device = resolve_device(sd, "input", args.input_device)
    output_device = resolve_device(sd, "output", args.output_device)
    input_name = sd.query_devices(input_device)["name"]
    output_name = sd.query_devices(output_device)["name"]
    text = ECHO_TEXT if args.mode == "echo" else OVERLAP_TEXT
    cache = Path(".jarvis-local/speech")
    telemetry = Collector()
    synthesizer = ScaledSynthesizer(
        PiperSynthesizer(cache / f"{config.voice}.onnx"), args.gain
    )
    reference = PlaybackReference()
    player = WasapiPlayer(sd, telemetry, reference=reference, device=output_device)
    output = LocalSpeechOutput(synthesizer, player)
    source = WasapiInput(sd, device=input_device)
    echo = EchoCanceller(reference)
    detector = BargeInDetector()

    print(f"mode={args.mode} input={input_device}:{input_name} output={output_device}:{output_name}")
    print(f"gain={args.gain} phrase_chars={len(text)} max_seconds={args.max_seconds}")
    if args.mode == "overlap":
        print("Speak one interruption while the synthetic answer is playing.")
    source.open()
    reset_activity()
    playback_started = time.monotonic()
    play_task = asyncio.create_task(output.speak(text))
    ready_at = None
    events = []
    mic_weighted = 0.0
    residual_weighted = 0.0
    reference_weighted = 0.0
    sampled = 0
    max_residual = 0.0
    above_threshold = 0
    blocked_frames = 0
    raw_sq = 0.0
    raw_frames = 0
    raw_max = 0.0
    stopped_after_event = False
    stop_at = None
    try:
        while not play_task.done():
            if time.monotonic() - playback_started > args.max_seconds:
                break
            try:
                frame = await asyncio.wait_for(source.read(), 2.0)
            except (TimeoutError, EOFError):
                break
            clean = echo.process(frame)
            raw_value = rms(frame.pcm)
            raw_sq += raw_value ** 2
            raw_frames += 1
            raw_max = max(raw_max, raw_value)
            blocked = echo.blocked
            if not blocked and clean.pcm:
                observe_frame(clean.pcm)
            if blocked:
                blocked_frames += 1
            if echo._ready:
                if ready_at is None:
                    ready_at = frame.at
                if not blocked:
                    residual = rms(clean.pcm)
                    threshold = max(current_threshold(), echo.barge_threshold())
                    mic_weighted += echo.mic_rms ** 2
                    residual_weighted += echo.residual_rms ** 2
                    reference_weighted += echo.reference_rms ** 2
                    sampled += 1
                    max_residual = max(max_residual, residual)
                    if residual >= threshold:
                        above_threshold += 1
            event = detector.feed(
                clean,
                echo_blocked=blocked,
                echo_threshold=echo.barge_threshold() if not blocked else 0.0,
                threshold=current_threshold(),
            )
            if event is not None:
                events.append(event)
                if args.mode == "overlap" and not stopped_after_event:
                    stopped_after_event = True
                    await output.stop()
                    stop_at = time.monotonic()
                    break
        if not play_task.done():
            try:
                await asyncio.wait_for(play_task, 2.0)
            except (TimeoutError, asyncio.CancelledError):
                pass
        if play_task.done():
            try:
                await play_task
            except Exception as error:
                print(f"playback_error={type(error).__name__}:{error}")

        # A short post-playback capture checks that the room tail does not
        # cross the listening VAD threshold after the reply is drained.
        tail_frames = 0
        tail_over_threshold = 0
        tail_max = 0.0
        if args.mode == "echo" and play_task.done():
            source.discard_pending()
            end_tail = time.monotonic() + 0.6
            while time.monotonic() < end_tail:
                try:
                    frame = await asyncio.wait_for(source.read(), 0.3)
                except (TimeoutError, EOFError):
                    break
                clean = echo.process(frame)
                tail_frames += 1
                value = rms(clean.pcm)
                tail_max = max(tail_max, value)
                if value >= 300.0:
                    tail_over_threshold += 1
    finally:
        try:
            await output.close()
        finally:
            source.close()

    starts = telemetry.named("PLAYBACK_START")
    stops = telemetry.named("PLAYBACK_STOP")
    dac_start = float(starts[0]["dac_monotonic"]) if starts else None
    stop_wall = float(stops[-1]["stop_monotonic"]) if stops else None
    if sampled:
        mic_rms = math.sqrt(mic_weighted / sampled)
        residual_rms = math.sqrt(residual_weighted / sampled)
        reference_rms = math.sqrt(reference_weighted / sampled)
        suppression = 20.0 * math.log10(mic_rms / max(1.0, residual_rms))
    else:
        mic_rms = residual_rms = reference_rms = suppression = 0.0
    print(
        f"ready_s={(ready_at - dac_start) if ready_at is not None and dac_start else None} "
        f"bypass={echo._bypass} "
        f"delay_ms={echo.delay_ms} "
        f"estimate_suppression_db={echo.estimate_suppression_db} "
        f"measured_suppression_db={suppression:.1f} "
        f"mic_rms={mic_rms:.1f} residual_rms={residual_rms:.1f} ref_rms={reference_rms:.1f} "
        f"max_residual_rms={max_residual:.1f} above_threshold_frames={above_threshold} "
        f"blocked_frames={blocked_frames} trigger_count={len(events)} "
        f"tail_frames={tail_frames} tail_over_vad={tail_over_threshold} "
        f"tail_max_rms={tail_max:.1f}"
    )
    print(
        f"raw_mic_rms={math.sqrt(raw_sq / raw_frames) if raw_frames else 0.0:.1f} "
        f"raw_mic_max={raw_max:.1f} "
        f"playback_start_events={len(starts)} "
        f"playback_drain_events={len(telemetry.named('PLAYBACK_DRAIN'))} "
        f"playback_stop_events={len(stops)}"
    )
    if args.mode == "overlap":
        if events:
            event = events[0]
            stop_moment = stop_wall if stop_wall is not None else stop_at
            detection_ms = (event.detected_at - event.onset_at) * 1000.0
            stop_ms = (
                (stop_moment - event.onset_at) * 1000.0
                if stop_moment is not None else None
            )
            print(
                f"outcome=interrupted onset_s={event.onset_at:.3f} "
                f"detection_ms={detection_ms:.1f} "
                f"onset_to_stop_ms={stop_ms} "
                f"voiced_ms={event.voiced_samples * 1000 / SPEECH_RATE:.0f} "
                f"buffered_frames={len(event.frames)}"
            )
        else:
            print("outcome=missed_no_barge_in")
    else:
        for event in events:
            print(
                f"false_trigger_s={event.onset_at - dac_start if dac_start else event.onset_at:.3f} "
                f"voiced_ms={event.voiced_samples * 1000 / SPEECH_RATE:.0f}"
            )
        print(f"outcome={'echo_false_trigger' if events else 'echo_only_clean'}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="Open microphone and output")
    parser.add_argument("--mode", choices=("echo", "overlap"), default="echo")
    parser.add_argument("--label", default="", help="Owner-visible volume/condition label")
    parser.add_argument("--gain", type=float, default=1.0,
                        help="Digital playback gain in (0, 1] for level checks")
    parser.add_argument("--max-seconds", type=float, default=20.0)
    parser.add_argument("--input-device", type=int, default=None)
    parser.add_argument("--output-device", type=int, default=None)
    args = parser.parse_args()
    if args.label:
        print(f"condition={args.label}")
    return asyncio.run(run_probe(args))


if __name__ == "__main__":
    raise SystemExit(main())

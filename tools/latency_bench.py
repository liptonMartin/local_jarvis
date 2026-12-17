"""Offline S9 profiling: pipeline stages, resources and the MVP protocol.

This tool opens no microphone, speaker or network connection. It uses the
installed local Vosk and Piper models, synthetic fixtures and a fake text
provider. Playback is simulated in memory; true acoustic/device latency still
needs an intentional live check after the D45 warning and consent.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import math
import os
import statistics
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import psutil
from scipy.signal import fftconvolve

from jarvis.audio import DEVICE_RATE, Frame, SPEECH_BLOCK, SPEECH_RATE
from jarvis.config import load_config
from jarvis.duplex import BargeInDetector, EchoCanceller, PlaybackReference
from jarvis.fakes import FakeTextStream
from jarvis.metrics import TurnTiming
from jarvis.output import LocalSpeechOutput, PiperSynthesizer
from jarvis.speech import (
    VoskModel,
    current_threshold,
    normalize,
    observe_frame,
    reset_activity,
)
from jarvis.streaming import stream_answer
from jarvis.voice import Turn, VoiceTurns, run_voice
from speech_probe import NEGATIVES, fixture

PERSONA = "Ты Джарвис."
GREETING_PARTS = ("Привет", ". ", "На связи. ", "Что нужно?")
QUESTION_PARTS = ("Небо голубое", " из-за рассеяния солнечного света", " в атмосфере.")
CONTINUOUS = "Джарвис, почему небо голубое?"
ISOLATED = "Джарвис"
EXPECTED_CONTINUOUS = Turn("question", "почему небо голубое")
EXPECTED_ISOLATED = Turn("greeting")
SPEEDS = (0.85, 0.90, 1.00, 1.10, 1.15)
STAGE_KEYS = (
    "name_end_to_wake_ms",
    "endpoint_decision_ms",
    "wake_to_endpoint_ms",
    "endpoint_to_request_ms",
    "request_to_first_delta_ms",
    "first_delta_to_first_phrase_ms",
    "first_phrase_to_first_pcm_ms",
    "first_phrase_to_audible_ms",
    "first_pcm_to_submit_ms",
    "submit_to_callback_ms",
    "callback_to_audible_ms",
    "device_latency_ms",
    "first_pcm_to_audible_ms",
    "request_to_audible_ms",
    "name_end_to_audible_ms",
    "first_audible_to_first_drain_ms",
    "name_end_to_drain_ms",
)


class Collector:
    def __init__(self):
        self.items: list[tuple[str, dict]] = []

    def event(self, name: str, **fields: object) -> None:
        self.items.append((name, fields))

    def named(self, name: str) -> list[dict]:
        return [fields for key, fields in self.items if key == name]


def summary(values: list[float]) -> str:
    if not values:
        return "n=0"
    ordered = sorted(values)
    p95 = ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]
    return (
        f"n={len(values)} median={statistics.median(values):.1f} "
        f"p95={p95:.1f} max={max(values):.1f}"
    )


def load_models():
    config = load_config(Path("config.example.yaml"))
    cache = Path(".jarvis-local/speech")
    started = time.perf_counter()
    model = VoskModel(cache / "vosk-model-small-ru-0.22", config.wake_word)
    vosk_ms = (time.perf_counter() - started) * 1000.0
    started = time.perf_counter()
    piper = PiperSynthesizer(cache / f"{config.voice}.onnx")
    piper_ms = (time.perf_counter() - started) * 1000.0
    return config, model, piper, vosk_ms, piper_ms


class PacedSource:
    """Deliver synthetic 20 ms blocks on a real-time monotonic schedule."""

    def __init__(self, pcm, collector: Collector, *, frame_samples=SPEECH_BLOCK,
                 max_seconds=20.0):
        self.samples = np.asarray(pcm, dtype="<i2")
        self.collector = collector
        self.frame_samples = frame_samples
        self.max_seconds = max_seconds
        self.index = 0
        self.started_at: float | None = None

    async def read(self) -> Frame:
        if self.started_at is None:
            self.started_at = time.monotonic()
        duration = self.frame_samples / SPEECH_RATE
        if self.index * duration >= self.max_seconds:
            raise EOFError
        if self.collector.named("LATENCY"):
            raise EOFError
        due = self.started_at + (self.index + 1) * duration
        wait = due - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        if self.collector.named("LATENCY"):
            raise EOFError
        start_sample = self.index * self.frame_samples
        chunk = self.samples[start_sample:start_sample + self.frame_samples]
        if len(chunk) < self.frame_samples:
            chunk = np.pad(chunk, (0, self.frame_samples - len(chunk)))
        frame = Frame(
            start_sample,
            self.started_at + self.index * duration,
            chunk.astype("<i2").tobytes(),
        )
        self.index += 1
        return frame

    def discard_pending(self) -> None:
        return None

    def close(self) -> None:
        return None


class SimulatedPlayer:
    """In-memory playback stage with explicit setup and device delay."""

    supports_timing = True

    def __init__(self, *, device_ms: float = 30.0, setup_ms: float = 2.0,
                 realtime: bool = True):
        self.device_s = max(0.0, device_ms / 1000.0)
        self.setup_s = max(0.0, setup_ms / 1000.0)
        self.realtime = realtime

    async def play(self, pcm: bytes, *, timeline: TurnTiming | None = None) -> bool:
        submitted = time.monotonic()
        if timeline is not None and timeline.playback_submit is None:
            timeline.playback_submit = submitted
        if self.setup_s:
            await asyncio.sleep(self.setup_s)
        callback = time.monotonic()
        if timeline is not None:
            if timeline.playback_callback is None:
                timeline.playback_callback = callback
            if timeline.audible_start is None:
                timeline.audible_start = callback + self.device_s
                timeline.device_latency = self.device_s
        duration = len(pcm) / 2 / DEVICE_RATE
        if self.realtime:
            await asyncio.sleep(self.device_s + duration)
            drain = time.monotonic()
        else:
            drain = callback + self.device_s + duration
        if timeline is not None:
            if timeline.first_drain is None:
                timeline.first_drain = drain
            timeline.drain = drain
        return True

    async def stop(self) -> None:
        return None


class ScriptedProvider:
    def __init__(self, parts, *, delta_s: float = 0.0, first_delay_s: float = 0.0):
        self.parts = tuple(parts)
        self.delta_s = delta_s
        self.first_delay_s = first_delay_s

    async def stream(self, messages, cancel):
        if self.first_delay_s:
            await asyncio.sleep(self.first_delay_s)
        for part in self.parts:
            if cancel.is_set():
                return
            if part:
                yield part
            if self.delta_s:
                await asyncio.sleep(self.delta_s)

    async def close(self) -> None:
        return None


def make_pcm(piper, phrase: str, *, speed: float = 1.0, noise_rms: float = 0.0,
             seed: int = 1, gain: float = 1.0, base: np.ndarray | None = None) -> np.ndarray:
    pcm = fixture(piper.voice, phrase, speed, False) if base is None else base
    data = pcm.astype(np.float32)
    if gain != 1.0:
        data = data * gain
    if noise_rms:
        rng = np.random.default_rng(seed)
        data = data + rng.normal(0, noise_rms, len(data))
    return np.clip(np.rint(data), -32768, 32767).astype("<i2")


def replay_pcm(model, config, pcm: np.ndarray, *, frame_samples: int = SPEECH_BLOCK,
               observe: bool = True):
    collector = Collector()
    turns = VoiceTurns(model.decoder, config, collector,
                       wake_decoder_factory=model.wake_decoder)
    observed = []
    start = 0
    while start < len(pcm):
        chunk = pcm[start:start + frame_samples]
        frame = Frame(start, start / SPEECH_RATE, chunk.astype("<i2").tobytes())
        if observe and not turns.active:
            observe_frame(frame.pcm)
        turn = turns.feed(frame)
        if turn is not None:
            observed.append(turn)
        start += frame_samples
    return observed, collector


async def run_pipeline(config, model, piper, pcm, parts, *, device_ms: float,
                       setup_ms: float, delta_ms: float, realtime: bool):
    collector = Collector()
    source = PacedSource(
        pcm, collector, max_seconds=len(pcm) / SPEECH_RATE + 6.0
    )
    output = LocalSpeechOutput(
        piper, SimulatedPlayer(device_ms=device_ms, setup_ms=setup_ms, realtime=realtime)
    )
    provider = ScriptedProvider(parts, delta_s=delta_ms / 1000.0)
    turns = VoiceTurns(model.decoder, config, collector,
                       wake_decoder_factory=model.wake_decoder)
    with contextlib.redirect_stdout(io.StringIO()):
        status = await run_voice(
            source, output, provider, turns, config, PERSONA, collector,
            escape=lambda: False, barge=BargeInDetector(),
        )
    return status, collector


def latency_mode(args) -> int:
    config, model, piper, vosk_ms, piper_ms = load_models()
    config = replace(config, show_dialogue=False)
    print(f"model_load_vosk_ms={vosk_ms:.1f} model_load_piper_ms={piper_ms:.1f}")
    patterns = []
    if args.pattern in ("isolated", "both"):
        patterns.append(("isolated", ISOLATED, GREETING_PARTS))
    if args.pattern in ("continuous", "both"):
        patterns.append(("continuous", CONTINUOUS, QUESTION_PARTS))
    for name, phrase, parts in patterns:
        pcm = make_pcm(piper, phrase, speed=args.speed, noise_rms=args.noise,
                       seed=args.seed, gain=args.gain)
        rows = []
        wakes = 0
        for index in range(args.repeats + 1):
            status, collector = asyncio.run(run_pipeline(
                config, model, piper, pcm, parts,
                device_ms=args.device_ms, setup_ms=args.setup_ms,
                delta_ms=args.delta_ms, realtime=True,
            ))
            events = collector.named("LATENCY")
            wake_events = collector.named("WAKE")
            wakes += int(bool(wake_events))
            if not events:
                print(
                    f"trial={name} index={index} status={status} "
                    f"wake_events={len(wake_events)} no_latency_event"
                )
                continue
            fields = events[-1]
            rows.append((index, fields))
        if len(rows) > 1:
            first = dict(rows[0][1])
            print(f"first_after_load {name}: " + " ".join(
                f"{key}={first[key]}" for key in STAGE_KEYS if key in first
            ))
            warm = rows[1:]
        else:
            warm = rows
        for key in STAGE_KEYS:
            values = [float(fields[key]) for _, fields in warm if key in fields]
            if values:
                print(f"{name} {key}: {summary(values)}")
        print(
            f"{name} completed={len(rows)}/{args.repeats + 1} "
            f"wake_trials={wakes}"
        )
    return 0


class TimedSilenceSource:
    def __init__(self, seconds: float):
        self.seconds = seconds
        self.index = 0
        self.started_at: float | None = None

    async def read(self) -> Frame:
        if self.started_at is None:
            self.started_at = time.monotonic()
        duration = SPEECH_BLOCK / SPEECH_RATE
        if self.index * duration >= self.seconds:
            raise EOFError
        due = self.started_at + (self.index + 1) * duration
        wait = due - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        frame = Frame(
            self.index * SPEECH_BLOCK,
            self.started_at + self.index * duration,
            bytes(SPEECH_BLOCK * 2),
        )
        self.index += 1
        return frame

    def discard_pending(self) -> None:
        return None

    def close(self) -> None:
        return None


class SilentOutput:
    async def speak(self, text: str) -> None:
        return None

    async def close(self) -> None:
        return None


def process_tree(root):
    try:
        children = root.children(recursive=True)
    except psutil.Error:
        children = []
    return [root, *children]


def tree_cpu_seconds(root) -> float:
    total = 0.0
    for process in process_tree(root):
        try:
            times = process.cpu_times()
            total += times.user + times.system
        except psutil.Error:
            continue
    return total


def tree_rss(root) -> int:
    total = 0
    for process in process_tree(root):
        try:
            total += process.memory_info().rss
        except psutil.Error:
            continue
    return total


def resources_mode(args) -> int:
    config, model, piper, vosk_ms, piper_ms = load_models()
    config = replace(config, show_dialogue=False)
    print(f"model_load_vosk_ms={vosk_ms:.1f} model_load_piper_ms={piper_ms:.1f}")
    # Warm both models before measuring idle behavior.
    reset_activity()
    warm_pcm = make_pcm(piper, CONTINUOUS, speed=1.0)
    replay_pcm(model, config, warm_pcm)
    piper.render("Проверка прогрева.")

    root = psutil.Process()
    cpu0 = tree_cpu_seconds(root)
    started = time.monotonic()
    rss_samples: list[int] = []
    stop = asyncio.Event()

    async def idle():
        collector = Collector()
        source = TimedSilenceSource(args.idle_seconds)
        output = SilentOutput()
        provider = FakeTextStream()
        turns = VoiceTurns(model.decoder, config, collector,
                           wake_decoder_factory=model.wake_decoder)
        with contextlib.redirect_stdout(io.StringIO()):
            await run_voice(
                source, output, provider, turns, config, PERSONA, collector,
                escape=lambda: False, barge=BargeInDetector(),
            )

    async def measure():
        task = asyncio.create_task(idle())
        while not task.done():
            rss_samples.append(tree_rss(root))
            try:
                await asyncio.wait_for(stop.wait(), 0.5)
            except TimeoutError:
                pass
        await task
        rss_samples.append(tree_rss(root))
        stop.set()

    asyncio.run(measure())
    elapsed = time.monotonic() - started
    cpu = tree_cpu_seconds(root) - cpu0
    logical = os.cpu_count() or 1
    cpu_pct = 100.0 * cpu / elapsed / logical
    peak = getattr(root.memory_info(), "peak_wset", None)
    print(
        f"idle_seconds={elapsed:.1f} idle_cpu_pct={cpu_pct:.2f} "
        f"logical_cpus={logical} process_tree_count={len(process_tree(root))} "
        f"idle_rss_final_mb={rss_samples[-1] / 1e6:.1f} "
        f"idle_rss_max_mb={max(rss_samples) / 1e6:.1f} "
        f"process_peak_mb={peak / 1e6 if peak is not None else 'n/a'}"
    )
    if args.active_seconds > 0:
        cpu0 = tree_cpu_seconds(root)
        started = time.monotonic()
        rss_max = tree_rss(root)
        turns = VoiceTurns(model.decoder, config, Collector(),
                           wake_decoder_factory=model.wake_decoder)
        cycles = 0
        while time.monotonic() - started < args.active_seconds:
            turns.reset()
            replay_pcm(model, config, warm_pcm)
            piper.render("Проверочная фраза. Проверка завершена.")
            cycles += 1
            rss_max = max(rss_max, tree_rss(root))
        elapsed = time.monotonic() - started
        cpu = tree_cpu_seconds(root) - cpu0
        peak = getattr(root.memory_info(), "peak_wset", None)
        print(
            f"active_seconds={elapsed:.1f} active_cpu_pct={100 * cpu / elapsed / logical:.2f} "
            f"active_rss_max_mb={rss_max / 1e6:.1f} cycles={cycles} "
            f"process_peak_mb={peak / 1e6 if peak is not None else 'n/a'}"
        )
    return 0


def classify(observed, wakes, expected, pattern):
    if observed == [expected] and wakes == 1:
        return "matched"
    if not observed:
        return "missed"
    if pattern == "continuous" and any(
        turn.kind == "question" and turn.text != expected.text for turn in observed
    ):
        return "clipped"
    return "wrong"


def protocol_recall(config, model, piper, args) -> None:
    base_cache: dict[tuple[str, float], np.ndarray] = {}
    patterns = (("isolated", ISOLATED, EXPECTED_ISOLATED),
                ("continuous", CONTINUOUS, EXPECTED_CONTINUOUS))
    conditions = (
        ("quiet_desk", 0.0, 1.0),
        ("moderate_desk", 250.0, 1.0),
        ("quiet_far", 0.0, 0.35),
        ("moderate_far", 250.0, 0.35),
    )
    for pattern, phrase, expected in patterns:
        for condition, noise_rms, gain in conditions:
            counts = {"matched": 0, "missed": 0, "clipped": 0, "wrong": 0}
            wakes = 0
            for trial in range(args.trials):
                speed = SPEEDS[trial % len(SPEEDS)]
                key = (phrase, speed)
                if key not in base_cache:
                    base_cache[key] = fixture(piper.voice, phrase, speed, False)
                pcm = make_pcm(
                    piper, phrase, speed=speed, noise_rms=noise_rms,
                    seed=100 + trial, gain=gain, base=base_cache[key],
                )
                reset_activity()
                observed, collector = replay_pcm(model, config, pcm)
                wake_count = len(collector.named("WAKE"))
                wakes += wake_count
                counts[classify(observed, wake_count, expected, pattern)] += 1
            print(
                f"recall pattern={pattern} condition={condition} trials={args.trials} "
                f"matched={counts['matched']} missed={counts['missed']} "
                f"clipped={counts['clipped']} wrong={counts['wrong']} wakes={wakes}"
            )


def protocol_false_wakes(config, model, piper, seconds: float) -> None:
    base_cache: dict[tuple[str, float], np.ndarray] = {}
    phrases = list(NEGATIVES)
    speeds = (0.95, 1.0, 1.05)
    total = 0.0
    segments = 0
    false_wakes = 0
    false_turns = 0
    index = 0
    reset_activity()
    while total < seconds:
        phrase = phrases[index % len(phrases)]
        speed = speeds[(index // len(phrases)) % len(speeds)]
        key = (phrase, speed)
        if key not in base_cache:
            base_cache[key] = fixture(piper.voice, phrase, speed, False)
        variant = index % 4
        noise_rms = 250.0 if variant in (1, 3) else 0.0
        gain = 0.35 if variant in (2, 3) else 1.0
        pcm = make_pcm(
            piper, phrase, speed=speed, noise_rms=noise_rms,
            seed=500 + index, gain=gain, base=base_cache[key],
        )
        observed, collector = replay_pcm(model, config, pcm)
        false_wakes += len(collector.named("WAKE"))
        false_turns += len(observed)
        total += len(pcm) / SPEECH_RATE
        segments += 1
        index += 1
    print(
        f"false_wakes seconds={total:.1f} segments={segments} "
        f"false_wakes={false_wakes} false_turns={false_turns}"
    )


def synth_reference(seconds=4.0, seed=11, amplitude=2500.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    count = int(seconds * SPEECH_RATE)
    signal = np.convolve(
        rng.normal(0, 1, count), np.hanning(31) / np.hanning(31).sum(), mode="same"
    )
    envelope = 0.5 + 0.5 * np.sin(2 * np.pi * 2.3 * np.arange(count) / SPEECH_RATE) ** 2
    signal = signal * envelope / np.std(signal) * amplitude
    return np.clip(np.rint(signal), -24000, 24000).astype(np.int16)


def echo_impulse(delay_ms=180, gain=1.0):
    rate = SPEECH_RATE
    impulses = ((0, 0.65), (7, 0.22), (31, -0.14), (113, 0.08), (407, 0.04))
    impulse = np.zeros(int(delay_ms * rate / 1000) + 500, dtype=np.float32)
    for offset, weight in impulses:
        impulse[int(delay_ms * rate / 1000) + offset] = weight
    return impulse * gain


def protocol_interruptions(args) -> None:
    triggers = 0
    for trial in range(args.interruptions):
        reference = synth_reference(
            seconds=4.0, seed=20 + trial, amplitude=2500.0 + trial * 500.0
        )
        delay_ms = 150 + 20 * trial
        rng = np.random.default_rng(30 + trial)
        echo = fftconvolve(
            reference.astype(np.float32), echo_impulse(delay_ms)
        )[:len(reference)]
        human = np.convolve(
            rng.normal(0, 1, len(reference)),
            np.hanning(31) / np.hanning(31).sum(),
            mode="same",
        )
        human = human / np.std(human) * (900.0 + trial * 150.0)
        onset = 2.0 + trial * 0.05
        onset_sample = int(onset * SPEECH_RATE)
        mic = echo.astype(np.float32).copy()
        mic[onset_sample:onset_sample + SPEECH_RATE] += human[:SPEECH_RATE]
        mic = np.clip(np.rint(mic), -32768, 32767).astype(np.int16)
        playback = PlaybackReference()
        playback.start(reference.tobytes(), 0.0)
        canceller = EchoCanceller(playback)
        audio_now = [0.0]
        detector = BargeInDetector(clock=lambda: audio_now[0])
        reset_activity()
        event = None
        for start in range(0, len(mic) - SPEECH_BLOCK, SPEECH_BLOCK):
            frame = Frame(
                start, start / SPEECH_RATE,
                mic[start:start + SPEECH_BLOCK].tobytes(),
            )
            audio_now[0] = frame.end / SPEECH_RATE
            clean = canceller.process(frame)
            if not canceller.blocked and clean.pcm:
                observe_frame(clean.pcm)
            event = detector.feed(
                clean,
                echo_blocked=canceller.blocked,
                echo_threshold=canceller.barge_threshold() if not canceller.blocked else 0.0,
                threshold=current_threshold(),
            )
            if event is not None:
                break
        triggered = event is not None
        triggers += int(triggered)
        if triggered:
            detection = (event.detected_at - event.onset_at) * 1000.0
            onset_error = (event.onset_at - onset) * 1000.0
            print(
                f"interrupt trial={trial} trigger=1 detection_ms={detection:.1f} "
                f"onset_error_ms={onset_error:.1f} voiced_ms="
                f"{event.voiced_samples * 1000 / SPEECH_RATE:.0f} "
                f"buffered_frames={len(event.frames)} "
                f"bypass={canceller._bypass} suppression_db="
                f"{canceller.estimate_suppression_db}"
            )
        else:
            print(
                f"interrupt trial={trial} trigger=0 bypass={canceller._bypass} "
                f"suppression_db={canceller.estimate_suppression_db}"
            )
    print(f"interruptions triggered={triggers}/{args.interruptions}")


def find_name_end(model, pcm: np.ndarray) -> int | None:
    decoder = model.decoder(0)
    last = None
    for start in range(0, len(pcm), SPEECH_BLOCK):
        chunk = pcm[start:start + SPEECH_BLOCK]
        if not len(chunk):
            continue
        frame = Frame(start, start / SPEECH_RATE, chunk.astype("<i2").tobytes())
        transcript = decoder.feed(frame)
        for word in transcript.words:
            if normalize(word.text) == "джарвис":
                last = word.end
    transcript = decoder.finish()
    for word in transcript.words:
        if normalize(word.text) == "джарвис":
            last = word.end
    return last


def paused_fixture(piper, model, phrase: str, pause_ms: int) -> np.ndarray:
    base = fixture(piper.voice, phrase, 1.0, False)
    name_end = find_name_end(model, base)
    if name_end is None:
        raise RuntimeError("Wake word was not found in the synthetic fixture")
    pause = np.zeros(SPEECH_RATE * pause_ms // 1000, dtype="<i2")
    return np.concatenate((base[:name_end], pause, base[name_end:]))


def compare_gap(config, model, piper) -> None:
    continuous = fixture(piper.voice, CONTINUOUS, 1.0, False)
    paused = None
    try:
        paused = paused_fixture(piper, model, CONTINUOUS, 300)
    except RuntimeError as error:
        print(f"gap paused_fixture_error={error}")
    for gap in (250, 350, 500):
        trial_config = replace(config, continuation_gap_ms=gap)
        outcomes = []
        waits = []
        for pcm, expected in ((continuous, EXPECTED_CONTINUOUS),
                              (paused, EXPECTED_CONTINUOUS)):
            if pcm is None:
                continue
            reset_activity()
            observed, _ = replay_pcm(model, trial_config, pcm)
            outcomes.append(observed == [expected])
            if observed and observed[0].timing is not None:
                timing = observed[0].timing
                if timing.name_end is not None and timing.endpoint_audio is not None:
                    waits.append((timing.endpoint_audio - timing.name_end) * 1000.0)
        print(
            f"gap_ms={gap} continuous_match={outcomes[0] if len(outcomes) > 0 else False} "
            f"paused300_match={outcomes[1] if len(outcomes) > 1 else False} "
            f"endpoint_wait_ms={summary(waits)}"
        )


def compare_block(config, model, piper) -> None:
    base_cache: dict[tuple[str, float], np.ndarray] = {}
    for frame_ms in (20, 40, 80):
        frame_samples = SPEECH_RATE * frame_ms // 1000
        matched = 0
        total = 0
        delays = []
        for condition, noise_rms, gain in (("quiet", 0.0, 1.0),
                                           ("moderate", 250.0, 1.0)):
            for trial, speed in enumerate(SPEEDS):
                key = (CONTINUOUS, speed)
                if key not in base_cache:
                    base_cache[key] = fixture(piper.voice, CONTINUOUS, speed, False)
                pcm = make_pcm(
                    piper, CONTINUOUS, speed=speed, noise_rms=noise_rms,
                    seed=700 + trial, gain=gain, base=base_cache[key],
                )
                reset_activity()
                observed, collector = replay_pcm(
                    model, config, pcm, frame_samples=frame_samples
                )
                matched += int(observed == [EXPECTED_CONTINUOUS]
                               and len(collector.named("WAKE")) == 1)
                total += 1
                for wake in collector.named("WAKE"):
                    if "confirm_delay_ms" in wake:
                        delays.append(float(wake["confirm_delay_ms"]))
        print(
            f"frame_ms={frame_ms} matched={matched}/{total} "
            f"confirm_delay_ms={summary(delays)}"
        )


class WordProvider:
    def __init__(self, text: str, *, delay_s: float = 0.02):
        self.parts = tuple(word + " " for word in text.split())
        self.delay_s = delay_s

    async def stream(self, messages, cancel):
        for part in self.parts:
            if cancel.is_set():
                return
            yield part
            await asyncio.sleep(self.delay_s)

    async def close(self) -> None:
        return None


def compare_phrase(config, piper) -> None:
    text = (
        "Я расскажу короткую историю о старом маяке на краю скалы, "
        "который каждую ночь зажигал огонь для кораблей и помогал им найти дорогу домой."
    )
    for max_chars in (320, 120, 60):
        rows = []
        for _ in range(3):
            timeline = TurnTiming(kind="question")
            collector = Collector()
            output = LocalSpeechOutput(
                piper, SimulatedPlayer(device_ms=30.0, setup_ms=2.0, realtime=False)
            )
            provider = WordProvider(text)

            async def speak(phrase: str):
                return await output.speak(phrase, timeline=timeline)

            async def run():
                with contextlib.redirect_stdout(io.StringIO()):
                    await stream_answer(
                        provider,
                        [{"role": "system", "content": "P"}, {"role": "user", "content": "Q"}],
                        asyncio.Event(), speak, collector, show_dialogue=False,
                        timeline=timeline, phrase_max_chars=max_chars,
                    )
                await output.close()
                timeline.emit(collector)

            asyncio.run(run())
            fields = collector.named("LATENCY")
            rows.append(fields[-1] if fields else {})
        values = [float(row["request_to_audible_ms"]) for row in rows
                  if "request_to_audible_ms" in row]
        first_phrase = [
            float((row["request_to_first_delta_ms"] + row["first_delta_to_first_phrase_ms"]))
            for row in rows
            if "request_to_first_delta_ms" in row and "first_delta_to_first_phrase_ms" in row
        ]
        print(
            f"phrase_max_chars={max_chars} first_phrase_ms={summary(first_phrase)} "
            f"request_to_audible_ms={summary(values)}"
        )


def compare_warm(config, model, piper, args) -> None:
    config = replace(config, show_dialogue=False)
    pcm = make_pcm(piper, CONTINUOUS, speed=1.0, noise_rms=0.0, seed=1)
    rows = []
    for index in range(args.repeats + 1):
        status, collector = asyncio.run(run_pipeline(
            config, model, piper, pcm, QUESTION_PARTS,
            device_ms=30.0, setup_ms=2.0, delta_ms=0.0, realtime=True,
        ))
        events = collector.named("LATENCY")
        if events:
            rows.append((index, events[-1]))
    if not rows:
        print("warm no_latency_event")
        return
    first = rows[0][1]
    warm = rows[1:] or rows
    print("warm first_request_to_audible_ms="
          f"{first.get('request_to_audible_ms')} "
          f"first_name_end_to_audible_ms={first.get('name_end_to_audible_ms')}")
    for key in ("request_to_audible_ms", "first_phrase_to_audible_ms",
                "first_phrase_to_first_pcm_ms", "name_end_to_audible_ms"):
        values = [float(fields[key]) for _, fields in warm if key in fields]
        print(f"warm {key}: {summary(values)}")


def compare_mode(args, config, model, piper) -> int:
    factors = {
        "gap": lambda: compare_gap(config, model, piper),
        "block": lambda: compare_block(config, model, piper),
        "phrase": lambda: compare_phrase(config, piper),
        "warm": lambda: compare_warm(config, model, piper, args),
    }
    selected = ("gap", "block", "phrase", "warm") if args.factor == "all" else (args.factor,)
    for factor in selected:
        print(f"comparison factor={factor}")
        factors[factor]()
    return 0


def protocol_mode(args) -> int:
    config, model, piper, vosk_ms, piper_ms = load_models()
    config = replace(config, show_dialogue=False)
    print(f"model_load_vosk_ms={vosk_ms:.1f} model_load_piper_ms={piper_ms:.1f}")
    if args.protocol_part in ("recall", "all"):
        protocol_recall(config, model, piper, args)
    if args.protocol_part in ("false", "all"):
        protocol_false_wakes(config, model, piper, args.false_seconds)
    if args.protocol_part in ("interrupt", "all"):
        protocol_interruptions(args)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)

    latency = sub.add_parser("latency", help="Measure integrated pipeline stages offline")
    latency.add_argument("--pattern", choices=("isolated", "continuous", "both"),
                         default="both")
    latency.add_argument("--repeats", type=int, default=5)
    latency.add_argument("--device-ms", type=float, default=30.0)
    latency.add_argument("--setup-ms", type=float, default=2.0)
    latency.add_argument("--delta-ms", type=float, default=0.0)
    latency.add_argument("--speed", type=float, default=1.0)
    latency.add_argument("--noise", type=float, default=0.0)
    latency.add_argument("--seed", type=int, default=1)
    latency.add_argument("--gain", type=float, default=1.0)
    latency.set_defaults(handler=latency_mode)

    resources = sub.add_parser("resources", help="Measure warmed idle CPU and process-tree memory")
    resources.add_argument("--idle-seconds", type=float, default=60.0)
    resources.add_argument("--active-seconds", type=float, default=10.0)
    resources.set_defaults(handler=resources_mode)

    protocol = sub.add_parser("protocol", help="Run offline MVP protocol repetitions")
    protocol.add_argument("--protocol-part", choices=("recall", "false", "interrupt", "all"),
                          default="all")
    protocol.add_argument("--trials", type=int, default=5)
    protocol.add_argument("--false-seconds", type=float, default=600.0)
    protocol.add_argument("--interruptions", type=int, default=5)
    protocol.set_defaults(handler=protocol_mode)

    compare = sub.add_parser("compare", help="Compare one adjustment at a time offline")
    compare.add_argument("--factor", choices=("gap", "block", "phrase", "warm", "all"),
                         default="all")
    compare.add_argument("--repeats", type=int, default=5)
    compare.set_defaults(handler=None)

    args = parser.parse_args()
    if args.mode == "compare":
        config, model, piper, vosk_ms, piper_ms = load_models()
        print(f"model_load_vosk_ms={vosk_ms:.1f} model_load_piper_ms={piper_ms:.1f}")
        return compare_mode(args, config, model, piper)
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())

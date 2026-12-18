"""Bounded local male synthesis and cancellable shared-WASAPI rendering."""

from __future__ import annotations

import asyncio
import json
import math
import time
from dataclasses import dataclass
from pathlib import Path

from .audio import AudioUnavailable, DEVICE_RATE, SPEECH_RATE, wasapi_device

MAX_RENDER_SECONDS = 20
MAX_PHRASE_CHARS = 320

ERROR_PHRASES = {
    "offline": "Нет связи. Проверь интернет и позови меня снова.",
    "timeout": "Ответ занял слишком много времени. Позови меня снова.",
    "quota": "Доступный лимит исчерпан. Попробуй позже.",
    "authorization": "Ключ DeepSeek не принят. Задай новый ключ командой --set-deepseek-key.",
    "credentials": "Ключ DeepSeek не найден. Задай его командой --set-deepseek-key.",
    "balance": "Баланс DeepSeek исчерпан. Пополни его вручную и позови меня снова.",
    "rate_limit": "Слишком много запросов. Подожди немного и позови меня снова.",
    "server": "Сервер временно недоступен. Попробуй позже.",
    "protocol": "Ответ пришёл в неожиданном виде. Позови меня снова.",
    "request": "Сервис отклонил запрос. Проверь настройки и позови меня снова.",
    "plan_setup": "Для входа через ChatGPT нужны зависимости из requirements-s0.txt.",
    "plan_authorization": "Подключение к ChatGPT недоступно. Проверь доступ или войди снова через Jarvis.",
    "plan_limit": "Достигнут лимит подписки ChatGPT. Проверь раздел Usage или попробуй позже.",
    "input": "Микрофон недоступен. Проверь подключение и разрешения Windows.",
    "music_unavailable": "Не удалось выполнить команду в Яндекс Музыке.",
    "music_unconfirmed": "Не удалось подтвердить действие в Яндекс Музыке.",
}


def resample_pcm(samples, source: int, target: int):
    import numpy as np
    from scipy.signal import resample_poly

    divisor = math.gcd(source, target)
    converted = resample_poly(samples.astype(np.float32), target // divisor, source // divisor)
    return np.clip(np.rint(converted), -32768, 32767).astype("<i2")


class PiperSynthesizer:
    def __init__(self, path: Path):
        import onnxruntime as ort
        from piper import PiperVoice
        from piper.config import PiperConfig

        config = PiperConfig.from_dict(
            json.loads(path.with_suffix(".onnx.json").read_text(encoding="utf-8"))
        )
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.enable_cpu_mem_arena = False
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        session = ort.InferenceSession(str(path), sess_options=options,
                                       providers=["CPUExecutionProvider"])
        self.voice = PiperVoice(session, config)

    def render(self, text: str) -> bytes:
        if len(text) > MAX_PHRASE_CHARS:
            raise ValueError("Phrase exceeds the synthesis size limit")
        pcm = bytearray()
        for chunk in self.voice.synthesize(text):
            maximum = DEVICE_RATE * MAX_RENDER_SECONDS * 2
            size = math.ceil(len(chunk.audio_int16_array) * DEVICE_RATE / chunk.sample_rate) * 2
            if len(pcm) + size > maximum:
                raise ValueError("Phrase exceeds the render duration limit")
            pcm.extend(resample_pcm(chunk.audio_int16_array, chunk.sample_rate, DEVICE_RATE).tobytes())
        return bytes(pcm)


class WasapiPlayer:
    supports_timing = True

    def __init__(self, driver, telemetry, reference=None, *, device: int | None = None,
                 keep_open: bool = False):
        self._driver = driver
        self._telemetry = telemetry
        self._reference = reference
        self._device = device
        self._keep_open = keep_open
        self._idle = asyncio.Event()
        self._idle.set()
        self._stop = False
        self._stream = None
        self._render: _Render | None = None

    def _close_stream(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.close()
            except self._driver.PortAudioError:
                pass

    def _callback(self, buffer, frames, timing, status) -> None:
        plan = self._render
        if plan is None or plan.offset >= len(plan.pcm):
            buffer[:] = bytes(frames * 2)
            return
        count = min(frames * 2, len(plan.pcm) - plan.offset)
        buffer[:count] = plan.pcm[plan.offset:plan.offset + count]
        if count < frames * 2:
            buffer[count:] = bytes(frames * 2 - count)
        if plan.started_at is None:
            callback_at = time.monotonic()
            delay = max(0.0, timing.outputBufferDacTime - timing.currentTime)
            plan.callback_at = callback_at
            plan.started_at = callback_at + delay
            if plan.timeline is not None:
                if plan.timeline.playback_submit is None:
                    plan.timeline.playback_submit = plan.submit_at
                if plan.timeline.playback_callback is None:
                    plan.timeline.playback_callback = callback_at
                if plan.timeline.audible_start is None:
                    plan.timeline.audible_start = plan.started_at
                    plan.timeline.device_latency = delay
            if self._reference is not None and plan.reference_pcm is not None:
                plan.reference_entry = self._reference.start(
                    plan.reference_pcm, plan.started_at
                )
        plan.disruptions += int(bool(status.output_underflow or status.output_overflow))
        plan.offset += count
        if plan.offset >= len(plan.pcm):
            plan.finished = True

    def prepare(self, *, prewarm: bool = True) -> None:
        """Open the output stream before text is ready so its setup overlaps the reply."""
        if self._stream is not None and self._stream.active:
            return
        self._close_stream()
        started = time.monotonic()
        stream = None
        try:
            stream = self._driver.RawOutputStream(
                device=(
                    self._device if self._device is not None
                    else wasapi_device(self._driver, "output")
                ), samplerate=DEVICE_RATE,
                channels=1, dtype="int16", callback=self._callback,
                extra_settings=self._driver.WasapiSettings(exclusive=False),
                prime_output_buffers_using_stream_callback=True)
            stream.start()
        except self._driver.PortAudioError:
            if stream is not None:
                try:
                    stream.close()
                except self._driver.PortAudioError:
                    pass
            raise AudioUnavailable("WASAPI output unavailable") from None
        self._stream = stream
        if prewarm:
            self._telemetry.event(
                "PLAYBACK_PREWARM",
                prepare_ms=f"{(time.monotonic() - started) * 1000:.1f}",
            )

    async def play(self, pcm: bytes, *, timeline=None, on_start=None) -> bool:
        if not pcm:
            return True
        if len(pcm) % 2 or len(pcm) > DEVICE_RATE * MAX_RENDER_SECONDS * 2:
            raise ValueError("Invalid playback buffer size")
        if not self._idle.is_set():
            raise RuntimeError("Playback is already active")
        self._idle.clear()
        self._stop = False
        submit_at = time.monotonic()
        drained = False
        reference_pcm = None
        if self._reference is not None:
            import numpy as np

            reference_samples = resample_pcm(
                np.frombuffer(pcm, dtype="<i2"), DEVICE_RATE, SPEECH_RATE
            )
            reference_pcm = reference_samples.astype("<i2").tobytes()
        plan = _Render(pcm, timeline, submit_at, reference_pcm)
        stream = None
        try:
            self.prepare(prewarm=False)
            stream = self._stream
            self._render = plan
            deadline = time.monotonic() + len(pcm) / (DEVICE_RATE * 2) + 3
            while not self._stop:
                if not plan.announced and plan.started_at is not None:
                    plan.announced = True
                    self._telemetry.event(
                        "PLAYBACK_START",
                        dac_monotonic=f"{plan.started_at:.6f}",
                        submit_monotonic=f"{plan.submit_at:.6f}",
                        callback_monotonic=f"{plan.callback_at:.6f}",
                        setup_ms=f"{(plan.callback_at - plan.submit_at) * 1000:.1f}",
                        device_ms=f"{(plan.started_at - plan.callback_at) * 1000:.1f}",
                    )
                if on_start is not None and plan.started_at is not None:
                    remaining = plan.started_at - time.monotonic()
                    if remaining > 0:
                        await asyncio.sleep(min(remaining, 0.01))
                        continue
                    if not plan.disruptions:
                        on_start()
                    on_start = None
                if plan.finished:
                    if plan.disruptions:
                        raise AudioUnavailable("WASAPI output interrupted")
                    drained = True
                    drain_at = time.monotonic()
                    if timeline is not None:
                        if timeline.first_drain is None:
                            timeline.first_drain = drain_at
                        timeline.drain = drain_at
                    self._telemetry.event(
                        "PLAYBACK_DRAIN", frames=plan.offset // 2,
                        drain_monotonic=f"{drain_at:.6f}",
                    )
                    return True
                if self._stop:
                    return False
                if (time.monotonic() >= deadline
                        or (plan.offset < len(pcm) and not stream.active)):
                    raise AudioUnavailable("WASAPI output stopped")
                await asyncio.sleep(0.01)
            return False
        except self._driver.PortAudioError:
            raise AudioUnavailable("WASAPI output unavailable") from None
        finally:
            self._render = None
            if stream is not None and not drained:
                try:
                    stream.abort()
                except self._driver.PortAudioError:
                    pass
            if not (drained and self._keep_open):
                self._close_stream()
            if self._reference is not None and plan.reference_entry is not None:
                self._reference.finish(
                    plan.reference_entry,
                    None if drained else time.monotonic(),
                )
            if self._stop:
                self._telemetry.event(
                    "PLAYBACK_STOP", stop_monotonic=f"{time.monotonic():.6f}"
                )
            self._idle.set()

    async def stop(self) -> None:
        self._stop = True
        if self._render is None:
            self._close_stream()
        await self._idle.wait()


@dataclass
class _Render:
    pcm: bytes
    timeline: object | None
    submit_at: float
    reference_pcm: bytes | None
    offset: int = 0
    started_at: float | None = None
    callback_at: float | None = None
    disruptions: int = 0
    finished: bool = False
    announced: bool = False
    reference_entry: object | None = None


class LocalSpeechOutput:
    supports_timing = True
    supports_start_notification = True

    def __init__(self, synthesizer, player: WasapiPlayer, *, prepared: dict[str, bytes] | None = None):
        self._synthesizer = synthesizer
        self._prepared = dict(prepared or {})
        self._player = player
        self._lock = asyncio.Lock()
        self._generation = 0
        self._synthesis_tasks: set[asyncio.Task] = set()

    async def prepare(self) -> None:
        prepare = getattr(self._player, "prepare", None)
        if not callable(prepare):
            return
        try:
            prepare()
        except (AudioUnavailable, ValueError):
            return

    async def speak(self, text: str, *, timeline=None, on_start=None) -> bool:
        generation = self._generation
        async with self._lock:
            if generation != self._generation:
                return False
            pcm = self._prepared.get(text)
            if pcm is None:
                synthesis = asyncio.create_task(asyncio.to_thread(self._synthesizer.render, text))
                self._synthesis_tasks.add(synthesis)
                synthesis.add_done_callback(self._synthesis_done)
                # Cancellation leaves the synthesis thread to finish in the background.
                pcm = await asyncio.shield(synthesis)
            if timeline is not None and timeline.first_pcm is None:
                timeline.first_pcm = time.monotonic()
            if generation == self._generation:
                if getattr(self._player, "supports_timing", False):
                    options = {"timeline": timeline}
                    if on_start is not None:
                        options["on_start"] = on_start
                    played = await self._player.play(pcm, **options)
                else:
                    played = await self._player.play(pcm)
                return bool(played)
            return False

    def _synthesis_done(self, task: asyncio.Task) -> None:
        self._synthesis_tasks.discard(task)
        if not task.cancelled():
            try:
                task.exception()
            except Exception:
                pass

    async def stop(self) -> None:
        self._generation += 1
        await self._player.stop()

    async def close(self) -> None:
        await self.stop()
        pending = list(self._synthesis_tasks)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        async with self._lock:
            pass

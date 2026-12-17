"""Bounded shared-WASAPI capture and sample-clock PCM frames."""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass
from queue import Empty, Full, Queue

DEVICE_RATE = 48_000
SPEECH_RATE = 16_000
FRAME_MS = 20
DEVICE_BLOCK = DEVICE_RATE * FRAME_MS // 1000
SPEECH_BLOCK = SPEECH_RATE * FRAME_MS // 1000
CAPTURE_QUEUE_FRAMES = 2_000 // FRAME_MS


class AudioUnavailable(RuntimeError):
    """The local audio device or its stream is unavailable."""


@dataclass(frozen=True)
class Frame:
    start: int
    at: float
    pcm: bytes
    discontinuity: bool = False

    @property
    def end(self) -> int:
        return self.start + len(self.pcm) // 2

    def slice(self, start: int, end: int) -> Frame:
        if not self.start <= start <= end <= self.end:
            raise ValueError("Slice outside audio frame")
        offset = start - self.start
        return Frame(start, self.at + offset / SPEECH_RATE,
                     self.pcm[offset * 2:(end - self.start) * 2])


def wasapi_device(driver, direction: str) -> int:
    for api in driver.query_hostapis():
        if "WASAPI" in api["name"]:
            device = api[f"default_{direction}_device"]
            if device >= 0:
                return device
    raise AudioUnavailable(f"WASAPI {direction} unavailable")


def resolve_wasapi_device(
    driver,
    direction: str,
    *,
    index: int | None = None,
    name: str | None = None,
    prefer_builtin: bool = False,
) -> int:
    """Resolve an explicit index/name or a stable built-in WASAPI endpoint."""
    if index is not None:
        return index
    hostapis = driver.query_hostapis()
    devices = driver.query_devices()
    candidates: list[tuple[int, str]] = []
    for device_index, device in enumerate(devices):
        hostapi = hostapis[device["hostapi"]]
        if "WASAPI" not in hostapi["name"]:
            continue
        channels = device[
            "max_input_channels" if direction == "input" else "max_output_channels"
        ]
        if channels <= 0:
            continue
        candidates.append((device_index, device["name"]))
    if name is not None:
        needle = name.casefold()
        for device_index, device_name in candidates:
            if needle in device_name.casefold():
                return device_index
        raise AudioUnavailable(f"WASAPI {direction} matching '{name}' unavailable")
    if prefer_builtin:
        excluded = ("наушник", "headphone", "головной телефон", "headset")
        builtin = [
            (device_index, device_name)
            for device_index, device_name in candidates
            if not any(word in device_name.casefold() for word in excluded)
        ]
        preferred = (
            ("микрофон", "microphone", "intel")
            if direction == "input" else ("динамик", "speaker", "realtek")
        )
        for device_index, device_name in builtin:
            if any(word in device_name.casefold() for word in preferred):
                return device_index
        if builtin:
            return builtin[0][0]
        raise AudioUnavailable(f"Built-in WASAPI {direction} unavailable")
    return wasapi_device(driver, direction)


class Downsampler:
    """Carry a causal low-pass filter across callback boundaries."""

    def __init__(self):
        import numpy as np
        from scipy.signal import firwin, lfilter

        self.np = np
        self.filter = lfilter
        self.taps = firwin(61, 7000, fs=DEVICE_RATE)
        self.reset()

    def reset(self) -> None:
        self.history = self.np.zeros(len(self.taps) - 1)

    def convert(self, pcm: bytes) -> bytes:
        samples = self.np.frombuffer(pcm, dtype="<i2")
        filtered, self.history = self.filter(self.taps, [1.0], samples, zi=self.history)
        return self.np.clip(self.np.rint(filtered[::3]), -32768, 32767).astype("<i2").tobytes()


class WasapiInput:
    """The callback only copies fixed-size frames to a bounded queue."""

    def __init__(self, driver, *, capacity: int = CAPTURE_QUEUE_FRAMES, monotonic=time.monotonic,
                 device: int | None = None):
        if capacity < 1:
            raise ValueError("Capture queue needs a positive capacity")
        self.driver = driver
        self.monotonic = monotonic
        self.device = device
        self._queue: Queue[Frame] = Queue(maxsize=capacity)
        self._converter = Downsampler()
        self._stream = None
        self._cursor = 0
        self._anchor = None
        self._broken = False
        self._expected: int | None = 0
        self._callbacks = 0
        self._host_overflows = 0
        self._unexpected_blocks = 0
        self._queue_drops = 0
        self._queue_peak = 0
        self._last_callback: float | None = None
        self._longest_callback_gap = 0.0

    def _callback(self, pcm, frames, timing, status) -> None:
        now = self.monotonic()
        if self._last_callback is not None:
            self._longest_callback_gap = max(self._longest_callback_gap, now - self._last_callback)
        self._last_callback = now
        self._callbacks += 1
        overflow = bool(status.input_overflow)
        self._host_overflows += overflow
        start = self._cursor
        self._cursor = start + frames // 3
        if frames != DEVICE_BLOCK:
            self._unexpected_blocks += 1
            self._broken = True
            return
        adc_age = timing.currentTime - timing.inputBufferAdcTime
        adc_time = now - adc_age if math.isfinite(adc_age) and adc_age >= 0 else now
        if self._anchor is None or overflow:
            anchor = adc_time - start / SPEECH_RATE
            self._anchor = anchor if self._anchor is None else max(self._anchor, anchor)
        frame = Frame(start, self._anchor + start / SPEECH_RATE, bytes(pcm),
                      self._broken or overflow)
        try:
            self._queue.put_nowait(frame)
        except Full:
            self._queue_drops += 1
            self._broken = True
        else:
            self._broken = False

    def open(self) -> None:
        try:
            device = (
                self.device
                if self.device is not None
                else wasapi_device(self.driver, "input")
            )
            self._stream = self.driver.RawInputStream(
                device=device, samplerate=DEVICE_RATE,
                blocksize=DEVICE_BLOCK, channels=1, dtype="int16",
                extra_settings=self.driver.WasapiSettings(exclusive=False), callback=self._callback)
            self._stream.start()
        except (self.driver.PortAudioError, AudioUnavailable):
            self.close()
            raise AudioUnavailable("WASAPI input unavailable") from None

    async def read(self) -> Frame:
        while self._stream is not None:
            try:
                if not self._stream.active:
                    break
            except self.driver.PortAudioError:
                break
            try:
                frame = self._queue.get_nowait()
            except Empty:
                await asyncio.sleep(0.005)
                continue
            self._queue_peak = max(self._queue_peak, min(self._queue.maxsize, self._queue.qsize() + 1))
            broken = self._expected is not None and (
                frame.discontinuity or frame.start != self._expected
            )
            self._expected = frame.start + SPEECH_BLOCK
            if broken:
                self._converter.reset()
            return Frame(frame.start, frame.at, self._converter.convert(frame.pcm), broken)
        raise AudioUnavailable("WASAPI input stopped")

    def capture_stats(self) -> dict[str, int | float]:
        """Return counters and callback timings, preferably after closing the stream."""
        return {
            "callbacks": self._callbacks,
            "host_overflows": self._host_overflows,
            "unexpected_blocks": self._unexpected_blocks,
            "queue_drops": self._queue_drops,
            "queue_peak_frames": self._queue.maxsize if self._queue_drops else self._queue_peak,
            "longest_callback_gap_ms": round(self._longest_callback_gap * 1000, 1),
        }

    def close(self) -> None:
        stream, self._stream = self._stream, None
        try:
            if stream is not None:
                stream.close()
        except self.driver.PortAudioError:
            pass
        self.discard_pending()

    def discard_pending(self) -> None:
        self._expected = None
        self._converter.reset()
        while True:
            try:
                self._queue.get_nowait()
            except Empty:
                return

"""Playback-reference echo control and local barge-in detection."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import dataclass

from .audio import Frame, SPEECH_RATE

ECHO_SAMPLE_RATE = SPEECH_RATE


@dataclass
class _ReferenceEntry:
    identifier: int
    pcm: bytes
    start: float
    end: float
    open: bool = True


class PlaybackReference:
    """A timeline of recently rendered PCM, shared by the player and echo control.

    The player publishes the same 16 kHz mono int16 samples that it renders and
    the estimated DAC start time.  Entries are kept briefly after the end of a
    phrase so that delayed room echo can still be cancelled.
    """

    def __init__(self, *, rate: int = ECHO_SAMPLE_RATE, keep_seconds: float = 6.0):
        if rate < 1 or keep_seconds <= 0:
            raise ValueError("Invalid playback reference bounds")
        self._rate = rate
        self._keep_seconds = keep_seconds
        self._lock = threading.Lock()
        self._entries: list[_ReferenceEntry] = []
        self._next_identifier = 0
        self._latest_end = 0.0

    def _prune_locked(self, now: float) -> None:
        limit = now - self._keep_seconds
        self._entries = [
            entry for entry in self._entries
            if entry.open or entry.end > limit
        ]

    def start(self, pcm16: bytes, dac_start: float) -> int:
        duration = (len(pcm16) // 2) / self._rate
        with self._lock:
            identifier = self._next_identifier
            self._next_identifier += 1
            entry = _ReferenceEntry(identifier, bytes(pcm16), dac_start, dac_start + duration)
            self._entries.append(entry)
            self._latest_end = max(self._latest_end, entry.end)
            self._prune_locked(dac_start)
            return identifier

    def finish(self, identifier: int, dac_end: float | None = None) -> None:
        with self._lock:
            for entry in self._entries:
                if entry.identifier != identifier:
                    continue
                entry.open = False
                if dac_end is not None:
                    entry.end = max(entry.start, min(entry.end, dac_end))
                self._latest_end = max(entry.end for entry in self._entries) if self._entries else entry.end
                break
            self._prune_locked(self._latest_end)

    def latest_end(self) -> float:
        with self._lock:
            return self._latest_end

    def overlaps(self, start_time: float, end_time: float) -> bool:
        with self._lock:
            return any(
                entry.start < end_time and entry.end > start_time
                for entry in self._entries
            )

    def extract(self, start_time: float, count: int):
        """Return float32 samples whose first sample starts at start_time."""
        if count < 1:
            raise ValueError("Sample count must be positive")
        import numpy as np

        output = np.zeros(count, dtype=np.float32)
        with self._lock:
            entries = list(self._entries)
        for entry in entries:
            base = int(round((start_time - entry.start) * self._rate))
            available = (entry.end - entry.start) * self._rate
            maximum = min(
                len(entry.pcm) // 2,
                max(0, int(math.ceil(available - 1e-6))),
            )
            first = max(0, -base)
            last = min(count, maximum - base)
            if last <= first:
                continue
            data = np.frombuffer(entry.pcm, dtype="<i2")
            output[first:last] = data[base + first:base + last]
        return output


class EchoCanceller:
    """Echo subtraction using a short least-squares model of the room path.

    The bulk device/room delay is found by normalized cross-correlation of the
    microphone against the playback reference.  Then a short Wiener filter is
    estimated from an echo-only window and frozen, so concurrent user speech
    is not learned as echo.  Before that estimate exists, ``blocked`` asks the
    barge-in detector to wait instead of risking a false trigger.  The residual
    preserves the user's voice while removing the assistant's output.
    """

    def __init__(
        self,
        reference: PlaybackReference | None = None,
        *,
        rate: int = ECHO_SAMPLE_RATE,
        filter_ms: int = 64,
        max_delay_ms: int = 600,
        margin_ms: int = 10,
        estimate_ms: int = 500,
        delay_window_ms: int = 150,
        history_ms: int = 2500,
        min_correlation: float = 0.1,
        bypass_correlation: float = 0.05,
        bypass_wait_ms: int = 900,
        bypass_exit_correlation: float = 0.5,
        bypass_probe_ms: int = 500,
        regularization: float = 1e-5,
        minimum_suppression_db: float = 20.0,
        fallback_suppression_db: float = 6.0,
        fallback_wait_seconds: float = 2.5,
        clock=time.monotonic,
    ):
        if rate < 1 or filter_ms < 1 or max_delay_ms < 0 or estimate_ms < 50:
            raise ValueError("Invalid echo control bounds")
        if delay_window_ms < 40 or history_ms < estimate_ms + delay_window_ms:
            raise ValueError("Invalid echo control windows")
        if not 0 < regularization < 1 or minimum_suppression_db < 0:
            raise ValueError("Invalid echo control settings")
        if bypass_correlation < 0 or bypass_wait_ms < 0:
            raise ValueError("Invalid echo bypass settings")
        if bypass_exit_correlation < 0 or bypass_probe_ms < 100:
            raise ValueError("Invalid echo bypass probe settings")
        if fallback_suppression_db < 0 or fallback_wait_seconds < 0:
            raise ValueError("Invalid echo fallback settings")
        self.reference = reference
        self._rate = rate
        self._filter_length = max(1, rate * filter_ms // 1000)
        self._max_delay = max(0, rate * max_delay_ms // 1000)
        self._margin = max(0, rate * margin_ms // 1000)
        self._estimate_samples = max(1, rate * estimate_ms // 1000)
        self._delay_window = max(1, rate * delay_window_ms // 1000)
        self._history_limit = max(1, rate * history_ms // 1000)
        self._min_correlation = min_correlation
        self._bypass_correlation = bypass_correlation
        self._bypass_needed = max(1, rate * bypass_wait_ms // 1000)
        self._bypass_exit_correlation = bypass_exit_correlation
        self._bypass_probe = max(1, rate * bypass_probe_ms // 1000)
        self._regularization = regularization
        self._minimum_suppression_db = minimum_suppression_db
        self._fallback_suppression_db = fallback_suppression_db
        self._fallback_wait_seconds = fallback_wait_seconds
        self._clock = clock

        self._np = None
        self._weights = None
        self._delay: int | None = None
        self._ready = False
        self._pending_weights = None
        self._validation_mic_energy = 0.0
        self._validation_residual_energy = 0.0
        self._validation_reference_power = 0.0
        self._validation_samples = 0
        self._pending_from: float | None = None
        self._validate_samples = max(1, rate * 150 // 1000)
        self._echo_ratio: float | None = None
        self._bypass = False
        self._last_delay_attempt = -math.inf
        self._last_estimate_attempt = -math.inf
        self._last_bypass_check = -math.inf
        self._delay_found_at: float | None = None
        self._first_echo_at: float | None = None
        self._mic_history: deque[tuple[float, object]] = deque()
        self._history_samples = 0
        self._expected_start: int | None = None

        self.blocked = False
        self.mic_rms = 0.0
        self.reference_rms = 0.0
        self.residual_rms = 0.0
        self.delay_ms: float | None = None
        self.last_correlation = 0.0
        self.estimate_suppression_db: float | None = None
        self.residual_frames = 0
        self.total_frames = 0

    def _numpy(self):
        if self._np is None:
            import numpy as np
            from scipy.linalg import solve_toeplitz

            self._np = (np, solve_toeplitz)
        return self._np

    def reset(self) -> None:
        self._weights = None
        self._delay = None
        self._ready = False
        self._pending_weights = None
        self._validation_mic_energy = 0.0
        self._validation_residual_energy = 0.0
        self._validation_reference_power = 0.0
        self._validation_samples = 0
        self._pending_from = None
        self._echo_ratio = None
        self._bypass = False
        self._last_delay_attempt = -math.inf
        self._last_estimate_attempt = -math.inf
        self._last_bypass_check = -math.inf
        self._delay_found_at = None
        self._first_echo_at = None
        self._mic_history.clear()
        self._history_samples = 0
        self._expected_start = None
        self.blocked = False
        self.delay_ms = None
        self.last_correlation = 0.0
        self.estimate_suppression_db = None

    def suppression_db(self) -> float:
        if self.mic_rms <= 1.0 or self.residual_rms <= 1.0:
            return 0.0
        return max(0.0, 20.0 * math.log10(self.mic_rms / self.residual_rms))

    @property
    def state(self) -> str:
        if self._bypass:
            return "bypass"
        if self._ready:
            return "filter"
        if self.blocked:
            return "blocked"
        return "idle"

    @property
    def echo_ratio(self) -> float | None:
        return self._echo_ratio

    def barge_threshold(self, factor: float = 2.0) -> float:
        if not self._ready or self._echo_ratio is None:
            return 0.0
        return factor * self._echo_ratio * self.reference_rms

    def _clear_history(self) -> None:
        self._mic_history.clear()
        self._history_samples = 0
        self._first_echo_at = None

    def _remember(self, start_time: float, samples) -> None:
        self._mic_history.append((start_time, samples))
        self._history_samples += len(samples)
        while self._mic_history and self._history_samples > self._history_limit:
            _, old = self._mic_history.popleft()
            self._history_samples -= len(old)

    def _tail_samples(self, count: int):
        np, _ = self._numpy()
        remaining = count
        chunks = []
        for start, samples in reversed(self._mic_history):
            take = min(remaining, len(samples))
            chunk_start = start + (len(samples) - take) / self._rate
            chunks.append((chunk_start, samples[len(samples) - take:]))
            remaining -= take
            if remaining == 0:
                break
        if remaining:
            return None, None
        chunks.reverse()
        return chunks[0][0], np.concatenate([chunk for _, chunk in chunks]).astype(np.float32)

    def _correlation_probe(self, sample_count: int | None = None):
        np, _ = self._numpy()
        count = self._delay_window if sample_count is None else sample_count
        if self._history_samples < count or self.reference is None:
            return None
        t_start, mic = self._tail_samples(count)
        if mic is None:
            return None
        reference = self.reference.extract(
            t_start - self._max_delay / self._rate, len(mic) + self._max_delay
        ).astype(np.float64)
        mic64 = mic.astype(np.float64)
        mic_energy = float(np.dot(mic64, mic64))
        window = len(mic64)
        energies = np.concatenate(([0.0], np.cumsum(reference ** 2)))
        local_energy = energies[window:] - energies[:-window]
        valid = local_energy >= window * 30.0 ** 2
        reference_loud = bool(np.any(valid))
        if mic_energy < window * 30.0 ** 2 or not reference_loud:
            return None, 0.0, reference_loud, False
        size = 1
        while size < len(reference) + window:
            size <<= 1
        spectrum = np.fft.rfft(reference, size) * np.conj(np.fft.rfft(mic64, size))
        correlation = np.fft.irfft(spectrum, size)[:len(reference) - window + 1]
        denominator = np.sqrt(np.maximum(local_energy, 1e-9) * mic_energy)
        normalized = np.where(valid, correlation / denominator, 0.0)
        index = int(np.argmax(np.abs(normalized)))
        peak = float(normalized[index])
        return self._max_delay - index, peak, reference_loud, True

    def _solve_filter(self, count: int):
        np, solve_toeplitz = self._numpy()
        if self.reference is None or self._delay is None:
            return None
        t_start, mic = self._tail_samples(count)
        if mic is None:
            return None
        lookback = (self._delay + self._filter_length - 1) / self._rate
        reference = self.reference.extract(t_start - lookback, len(mic) + self._filter_length - 1)
        reference = reference.astype(np.float64)
        mic64 = mic.astype(np.float64)
        mic_energy = float(np.dot(mic64, mic64))
        if mic_energy < len(mic64) * 30.0 ** 2:
            return None
        reference_mid = reference[self._filter_length - 1:]
        if float(np.dot(reference_mid, reference_mid)) < len(reference_mid) * 30.0 ** 2:
            return None
        gradient = np.correlate(reference, mic64, mode="valid")[::-1]
        size = 1
        while size < 2 * len(reference_mid):
            size <<= 1
        spectrum = np.fft.rfft(reference_mid, size)
        autocorrelation = np.fft.irfft(spectrum * np.conj(spectrum), size)
        auto = autocorrelation[:self._filter_length].copy()
        auto[0] += self._regularization * max(1.0, auto[0])
        weights = solve_toeplitz((auto, auto), gradient).astype(np.float32)
        if not bool(np.all(np.isfinite(weights))):
            return None
        predicted = np.convolve(weights, reference.astype(np.float32), mode="valid")
        residual = mic64 - predicted
        mic_rms = math.sqrt(mic_energy / len(mic64))
        residual_rms = math.sqrt(float(np.mean(residual ** 2)))
        suppression = (
            20.0 * math.log10(mic_rms / max(residual_rms, 1e-6))
            if mic_rms > 1.0 else 0.0
        )
        return weights, suppression

    def _estimate_filter(self, now: float) -> bool:
        if self.reference is None or self._delay is None:
            return False
        if now - self._last_estimate_attempt < 0.15:
            return False
        self._last_estimate_attempt = now
        if self._history_samples < self._estimate_samples:
            return False
        lengths = [
            self._rate * ms // 1000
            for ms in (500, 600, 800, 1000, 1200, 1500)
        ]
        best = None
        for count in lengths:
            if count > self._history_samples:
                break
            solved = self._solve_filter(count)
            if solved is None:
                continue
            weights, suppression = solved
            if best is None or suppression > best[1]:
                best = (weights, suppression)
        if best is None:
            return False
        weights, suppression = best
        elapsed = (
            now - self._first_echo_at
            if self._first_echo_at is not None else 0.0
        )
        required = (
            self._fallback_suppression_db
            if elapsed >= self._fallback_wait_seconds
            else self._minimum_suppression_db
        )
        if suppression < required:
            return False
        self._pending_weights = weights
        self._validation_mic_energy = 0.0
        self._validation_residual_energy = 0.0
        self._validation_reference_power = 0.0
        self._validation_samples = 0
        self._pending_from = now
        return True

    def _apply(self, frame: Frame, mic, weights):
        np, _ = self._numpy()
        samples = len(mic)
        reference_start = frame.at - (self._delay + self._filter_length - 1) / self._rate
        reference = self.reference.extract(
            reference_start, samples + self._filter_length - 1
        ).astype(np.float32)
        ref_energy = float(np.dot(reference, reference))
        ref_rms = math.sqrt(ref_energy / max(1, len(reference)))
        if ref_energy <= 1e-3:
            return 0.0, 0.0, None, self.mic_rms
        echo = np.convolve(weights, reference, mode="valid")
        error = mic - echo
        residual = np.clip(np.rint(error), -32768, 32767).astype("<i2")
        residual_rms = math.sqrt(float(np.mean(error.astype(np.float64) ** 2)))
        return ref_rms, ref_energy, Frame(
            frame.start, frame.at, residual.tobytes(), frame.discontinuity
        ), residual_rms

    def process(self, frame: Frame) -> Frame:
        pcm = frame.pcm
        if not pcm or len(pcm) % 2 or self.reference is None:
            self.blocked = False
            return frame
        samples = len(pcm) // 2
        if self._expected_start is not None and frame.start != self._expected_start:
            self._clear_history()
            if not self._ready:
                self._delay = None
                self._pending_weights = None
                self._pending_from = None
                self._validation_mic_energy = 0.0
                self._validation_residual_energy = 0.0
                self._validation_reference_power = 0.0
                self._validation_samples = 0
        self._expected_start = frame.end
        if frame.discontinuity:
            self.reset()
            self._expected_start = frame.end
            return frame

        t_start = frame.at
        t_end = t_start + samples / self._rate
        earliest = t_start - (self._max_delay + self._filter_length) / self._rate
        if not self.reference.overlaps(earliest, t_end):
            self.blocked = False
            self._clear_history()
            if not self._ready:
                self._first_echo_at = None
            self.total_frames += 1
            self.residual_frames += 1
            self.mic_rms = self._rms_from_bytes(pcm)
            self.reference_rms = 0.0
            self.residual_rms = self.mic_rms
            return frame

        np, _ = self._numpy()
        mic = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        self.total_frames += 1
        self.mic_rms = self._rms_from_bytes(pcm)

        if not self._ready:
            if self._first_echo_at is None:
                self._first_echo_at = t_end
            self._remember(t_start, mic)
            probe_result = None
            if (self._pending_weights is None
                    and t_end - self._last_delay_attempt >= 0.25):
                self._last_delay_attempt = t_end
                probe_result = self._correlation_probe()
                if probe_result is not None:
                    delay_samples, peak, reference_loud, mic_loud = probe_result
                    if (mic_loud and reference_loud
                            and abs(peak) >= self._min_correlation):
                        self.last_correlation = peak
                        candidate = max(0, delay_samples - self._margin)
                        if (self._delay is None
                                or abs(candidate - self._delay) > self._filter_length // 8):
                            self._delay = candidate
                            self.delay_ms = candidate / self._rate * 1000.0
            if self._delay is not None and self._pending_weights is None:
                self._estimate_filter(t_end)
            if (self._pending_weights is not None and self._delay is not None
                    and self._pending_from is not None and t_start >= self._pending_from):
                ref_rms, ref_energy, residual_frame, residual_rms = self._apply(
                    frame, mic, self._pending_weights
                )
                self.reference_rms = ref_rms
                self.residual_rms = residual_rms
                if residual_frame is not None and ref_energy > 1e-3:
                    mic_energy = float(np.dot(mic.astype(np.float64), mic.astype(np.float64)))
                    self._validation_mic_energy += mic_energy
                    self._validation_residual_energy += residual_rms ** 2 * samples
                    self._validation_reference_power += ref_rms ** 2
                    self._validation_samples += samples
                    if self._validation_samples >= self._validate_samples:
                        suppression = 10.0 * math.log10(
                            self._validation_mic_energy
                            / max(self._validation_residual_energy, 1e-6)
                        )
                        elapsed = (
                            t_end - self._first_echo_at
                            if self._first_echo_at is not None else 0.0
                        )
                        required = (
                            self._fallback_suppression_db
                            if elapsed >= self._fallback_wait_seconds
                            else self._minimum_suppression_db
                        )
                        if suppression >= required:
                            self._weights = self._pending_weights
                            self._pending_weights = None
                            self._pending_from = None
                            self._ready = True
                            self.estimate_suppression_db = suppression
                            average_residual_power = (
                                self._validation_residual_energy
                                / max(1, self._validation_samples)
                            )
                            average_reference_power = (
                                self._validation_reference_power
                                / max(1, self._validation_samples // samples)
                            )
                            self._echo_ratio = math.sqrt(
                                average_residual_power
                                / max(average_reference_power, 1e-6)
                            )
                            self.blocked = False
                            self.residual_rms = residual_rms
                            self.residual_frames += 1
                            return residual_frame
                        self._pending_weights = None
                        self._pending_from = None
                        self._validation_mic_energy = 0.0
                        self._validation_residual_energy = 0.0
                        self._validation_reference_power = 0.0
                        self._validation_samples = 0
                if residual_frame is not None:
                    self.blocked = True
                    self.residual_frames += 1
                    return residual_frame
            if (not self._ready and self._delay is None
                    and self._pending_weights is None
                    and self._history_samples >= self._bypass_needed):
                if probe_result is not None:
                    delay_samples, peak, reference_loud, mic_loud = probe_result
                    echo_signature = mic_loud and abs(peak) >= self._bypass_correlation
                    if reference_loud and not echo_signature:
                        self._bypass = True
                        self._ready = True
                        self._weights = None
                        self._echo_ratio = None
                        self._last_bypass_check = t_end
                        self.blocked = False
                        self.residual_rms = self.mic_rms
                        self.reference_rms = 0.0
                        self.residual_frames += 1
                        return frame
            if not self._ready:
                self.blocked = True
                self.residual_rms = self.mic_rms
                self.reference_rms = 0.0
                self.residual_frames += 1
                return frame

        if self._bypass:
            self._remember(t_start, mic)
            self.blocked = False
            self.reference_rms = 0.0
            self.residual_rms = self.mic_rms
            self.residual_frames += 1
            if t_end - self._last_bypass_check >= 0.1:
                self._last_bypass_check = t_end
                probe = self._correlation_probe(self._bypass_probe)
                if probe is not None:
                    delay_samples, peak, reference_loud, mic_loud = probe
                    if (mic_loud and reference_loud
                            and abs(peak) >= self._bypass_exit_correlation):
                        self.last_correlation = peak
                        self._bypass = False
                        self._ready = False
                        self._weights = None
                        self._echo_ratio = None
                        self._delay = max(0, delay_samples - self._margin)
                        self.delay_ms = self._delay / self._rate * 1000.0
                        self._last_delay_attempt = t_end
                        self._last_estimate_attempt = -math.inf
                        self._pending_weights = None
                        self._pending_from = None
                        self._validation_mic_energy = 0.0
                        self._validation_residual_energy = 0.0
                        self._validation_reference_power = 0.0
                        self._validation_samples = 0
                        self._first_echo_at = t_end
                        self.blocked = True
            return frame

        ref_rms, ref_energy, residual_frame, residual_rms = self._apply(
            frame, mic, self._weights
        )
        self.reference_rms = ref_rms
        if residual_frame is None or ref_energy <= 1e-3:
            self.blocked = False
            self.residual_rms = self.mic_rms
            self.residual_frames += 1
            return frame
        self.residual_rms = residual_rms
        self.residual_frames += 1
        self.blocked = False
        return residual_frame

    @staticmethod
    def _rms_from_bytes(pcm: bytes) -> float:
        samples = memoryview(pcm).cast("h")
        if not samples:
            return 0.0
        return math.sqrt(sum(sample * sample for sample in samples) / len(samples))


@dataclass(frozen=True)
class BargeEvent:
    frames: tuple[Frame, ...]
    onset_at: float
    detected_at: float
    voiced_samples: int
    onset_sample: int


class BargeInDetector:
    """Detect sustained user speech on echo-controlled microphone frames."""

    def __init__(
        self,
        *,
        threshold: int = 60,
        onset_ms: int = 240,
        gap_ms: int = 160,
        pre_roll_ms: int = 250,
        buffer_ms: int = 1500,
        rate: int = SPEECH_RATE,
        clock=time.monotonic,
    ):
        if rate < 1 or threshold < 0 or onset_ms < 1 or gap_ms < 0 or pre_roll_ms < 0:
            raise ValueError("Invalid barge-in detector bounds")
        if buffer_ms < onset_ms + pre_roll_ms:
            raise ValueError("Barge-in buffer must hold onset and pre-roll")
        self._threshold = threshold
        self._onset_samples = max(1, rate * onset_ms // 1000)
        self._gap_samples = rate * gap_ms // 1000
        self._pre_roll_samples = rate * pre_roll_ms // 1000
        self._buffer_samples = rate * buffer_ms // 1000
        self._clock = clock
        self.reset()

    def reset(self) -> None:
        self._buffer: deque[Frame] = deque()
        self._buffer_length = 0
        self._candidate_start: int | None = None
        self._candidate_onset_at: float = 0.0
        self._voiced_samples = 0
        self._last_voice_end: int | None = None

    def _is_voiced(self, pcm: bytes, threshold: float | None = None) -> bool:
        samples = memoryview(pcm).cast("h")
        if not samples:
            return False
        limit = self._threshold if threshold is None else threshold
        return sum(sample * sample for sample in samples) >= len(samples) * limit ** 2

    def _clear_candidate(self) -> None:
        self._candidate_start = None
        self._voiced_samples = 0
        self._last_voice_end = None

    def pending_voiced(self) -> bool:
        return self._candidate_start is not None

    def feed(self, frame: Frame, *, echo_blocked: bool = False,
             echo_threshold: float = 0.0,
             threshold: float | None = None) -> BargeEvent | None:
        if frame.discontinuity:
            self.reset()
            return None
        self._buffer.append(frame)
        self._buffer_length += frame.end - frame.start
        while self._buffer and self._buffer_length > self._buffer_samples:
            old = self._buffer.popleft()
            self._buffer_length -= old.end - old.start
        if echo_blocked:
            self._clear_candidate()
            return None
        effective = max(
            float(self._threshold), float(echo_threshold),
            float(threshold) if threshold is not None else 0.0,
        )
        if self._is_voiced(frame.pcm, effective):
            if self._candidate_start is None:
                self._candidate_start = frame.start
                self._candidate_onset_at = frame.at
            self._voiced_samples += frame.end - frame.start
            self._last_voice_end = frame.end
            if self._voiced_samples >= self._onset_samples:
                first = self._candidate_start - self._pre_roll_samples
                frames = tuple(part for part in self._buffer if part.end > first)
                event = BargeEvent(
                    frames=frames,
                    onset_at=self._candidate_onset_at,
                    detected_at=self._clock(),
                    voiced_samples=self._voiced_samples,
                    onset_sample=self._candidate_start,
                )
                self.reset()
                return event
        elif self._candidate_start is not None and self._last_voice_end is not None:
            if frame.end - self._last_voice_end >= self._gap_samples:
                self._clear_candidate()
        return None

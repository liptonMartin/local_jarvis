"""Monotonic per-turn latency milestones and sanitized summaries."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class TurnTiming:
    """Capture the monotonic stages of one greeting or question turn."""

    kind: str = ""
    name_end: float | None = None
    wake: float | None = None
    endpoint_audio: float | None = None
    utterance_end: float | None = None
    endpoint: float | None = None
    request: float | None = None
    first_delta: float | None = None
    first_phrase: float | None = None
    first_pcm: float | None = None
    playback_submit: float | None = None
    playback_callback: float | None = None
    audible_start: float | None = None
    device_latency: float | None = None
    first_drain: float | None = None
    drain: float | None = None
    interrupted: bool = False
    emitted: bool = False

    def summary(self) -> dict[str, object]:
        """Return millisecond deltas between adjacent and total stages."""

        def delta(start: float | None, end: float | None) -> float | None:
            if start is None or end is None:
                return None
            return round((end - start) * 1000.0, 1)

        fields: dict[str, object] = {
            "kind": self.kind,
            "interrupted": self.interrupted,
            "name_end_to_wake_ms": delta(self.name_end, self.wake),
            "endpoint_decision_ms": delta(self.endpoint_audio, self.endpoint),
            "wake_to_endpoint_ms": delta(self.wake, self.endpoint),
            "endpoint_to_request_ms": delta(self.endpoint, self.request),
            "request_to_first_delta_ms": delta(self.request, self.first_delta),
            "first_delta_to_first_phrase_ms": delta(self.first_delta, self.first_phrase),
            "first_phrase_to_first_pcm_ms": delta(self.first_phrase, self.first_pcm),
            "first_phrase_to_audible_ms": delta(self.first_phrase, self.audible_start),
            "first_pcm_to_submit_ms": delta(self.first_pcm, self.playback_submit),
            "submit_to_callback_ms": delta(self.playback_submit, self.playback_callback),
            "callback_to_audible_ms": delta(self.playback_callback, self.audible_start),
            "device_latency_ms": (
                None if self.device_latency is None
                else round(self.device_latency * 1000.0, 1)
            ),
            "first_pcm_to_audible_ms": delta(self.first_pcm, self.audible_start),
            "request_to_audible_ms": delta(self.request, self.audible_start),
            "name_end_to_audible_ms": delta(self.name_end, self.audible_start),
            "wake_to_audible_ms": delta(self.wake, self.audible_start),
            "command_end_to_audible_ms": (
                delta(self.utterance_end, self.audible_start) if self.kind == "music" else None
            ),
            "first_audible_to_first_drain_ms": delta(self.audible_start, self.first_drain),
            "first_phrase_to_drain_ms": delta(self.first_phrase, self.drain),
            "first_audible_to_drain_ms": delta(self.audible_start, self.drain),
            "name_end_to_drain_ms": delta(self.name_end, self.drain),
        }
        return {key: value for key, value in fields.items() if value is not None}

    def emit(self, telemetry, **extra: object) -> None:
        """Emit at most one sanitized LATENCY event for this turn."""
        if self.emitted:
            return
        self.emitted = True
        fields = self.summary()
        fields.update({key: value for key, value in extra.items() if value is not None})
        telemetry.event("LATENCY", **fields)

"""Session state, active dialogue history and opt-in local transcripts."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .interfaces import ChatMessage, Clock, Telemetry

GREETING_PROMPT = "Коротко поприветствуй собеседника."
REQUEST_KINDS = frozenset({"greeting", "question"})


@dataclass(frozen=True)
class ConversationRequest:
    session_id: str
    turn_id: int
    kind: str
    messages: tuple[ChatMessage, ...]


class DialogueTranscript:
    """Append confirmed dialogue text as JSONL under the configured directory."""

    def __init__(self, directory: Path):
        self._directory = Path(directory)

    def _append(self, session_id: str, turn_id: int, role: str, text: str) -> None:
        text = text.strip()
        if not text:
            return
        safe = "".join(
            character if character.isalnum() or character in "-_" else "_"
            for character in session_id
        ) or "session"
        self._directory.mkdir(parents=True, exist_ok=True)
        path = self._directory / f"session-{safe}.jsonl"
        record = {
            "session_id": session_id,
            "turn_id": turn_id,
            "role": role,
            "text": text,
        }
        with path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")

    def user(self, session_id: str, turn_id: int, text: str) -> None:
        self._append(session_id, turn_id, "user", text)

    def assistant(self, session_id: str, turn_id: int, text: str) -> None:
        self._append(session_id, turn_id, "assistant", text)


class Conversation:
    """Own the session state machine, active history and post-playback timer."""

    def __init__(
        self,
        persona: str,
        clock: Clock,
        idle_seconds: int,
        telemetry: Telemetry,
        *,
        transcript: DialogueTranscript | None = None,
        session_factory: Callable[[], str] | None = None,
    ):
        if idle_seconds < 1:
            raise ValueError("Conversation idle time must be positive")
        self._persona = persona
        self._clock = clock
        self._idle_seconds = idle_seconds
        self._telemetry = telemetry
        self._transcript = transcript
        self._session_factory = session_factory or (lambda: uuid.uuid4().hex)
        self._state = "STARTING"
        self._session_id: str | None = None
        self._turn_id = 0
        self._history: list[ChatMessage] = []
        self._active: ConversationRequest | None = None
        self._idle_deadline: float | None = None

    @property
    def state(self) -> str:
        return self._state

    @property
    def session_id(self) -> str | None:
        return self._session_id

    @property
    def history(self) -> tuple[ChatMessage, ...]:
        return tuple(self._history)

    @property
    def active_request(self) -> ConversationRequest | None:
        return self._active

    def _emit_state(self, state: str, *, turn_id: int | None = None,
                    reason: str | None = None, session_id: str | None = None) -> None:
        fields: dict[str, object] = {
            "state": state,
            "session_id": session_id if session_id is not None else self._session_id,
        }
        if turn_id is not None:
            fields["turn_id"] = turn_id
        if reason is not None:
            fields["reason"] = reason
        self._telemetry.event("STATE", **fields)

    def start(self) -> None:
        if self._state == "STARTING":
            self._state = "IDLE"
            self._emit_state("IDLE")

    def begin_request(self, kind: str, text: str) -> ConversationRequest | None:
        text = text.strip() if isinstance(text, str) else ""
        if not text or kind not in REQUEST_KINDS:
            return None
        if self._state == "IDLE":
            self._session_id = self._session_factory()
            self._history = []
            self._turn_id = 0
            self._state = "WAKE"
            self._emit_state("WAKE", reason=kind)
        elif self._state != "LISTENING":
            return None
        if self._active is not None:
            return None
        self._turn_id += 1
        turn_id = self._turn_id
        self._history.append(ChatMessage("user", text))
        messages = (ChatMessage("system", self._persona), *self._history)
        request = ConversationRequest(self._session_id, turn_id, kind, messages)
        self._active = request
        self._state = "REQUESTING"
        self._idle_deadline = None
        self._emit_state("REQUESTING", turn_id=turn_id, reason=kind)
        if self._transcript is not None and kind == "question":
            self._transcript.user(self._session_id, turn_id, text)
        return request

    def _matches(self, request: ConversationRequest) -> bool:
        return (
            self._active is not None
            and self._state in {"REQUESTING", "SPEAKING"}
            and self._session_id == request.session_id
            and self._active.session_id == request.session_id
            and self._active.turn_id == request.turn_id
        )

    def first_phrase(self, request: ConversationRequest) -> bool:
        if not self._matches(request) or self._state != "REQUESTING":
            return False
        self._state = "SPEAKING"
        self._emit_state("SPEAKING", turn_id=request.turn_id)
        return True

    def finish_turn(self, request: ConversationRequest, played_text: str) -> bool:
        if not self._matches(request):
            return False
        text = played_text.strip() if isinstance(played_text, str) else ""
        if text:
            self._history.append(ChatMessage("assistant", text))
            if self._transcript is not None:
                self._transcript.assistant(request.session_id, request.turn_id, text)
        self._active = None
        self._state = "LISTENING"
        self._arm_idle()
        self._emit_state("LISTENING", turn_id=request.turn_id)
        return True

    def interrupt_turn(self, request: ConversationRequest, heard_text: str,
                       reason: str = "barge_in") -> bool:
        """Invalidate an in-flight reply but keep the phrases already heard."""
        if not self._matches(request):
            return False
        text = heard_text.strip() if isinstance(heard_text, str) else ""
        if text:
            self._history.append(ChatMessage("assistant", text))
            if self._transcript is not None:
                self._transcript.assistant(request.session_id, request.turn_id, text)
        self._active = None
        self._state = "LISTENING"
        self._idle_deadline = None
        self._emit_state("LISTENING", turn_id=request.turn_id, reason=reason)
        return True

    def fail_request(self, request: ConversationRequest, reason: str = "reply_error") -> bool:
        if not self._matches(request):
            return False
        self.reset_session(reason)
        return True

    def listen_after_wake(self) -> None:
        """Open the listening turn without adding a greeting to dialogue history."""
        if self._state == "IDLE":
            self._session_id = self._session_factory()
        self._state = "LISTENING"
        self._arm_idle()
        self._emit_state("LISTENING", reason="local_greeting")

    def _arm_idle(self) -> None:
        if self._state == "LISTENING":
            self._idle_deadline = self._clock.monotonic() + self._idle_seconds

    def pause_idle(self) -> None:
        if self._state == "LISTENING":
            self._idle_deadline = None

    def resume_idle(self) -> None:
        self._arm_idle()

    def check_idle(self) -> bool:
        if (
            self._state == "LISTENING"
            and self._idle_deadline is not None
            and self._clock.monotonic() >= self._idle_deadline
        ):
            self.reset_session("silence")
            return True
        return False

    def reset_session(self, reason: str) -> None:
        previous = self._session_id
        self._session_id = None
        self._history = []
        self._active = None
        self._turn_id = 0
        self._idle_deadline = None
        self._state = "IDLE"
        self._emit_state("IDLE", reason=reason, session_id=previous)

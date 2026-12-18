"""Offline voice turn assembly for the local speech checkpoint."""

from __future__ import annotations

import asyncio
import inspect
import random
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from .audio import AudioUnavailable, Frame, SPEECH_RATE
from .conversation import Conversation, DialogueTranscript, GREETING_PROMPT
from .duplex import BargeInDetector
from .interfaces import (
    Cancellation,
    ReplyUnavailable,
    SystemClock,
)
from .keyboard import EscapeKey
from .metrics import TurnTiming
from .music import MusicAction, MusicStatus
from .output import ERROR_PHRASES
from .speech import (
    Continuation,
    MAX_SPEECH_SAMPLES,
    WakeDetector,
    current_threshold,
    normalize,
    observe_frame,
    reset_activity,
    voiced,
)
from .streaming import stream_answer

QUESTION_SILENCE = SPEECH_RATE * 950 // 1000
FINAL_MUSIC_SILENCE = SPEECH_RATE * 720 // 1000
WAKE_REPLIES = (
    "Опять работа?",
    "Да, босс",
    "Да, сэр",
    "Слушаю, босс",
    "Что нужно, босс?",
    "На связи, босс",
    "Слушаю, сэр",
    "Что на этот раз, сэр?",
)
EXIT_PHRASES = frozenset({"все спасибо", "пока", "отбой"})
MUSIC_COMMANDS = {
    MusicAction.DEFAULT: (
        "включи музыку", "запусти музыку", "поставь музыку", "давай музыку",
        "включи песню", "поставь песню",
    ),
    MusicAction.WAVE: (
        "включи мою волну", "запусти мою волну", "поставь мою волну", "моя волна",
    ),
    MusicAction.RESUME: (
        "продолжи трек", "продолжи музыку", "продолжи песню", "возобнови музыку",
        "возобнови воспроизведение",
    ),
    MusicAction.LIKED: (
        "включи избранное", "поставь избранное", "включи мне нравится",
        "включи плейлист мне нравится", "запусти избранное",
    ),
    MusicAction.PAUSE: (
        "пауза", "поставь на паузу", "поставь музыку на паузу", "выключи музыку", "отключи музыку",
    ),
    MusicAction.NEXT: (
        "следующий", "следующий трек", "следующая песня", "переключи",
        "переключи трек", "переключи на следующий трек", "включи следующий трек",
    ),
}
MUSIC_ACKNOWLEDGEMENTS = {
    MusicAction.DEFAULT: "Включаю",
    MusicAction.WAVE: "Включаю Мою волну",
    MusicAction.RESUME: "Продолжаю",
    MusicAction.LIKED: "Включаю избранное",
    MusicAction.NEXT: "Переключаю",
    MusicAction.PAUSE: "Ставлю на паузу",
}
MUSIC_PHRASES = {
    phrase: action for action, phrases in MUSIC_COMMANDS.items() for phrase in phrases
}


def music_intent(text: str) -> MusicAction | None:
    words = text.split()
    if words.count("пожалуйста") == 1:
        words.remove("пожалуйста")
    return MUSIC_PHRASES.get(" ".join(words))


@dataclass(frozen=True)
class Turn:
    kind: str
    text: str = ""
    timing: TurnTiming | None = field(default=None, compare=False, repr=False)
    music_action: MusicAction | None = field(default=None, compare=False, repr=False)


class Question:
    def __init__(self, origin: int, decoder_factory, route_music=None):
        self.limit = origin + MAX_SPEECH_SAMPLES
        self.last_voice = origin
        self.decoder = decoder_factory(origin)
        self.parts: list[str] = []
        self._route_music = route_music
        self._partial = False

    def _collect(self, result) -> None:
        if result.final and result.text:
            self.parts.append(result.text)

    def feed(self, frame: Frame) -> Turn | None:
        if frame.start < self.limit:
            piece = frame.slice(frame.start, min(frame.end, self.limit))
            if voiced(piece.pcm):
                self.last_voice = piece.end
            result = self.decoder.feed(piece)
            self._collect(result)
            self._partial = not result.final and bool(result.text)
        silence = frame.end - self.last_voice
        final_music = (
            silence >= FINAL_MUSIC_SILENCE and self.parts and not self._partial
            and self._route_music is not None
            and self._route_music(normalize(" ".join(self.parts))) is not None
        )
        if frame.end >= self.limit or silence >= QUESTION_SILENCE or final_music:
            self._collect(self.decoder.finish())
            text = normalize(" ".join(self.parts))
            if not text:
                return Turn("empty")
            if text in EXIT_PHRASES or text == "джарвис отбой":
                return Turn("exit")
            action = None
            if self._route_music is not None and (silence >= QUESTION_SILENCE or final_music):
                action = self._route_music(text)
            return Turn("question", text, music_action=action)
        return None


class VoiceTurns:
    def __init__(self, decoder_factory, config, telemetry, *, wake_decoder_factory=None):
        self._decoder = decoder_factory
        self._wake = WakeDetector(wake_decoder_factory or decoder_factory, config.wake_word)
        self._wake_prefix = normalize(config.wake_word) + " "
        self._gap = config.continuation_gap_ms
        self._telemetry = telemetry
        self.on_wake = None
        self.reset()

    @property
    def active(self) -> bool:
        return self._active

    def reset(self, *, active: bool = False) -> None:
        self._wake.reset()
        self._active = active
        self._music_follow_up = False
        self._origin = 0
        self._pending: list[Frame] = []
        self._lead: deque[Frame] = deque()
        self._continuation: Continuation | None = None
        self._question: Question | None = None
        self._expected: int | None = None
        self._timing: TurnTiming | None = TurnTiming() if active else None

    def allow_music_follow_up(self) -> None:
        self._music_follow_up = self._active

    def _route_music(self, text: str) -> MusicAction | None:
        if self._timing is not None and self._timing.wake is not None:
            return music_intent(text)
        if text.startswith(self._wake_prefix):
            return music_intent(text.removeprefix(self._wake_prefix))
        return music_intent(text) if self._music_follow_up else None

    def _done(self, turn: Turn, frame: Frame) -> Turn:
        timing = self._timing
        if timing is not None:
            now = time.monotonic()
            audio_at = frame.at + (frame.end - frame.start) / SPEECH_RATE
            timing.kind = turn.kind
            timing.endpoint = now
            timing.endpoint_audio = audio_at
            if self._question is not None:
                timing.utterance_end = frame.at + (
                    self._question.last_voice - frame.start
                ) / SPEECH_RATE
            self._telemetry.event(
                "ENDPOINT",
                kind=turn.kind,
                endpoint_monotonic=f"{now:.6f}",
                audio_monotonic=f"{audio_at:.6f}",
                decision_ms=f"{(now - audio_at) * 1000:.1f}",
            )
            turn = replace(turn, timing=timing)
        self.reset(active=turn.kind != "exit")
        return turn

    def _after_wake(self, frame: Frame) -> Turn | None:
        self._pending.append(frame)
        decision = self._continuation.feed(frame)
        if decision is None:
            return None
        self._telemetry.event("CONTINUATION", detected=str(decision).lower())
        if not decision:
            return self._done(Turn("greeting"), frame)
        self._continuation = None
        self._question = Question(self._origin, self._decoder, self._route_music)
        pending, self._pending = self._pending, []
        for buffered in pending:
            turn = self._question.feed(buffered)
            if turn is not None:
                return self._done(turn, buffered)
        return None

    def feed(self, frame: Frame) -> Turn | None:
        broken = frame.discontinuity or (self._expected is not None and self._expected != frame.start)
        if broken:
            self._telemetry.event("INPUT_GAP")
            self.reset()
            self._wake.feed(Frame(frame.start, frame.at, frame.pcm, True))
            return None
        self._expected = frame.end
        if self._question is not None:
            turn = self._question.feed(frame)
            return self._done(turn, frame) if turn else None
        if self._continuation is not None:
            return self._after_wake(frame)
        if self._active:
            self._lead.append(frame)
            while self._lead[0].end <= frame.end - SPEECH_RATE // 5:
                self._lead.popleft()
            if not voiced(frame.pcm):
                return None
            self._question = Question(self._lead[0].start, self._decoder, self._route_music)
            for buffered in self._lead:
                self._question.feed(buffered)
            self._lead.clear()
            return None
        wake = self._wake.feed(frame)
        if wake is None:
            return None
        if self.on_wake is not None:
            self.on_wake()
        name_end = frame.at + (wake.end - frame.start) / SPEECH_RATE
        wake_now = time.monotonic()
        self._timing = TurnTiming(kind="", name_end=name_end, wake=wake_now)
        self._telemetry.event("WAKE", name_end_monotonic=(
            f"{name_end:.6f}"
        ), wake_monotonic=f"{wake_now:.6f}",
            confirm_delay_ms=f"{(frame.end - wake.end) * 1000 / SPEECH_RATE:.1f}",
            match=("prefix" if wake.prefix
                   else "alternative" if wake.alternative else "exact"))
        self._origin = wake.end
        self._continuation = Continuation(wake, self._gap)
        if not wake.suffix and self._gap == 0:
            self._telemetry.event("CONTINUATION", detected="false")
            return self._done(Turn("greeting"), frame)
        for buffered in wake.suffix:
            if self._question is not None:
                turn = self._question.feed(buffered)
                if turn is not None:
                    return self._done(turn, buffered)
            else:
                turn = self._after_wake(buffered)
            if turn is not None:
                return turn
        return None

    def start_capture(self, frames) -> Turn | None:
        """Start a new active question from buffered, echo-controlled frames."""
        buffered = list(frames)
        self.reset(active=True)
        if not buffered:
            return None
        self._expected = buffered[0].start
        self._question = Question(buffered[0].start, self._decoder, self._route_music)
        for frame in buffered:
            turn = self.feed(frame)
            if turn is not None:
                return turn
        return None


async def say(output, text: str, telemetry, *, timeline: TurnTiming | None = None,
              on_start: Callable[[], None] | None = None) -> bool:
    try:
        options = {}
        if timeline is not None and getattr(output, "supports_timing", False):
            options["timeline"] = timeline
        if on_start is not None and getattr(output, "supports_start_notification", False):
            options["on_start"] = on_start
        result = await output.speak(text, **options)
    except (AudioUnavailable, ValueError):
        telemetry.event("ERROR", code="output")
        print("Динамики недоступны или не удалось озвучить фразу. Проверь вывод звука.")
        return False
    return result is not False


@dataclass
class _ActiveTurn:
    request: object | None
    cancel: Cancellation
    task: asyncio.Task
    played_parts: list[str]
    timeline: TurnTiming


async def run_voice(source, output, provider, turns, config, persona, telemetry,
                    *, conversation=None, escape=None, echo=None, barge=None, local_wake=False,
                    music_executor: Callable[[MusicAction], Awaitable[MusicStatus]] | None = None) -> int:
    if conversation is None:
        transcript = (
            DialogueTranscript(Path(".jarvis-local/dialogue"))
            if getattr(config, "debug_transcripts", False) else None
        )
        conversation = Conversation(
            persona, SystemClock(), config.idle_seconds, telemetry,
            transcript=transcript,
        )
    conversation.start()
    reset_activity()
    if escape is None:
        escape = EscapeKey().pressed
    if barge is None:
        barge = BargeInDetector()
    active: _ActiveTurn | None = None
    deferred = None
    pending_turn: Turn | None = None
    last_wake_reply: str | None = None
    lingering: set[asyncio.Task] = set()
    telemetry.event("IDLE", mode="voice", provider=config.provider)

    def retire(task: asyncio.Task) -> None:
        if task.done():
            if not task.cancelled():
                try:
                    task.exception()
                except Exception:
                    pass
            return
        lingering.add(task)

        def finished(done: asyncio.Task) -> None:
            lingering.discard(done)
            if not done.cancelled():
                try:
                    done.exception()
                except Exception:
                    pass

        task.add_done_callback(finished)

    async def stop_output() -> None:
        stop = getattr(output, "stop", None)
        if callable(stop):
            result = stop()
            if inspect.isawaitable(result):
                await result

    async def stop_active(turn: _ActiveTurn) -> None:
        turn.cancel.cancel()
        stop_task = asyncio.create_task(stop_output())
        if not turn.task.done():
            turn.task.cancel()
        await stop_task
        if turn.request is None:
            await asyncio.gather(turn.task, return_exceptions=True)
        else:
            retire(turn.task)

    async def play_music(executor, action: MusicAction, timeline: TurnTiming) -> None:
        dispatch: asyncio.Task | None = None

        async def execute() -> MusicStatus:
            timeline.request = time.monotonic()
            status = await executor(action)
            telemetry.event("MUSIC_ACTION", action=action.value, status=status.value,
                            elapsed_ms=f"{(time.monotonic() - timeline.request) * 1000:.1f}")
            return status

        def on_start() -> None:
            nonlocal dispatch
            if dispatch is None:
                dispatch = asyncio.create_task(execute())

        text = MUSIC_ACKNOWLEDGEMENTS[action]
        if config.show_dialogue:
            print(f"Джарвис: {text}", flush=True)
        timeline.first_phrase = time.monotonic()
        try:
            spoken = await say(output, text, telemetry, timeline=timeline, on_start=on_start)
            if spoken and not getattr(output, "supports_start_notification", False):
                on_start()
            if dispatch is None:
                telemetry.event("ERROR", code="music_acknowledgement")
                return
            status = await dispatch
            if status in (MusicStatus.UNAVAILABLE, MusicStatus.UNCONFIRMED):
                text = ERROR_PHRASES["music_" + status.value]
                print(text)
                await say(output, text, telemetry)
        finally:
            if dispatch is not None and not dispatch.done():
                dispatch.cancel()
                await asyncio.gather(dispatch, return_exceptions=True)

    async def handle_turn(turn: Turn) -> _ActiveTurn | None:
        nonlocal last_wake_reply
        if local_wake and turn.kind == "greeting":
            text = random.choice([reply for reply in WAKE_REPLIES if reply != last_wake_reply])
            last_wake_reply = text
            timeline = turn.timing or TurnTiming()
            timeline.kind = "local_greeting"

            async def greet() -> None:
                timeline.first_phrase = time.monotonic()
                if config.show_dialogue:
                    print(f"Джарвис: {text}", flush=True)
                await say(output, text, telemetry, timeline=timeline)

            task = asyncio.create_task(greet())
            return _ActiveTurn(None, Cancellation.create(), task, [], timeline)
        if turn.kind == "exit":
            await stop_output()
            turns.reset()
            source.discard_pending()
            conversation.reset_session("voice_exit")
            telemetry.event("IDLE", reason="voice_exit")
            return None
        if turn.kind == "empty":
            await stop_output()
            telemetry.event("EMPTY_UTTERANCE")
            turns.reset()
            source.discard_pending()
            conversation.reset_session("empty")
            telemetry.event("IDLE", reason="empty")
            return None
        if music_executor is not None and turn.music_action is not None:
            turns.reset()
            source.discard_pending()
            barge.reset()
            conversation.reset_session("music_action")
            timeline = turn.timing or TurnTiming()
            timeline.kind = "music"
            task = asyncio.create_task(play_music(music_executor, turn.music_action, timeline))
            return _ActiveTurn(None, Cancellation.create(), task, [], timeline)
        if turn.kind == "question" and config.show_dialogue:
            print(f"Распознано: {turn.text}", flush=True)
        prompt = GREETING_PROMPT if turn.kind == "greeting" else turn.text
        request = conversation.begin_request(turn.kind, prompt)
        if request is None:
            turns.reset()
            source.discard_pending()
            return None
        telemetry.event("REQUESTING", kind=turn.kind)
        cancel = Cancellation.create()
        played_parts: list[str] = []
        timeline = turn.timing or TurnTiming(kind=turn.kind, endpoint=time.monotonic())
        if not timeline.kind:
            timeline.kind = turn.kind

        async def speak_phrase(text: str) -> bool:
            return await say(output, text, telemetry, timeline=timeline)

        task = asyncio.create_task(stream_answer(
            provider,
            request.messages,
            cancel.event,
            speak_phrase,
            telemetry,
            show_dialogue=config.show_dialogue,
            on_first_phrase=lambda: conversation.first_phrase(request),
            on_spoken=played_parts.append,
            timeline=timeline,
        ))
        prepare = getattr(output, "prepare", None)
        if callable(prepare):
            await asyncio.sleep(0)
            result = prepare()
            if inspect.isawaitable(result):
                await result
        return _ActiveTurn(request, cancel, task, played_parts, timeline)

    try:
        while True:
            if escape():
                if active is not None:
                    active.timeline.interrupted = True
                    active.timeline.emit(telemetry, reason="escape")
                    await stop_active(active)
                    active = None
                barge.reset()
                turns.reset()
                source.discard_pending()
                conversation.reset_session("escape")
                telemetry.event("IDLE", reason="escape")
                deferred = None
                pending_turn = None
                continue
            if active is not None:
                for _ in range(8):
                    if active.task.done():
                        break
                    await asyncio.sleep(0)
                if active.task.done():
                    try:
                        await active.task
                    except ReplyUnavailable as error:
                        active.cancel.cancel()
                        await stop_output()
                        conversation.fail_request(active.request)
                        telemetry.event("ERROR", code=error.code)
                        active.timeline.emit(telemetry, error=error.code)
                        print(ERROR_PHRASES[error.code])
                        await say(output, ERROR_PHRASES[error.code], telemetry)
                        turns.reset()
                        source.discard_pending()
                        barge.reset()
                        telemetry.event("IDLE", reason="reply_error")
                        active = None
                        pending_turn = None
                        continue
                    except asyncio.CancelledError:
                        await stop_output()
                        if active.request is not None:
                            conversation.fail_request(active.request)
                        active.timeline.interrupted = True
                        active.timeline.emit(telemetry, reason="cancelled")
                        turns.reset()
                        source.discard_pending()
                        barge.reset()
                        active = None
                        continue
                    if active.request is not None:
                        conversation.finish_turn(active.request, " ".join(active.played_parts))
                    if active.timeline.kind == "local_greeting":
                        conversation.listen_after_wake()
                        if music_executor is not None:
                            turns.allow_music_follow_up()
                    else:
                        source.discard_pending()
                    active.timeline.emit(telemetry)
                    barge.reset()
                    active = None
                    continue
            else:
                if pending_turn is not None:
                    turn, pending_turn = pending_turn, None
                    active = await handle_turn(turn)
                    continue
                if conversation.check_idle():
                    turns.reset()
                    source.discard_pending()
                    barge.reset()
                    telemetry.event("IDLE", reason="silence")
                    continue
            frame = deferred
            deferred = None
            if frame is None:
                try:
                    frame = await source.read()
                except EOFError:
                    if active is not None:
                        active.timeline.interrupted = True
                        active.timeline.emit(telemetry, reason="eof")
                        await stop_active(active)
                        active = None
                    return 0
                except AudioUnavailable:
                    if active is not None:
                        await stop_active(active)
                        active = None
                    telemetry.event("ERROR", code="input")
                    print(ERROR_PHRASES["input"])
                    await say(output, ERROR_PHRASES["input"], telemetry)
                    return 1
            pcm = getattr(frame, "pcm", None)
            is_audio = isinstance(pcm, (bytes, bytearray))
            if active is not None and not is_audio:
                deferred = frame
                await asyncio.sleep(0.01)
                continue
            if active is None:
                if is_audio and pcm:
                    if echo is not None:
                        frame = echo.process(frame)
                    blocked = bool(getattr(echo, "blocked", False)) if echo is not None else False
                    if not blocked and frame.pcm:
                        observe_frame(frame.pcm)
                    if (conversation.state == "LISTENING" and not blocked
                            and pcm and voiced(frame.pcm)):
                        conversation.pause_idle()
                turn = turns.feed(frame)
                if turn is not None:
                    active = await handle_turn(turn)
                continue
            if active.request is None:
                continue
            if is_audio and pcm:
                if echo is not None:
                    frame = echo.process(frame)
                blocked = bool(getattr(echo, "blocked", False)) if echo is not None else False
                if frame.discontinuity:
                    barge.reset()
                    continue
                echo_threshold = (
                    echo.barge_threshold() if echo is not None and not blocked else 0.0
                )
                event = barge.feed(
                    frame, echo_blocked=blocked, echo_threshold=echo_threshold,
                    threshold=current_threshold(),
                )
                if event is not None:
                    active.cancel.cancel()
                    stop_task = asyncio.create_task(stop_output())
                    if not active.task.done():
                        active.task.cancel()
                    await stop_task
                    stopped_at = time.monotonic()
                    retire(active.task)
                    active.timeline.interrupted = True
                    active.timeline.emit(telemetry, reason="barge_in")
                    heard = " ".join(active.played_parts)
                    conversation.interrupt_turn(active.request, heard)
                    telemetry.event(
                        "BARGE_IN",
                        onset_to_detect_ms=f"{(event.detected_at - event.onset_at) * 1000:.1f}",
                        onset_to_stop_ms=f"{(stopped_at - event.onset_at) * 1000:.1f}",
                        heard_phrases=len(active.played_parts),
                        voiced_ms=round(event.voiced_samples * 1000 / SPEECH_RATE),
                        buffered_frames=len(event.frames),
                        echo_state=getattr(echo, "state", "none") if echo else "none",
                        echo_ratio=getattr(echo, "echo_ratio", None) if echo else None,
                        echo_delay_ms=getattr(echo, "delay_ms", None) if echo else None,
                        mic_rms=round(getattr(echo, "mic_rms", 0.0), 1) if echo else 0.0,
                        residual_rms=round(getattr(echo, "residual_rms", 0.0), 1) if echo else 0.0,
                        reference_rms=round(getattr(echo, "reference_rms", 0.0), 1) if echo else 0.0,
                        vad_threshold=round(current_threshold(), 1),
                        echo_threshold=round(
                            echo.barge_threshold() if echo else 0.0, 1
                        ),
                    )
                    active = None
                    barge.reset()
                    turn = turns.start_capture(event.frames)
                    if turn is not None:
                        pending_turn = turn
                    continue
    finally:
        if active is not None:
            active.timeline.interrupted = True
            active.timeline.emit(telemetry, reason="shutdown")
            if active.request is None:
                await stop_active(active)
            else:
                active.cancel.cancel()
                if not active.task.done():
                    active.task.cancel()
                retire(active.task)
            active = None
        for pending in list(lingering):
            if not pending.done():
                pending.cancel()
        if lingering:
            await asyncio.gather(*list(lingering), return_exceptions=True)
        try:
            source.close()
        finally:
            try:
                await output.close()
            finally:
                await provider.close()
        telemetry.event("SHUTDOWN", mode="voice", provider=config.provider)

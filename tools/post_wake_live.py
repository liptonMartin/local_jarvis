"""Compare post-wake question decoders on identical, unsaved live audio."""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import time
from pathlib import Path

from compare_gigaam import decode_gigaam
from jarvis.audio import AudioUnavailable, SPEECH_RATE, WasapiInput, resolve_wasapi_device
from jarvis.cli import build_provider
from jarvis.config import load_config
from jarvis.interfaces import ChatMessage, ReplyUnavailable
from jarvis.output import LocalSpeechOutput, PiperSynthesizer, WasapiPlayer
from jarvis.speech import VoskModel, frame_rms, normalize, observe_frame, reset_activity, voiced
from jarvis.streaming import stream_answer
from jarvis.voice import VoiceTurns, say

TRIALS = (
    ("vosk", "Почему небо голубое?"),
    ("gigaam", "Почему небо голубое?"),
    ("gigaam", "Сколько будет два плюс два?"),
    ("vosk", "Сколько будет два плюс два?"),
)
WINTER_QUESTION = "Почему зимой темнеет раньше?"
PERSONA = "Ответь по-русски одним коротким предложением, без приветствия."


class TrialEvents:
    def __init__(self):
        self.wakes = 0
        self.gaps = 0
        self.tokens = 0
        self.peak_rms = 0.0
        self.voiced_frames = 0
        self.max_decode_ms = 0.0
        self.wake_accepted = False
        self.gaps_after_wake = 0

    def event(self, name: str, **fields) -> None:
        if name == "WAKE":
            self.wakes += 1
            self.wake_accepted = True
            self.gaps_after_wake = 0
        elif name == "INPUT_GAP":
            self.gaps += 1
            self.gaps_after_wake += self.wake_accepted
        elif name == "USAGE":
            self.tokens += fields.get("total_tokens", 0)


class ObservedQuestionDecoder:
    def __init__(self, decoder):
        self.decoder = decoder
        self.frames = []
        self.voice_end = None
        self.finish_start = None

    def feed(self, frame):
        self.frames.append(frame.pcm)
        if voiced(frame.pcm):
            self.voice_end = frame.at + (frame.end - frame.start) / SPEECH_RATE
        return self.decoder.feed(frame)

    def finish(self):
        self.finish_start = time.monotonic()
        return self.decoder.finish()


async def capture(source, vosk, config, events):
    question = None

    def question_decoder(origin):
        nonlocal question
        question = ObservedQuestionDecoder(vosk.decoder(origin))
        return question

    reset_activity()
    turns = VoiceTurns(question_decoder, config, events, wake_decoder_factory=vosk.wake_decoder)
    try:
        async with asyncio.timeout(30):
            while True:
                frame = await source.read()
                threshold = observe_frame(frame.pcm)
                level = frame_rms(frame.pcm)
                events.peak_rms = max(events.peak_rms, level)
                events.voiced_frames += level >= threshold
                started = time.monotonic()
                turn = turns.feed(frame)
                events.max_decode_ms = max(events.max_decode_ms, (time.monotonic() - started) * 1000)
                if turn is not None:
                    return turn, question
    except TimeoutError:
        return None, None


def equivalent(text):
    return " ".join("два" if word == "2" else word for word in normalize(text).split())


async def reply(provider, output, events, timing, text):
    cancel = asyncio.Event()
    timing.request = time.monotonic()
    messages = [ChatMessage("system", PERSONA), ChatMessage("user", text)]

    async def speak(phrase):
        if not await say(output, phrase, events, timeline=timing):
            raise AudioUnavailable("Playback failed")

    async def stream_and_play():
        answer = asyncio.create_task(stream_answer(
            provider, messages, cancel, speak, events, show_dialogue=False, timeline=timing,
        ))
        try:
            await asyncio.sleep(0)
            await output.prepare()
            await answer
        finally:
            cancel.set()
            if not answer.done():
                answer.cancel()
            await asyncio.gather(answer, return_exceptions=True)

    try:
        async with asyncio.timeout(12):
            await stream_and_play()
    except TimeoutError:
        return "reply_timeout"
    except ReplyUnavailable as error:
        return error.code
    except AudioUnavailable:
        return "output_error"
    return "played" if timing.audible_start is not None else "no_audio"


async def run(cache: Path, trial: int | None, *, wait_for_start: bool, winter_question: bool,
              diagnose_input: bool = False):
    import numpy as np
    import sherpa_onnx
    import sounddevice as sd

    cfg = load_config(Path("config.chatgpt.example.yaml"))
    input_device = resolve_wasapi_device(sd, "input", name="Intel")
    output_device = None if diagnose_input else resolve_wasapi_device(sd, "output", name="Realtek")
    vosk = VoskModel(cache / "vosk-model-small-ru-0.22", cfg.wake_word)
    piper = None if diagnose_input else PiperSynthesizer(cache / f"{cfg.voice}.onnx")
    model = cache / "gigaam-v4-ctc-e2e"
    gigaam = sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
        str(model / "model.int8.onnx"), str(model / "tokens.txt"), feature_dim=64, num_threads=3,
    )
    decode_gigaam(gigaam, np.zeros(SPEECH_RATE // 2, dtype=np.int16), np)
    print(f"DEVICES input={input_device} output={output_device}", flush=True)
    for index, (engine, expected) in enumerate(TRIALS, 1):
        if trial is not None and index != trial:
            continue
        if winter_question and index >= 3:
            expected = WINTER_QUESTION
        phrase = f"Джарвис, {expected[0].lower() + expected[1:]}"
        if wait_for_start:
            print(f"WAIT {index}/{len(TRIALS)} «{phrase}»", flush=True)
            try:
                if input().strip().lower() == "stop":
                    return 0
            except EOFError:
                return 0
        events = TrialEvents()
        source = WasapiInput(sd, device=input_device)
        source.open()
        print(f"READY {index}/{len(TRIALS)} «{phrase}»", flush=True)
        try:
            turn, question = await capture(source, vosk, cfg, events)
        finally:
            source.close()
        print(f"CAPTURE trial={index} "
              + " ".join(f"{key}={value}" for key, value in source.capture_stats().items())
              + f" decode_max_ms={events.max_decode_ms:.1f} gaps_after_wake={events.gaps_after_wake}",
              flush=True)
        if turn is None or turn.kind not in {"question", "empty"} or events.gaps_after_wake:
            outcome = turn.kind if turn is not None else "no_complete_turn"
            print(f"RESULT trial={index} engine={engine} result={outcome} "
                  f"wakes={events.wakes} gaps={events.gaps} "
                  f"peak_rms={events.peak_rms:.1f} voiced_frames={events.voiced_frames}", flush=True)
            continue

        timing = turn.timing
        pcm = np.frombuffer(b"".join(question.frames), dtype=np.int16)

        def transcribe_candidate():
            started = time.monotonic()
            text = decode_gigaam(gigaam, pcm, np)
            return text, time.monotonic() - started

        gigaam_text, gigaam_seconds = ("", 0.0)
        if engine == "gigaam":
            gigaam_text, gigaam_seconds = transcribe_candidate()
        answer_text = turn.text if engine == "vosk" else gigaam_text
        if diagnose_input:
            outcome = "diagnosis_only"
        elif equivalent(answer_text) == equivalent(expected):
            provider = build_provider(cfg, events, confirm_plan_only=True)
            output = LocalSpeechOutput(piper, WasapiPlayer(sd, events, device=output_device))
            try:
                outcome = await reply(provider, output, events, timing, answer_text)
            finally:
                await output.close()
                await provider.close()
        else:
            outcome = "selected_transcript_mismatch"
        if engine == "vosk":
            gigaam_text, gigaam_seconds = transcribe_candidate()

        def from_voice(at):
            return round((at - question.voice_end) * 1000, 1) if at and question.voice_end else "n/a"

        stages = timing.summary()
        print(
            f"RESULT trial={index} engine={engine} result={outcome} wakes={events.wakes} gaps={events.gaps} "
            f"vosk_exact={equivalent(turn.text) == equivalent(expected)} "
            f"gigaam_exact={equivalent(gigaam_text) == equivalent(expected)} "
            f"vad_to_endpoint_audio_ms={from_voice(timing.endpoint_audio)} "
            f"vad_to_vosk_ready_ms={from_voice(timing.endpoint)} "
            f"vosk_finish_ms={(timing.endpoint-question.finish_start)*1000:.1f} "
            f"gigaam_decode_ms={gigaam_seconds*1000:.1f} "
            f"vad_to_gigaam_ready_est_ms={from_voice(question.finish_start + gigaam_seconds)} "
            f"vad_to_request_ms={from_voice(timing.request)} "
            f"vad_to_audible_ms={from_voice(timing.audible_start)} "
            f"request_to_first_delta_ms={stages.get('request_to_first_delta_ms', 'n/a')} "
            f"first_delta_to_first_phrase_ms={stages.get('first_delta_to_first_phrase_ms', 'n/a')} "
            f"first_phrase_to_first_pcm_ms={stages.get('first_phrase_to_first_pcm_ms', 'n/a')} "
            f"first_pcm_to_audible_ms={stages.get('first_pcm_to_audible_ms', 'n/a')} "
            f"request_to_audible_ms={stages.get('request_to_audible_ms', 'n/a')} "
            f"tokens={events.tokens}",
            flush=True,
        )
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Require the owner's audio-test consent")
    parser.add_argument("--confirm-plan-only", action="store_true", help="Confirm paid credits are disabled")
    parser.add_argument("--speech-cache", type=Path, default=Path(".jarvis-local/speech"))
    parser.add_argument("--trial", type=int, choices=range(1, len(TRIALS) + 1))
    parser.add_argument("--wait-for-start", action="store_true",
                        help="Wait for Enter before each microphone window, or type stop")
    parser.add_argument("--winter-question", action="store_true",
                        help="Use the winter daylight question instead of arithmetic in trials 3 and 4")
    parser.add_argument("--diagnose-input", action="store_true",
                        help="Capture and compare locally without opening speakers or calling ChatGPT")
    args = parser.parse_args()
    if not args.live or (not args.diagnose_input and not args.confirm_plan_only):
        parser.error("Audio consent is required. Reply playback also requires plan-only confirmation")
    if importlib.util.find_spec("jarvis_plan") is None:
        parser.error("Run from the project root with PYTHONPATH=src;. on Windows")
    return asyncio.run(run(args.speech_cache, args.trial, wait_for_start=args.wait_for_start,
                           winter_question=args.winter_question, diagnose_input=args.diagnose_input))


if __name__ == "__main__":
    raise SystemExit(main())

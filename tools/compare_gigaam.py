"""Compare GigaAM full-utterance CTC with the integrated Vosk path in memory."""

import argparse
import socket
import time
from collections import defaultdict
from pathlib import Path
from unittest.mock import patch

from jarvis.audio import Frame
from jarvis.config import load_config
from jarvis.output import PiperSynthesizer
from jarvis.speech import VoskModel, normalize, reset_activity
from jarvis.voice import Turn, VoiceTurns
from speech_probe import fixture, summary
from voice_replay import CASES, CONDITIONS, WakeCount, replay

QUESTIONS = (
    "Почему небо голубое?",
    "Сколько будет два плюс два?",
    "Какое число я назвал?",
    "Расскажи короткую историю про автобус.",
    "Какая завтра будет погода?",
    "Почему зимой темнеет раньше?",
)


def classify(text: str, wake_word: str) -> Turn | None:
    first, _, suffix = normalize(text).partition(" ")
    if first != normalize(wake_word):
        return None
    if not suffix:
        return Turn("greeting")
    if suffix == "отбой":
        return Turn("exit")
    return Turn("question", suffix)


def decode_gigaam(model, pcm, np):
    stream = model.create_stream()
    stream.accept_waveform(16000, pcm.astype(np.float32) / 32768)
    model.decode_stream(stream)
    return stream.result.text


def decode_vosk(model, pcm):
    decoder = model.decoder(0)
    result = decoder.feed(Frame(0, 0.0, pcm.tobytes()))
    tail = decoder.finish()
    return " ".join(part for part in (result.text if result.final else "", tail.text) if part)


def compare_questions(vosk, gigaam, voice, np) -> None:
    decoders = {
        "Vosk": lambda pcm: decode_vosk(vosk, pcm),
        "GigaAM": lambda pcm: decode_gigaam(gigaam, pcm, np),
    }
    samples = {name: [] for name in decoders}
    totals = {name: 0 for name in decoders}
    with_numbers = {name: 0 for name in decoders}
    warmup = fixture(voice, "Сегодня тихий вечер.", 1.0, False)
    for decode in decoders.values():
        decode(warmup)
    for phrase in QUESTIONS:
        hits = {name: 0 for name in decoders}
        expected = normalize(phrase)
        for speed, noisy in CONDITIONS:
            pcm = fixture(voice, phrase, speed, noisy)
            for name, decode in decoders.items():
                started = time.perf_counter()
                result = decode(pcm)
                samples[name].append(1000 * (time.perf_counter() - started))
                words = normalize(result)
                hits[name] += words == expected
                # The arithmetic fixture is the only question containing a number.
                folded = " ".join("два" if word == "2" else word for word in words.split())
                with_numbers[name] += folded == expected
        print(f"{phrase} Vosk {hits['Vosk']}/3, GigaAM {hits['GigaAM']}/3")
        for name in decoders:
            totals[name] += hits[name]
    for name, timings in samples.items():
        print(f"{name} exact {totals[name]}/{len(timings)}, "
              f"with 2/два equivalence {with_numbers[name]}/{len(timings)}; "
              f"ready-clip decode ms: {summary(timings)}")


def run(cache: Path, *, questions_only: bool = False) -> int:
    import numpy as np
    import psutil
    import sherpa_onnx

    gigaam_dir = cache / "gigaam-v4-ctc-e2e"
    model_path = gigaam_dir / "model.int8.onnx"
    tokens_path = gigaam_dir / "tokens.txt"
    if not model_path.is_file() or not tokens_path.is_file():
        print(f"Missing GigaAM model or tokens in {gigaam_dir}. See README.")
        return 2

    config = load_config(Path("config.example.yaml"))
    piper = PiperSynthesizer(cache / f"{config.voice}.onnx")
    vosk = VoskModel(cache / "vosk-model-small-ru-0.22", config.wake_word)
    process = psutil.Process()
    rss_before = process.memory_info().rss
    started = time.perf_counter()
    gigaam = sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
        str(model_path), str(tokens_path), feature_dim=64, num_threads=3,
    )
    load_ms = 1000 * (time.perf_counter() - started)
    rss_loaded = process.memory_info().rss
    rss_max = rss_loaded
    if questions_only:
        compare_questions(vosk, gigaam, piper.voice, np)
        return 0

    counts = defaultdict(lambda: [0, 0, 0])
    suffix_counts = defaultdict(lambda: [0, 0])
    timings = defaultdict(list)
    for name, phrase, expected in CASES:
        group = "negative" if expected is None else name
        for speed, noisy in CONDITIONS:
            pcm = fixture(piper.voice, phrase, speed, noisy)
            events = WakeCount()
            turns = VoiceTurns(vosk.decoder, config, events, wake_decoder_factory=vosk.wake_decoder)
            reset_activity()
            started = time.perf_counter()
            vosk_turns = replay(turns, pcm)
            timings["Vosk replay CPU wall"].append(1000 * (time.perf_counter() - started))
            vosk_correct = vosk_turns == ([] if expected is None else [expected])
            vosk_correct &= events.count == int(expected is not None)
            started = time.perf_counter()
            transcript = decode_gigaam(gigaam, pcm, np)
            timings["GigaAM whole-clip decode"].append(1000 * (time.perf_counter() - started))
            gigaam_correct = classify(transcript, config.wake_word) == expected
            if expected is not None and expected.kind == "question":
                suffix_counts[group][0] += normalize(transcript).partition(" ")[2] == expected.text
                suffix_counts[group][1] += 1
            rss_max = max(rss_max, process.memory_info().rss)
            counts[group][0] += vosk_correct
            counts[group][1] += gigaam_correct
            counts[group][2] += 1

    for group, (vosk_hits, gigaam_hits, total) in counts.items():
        print(f"{group}: Vosk {vosk_hits}/{total}, GigaAM {gigaam_hits}/{total}")
    for group, (hits, total) in suffix_counts.items():
        print(f"{group}: GigaAM exact suffix after first token {hits}/{total}")
    for label, values in timings.items():
        print(f"{label} ms: {summary(values)}")
    print(f"GigaAM load_ms={load_ms:.1f} rss_increment_mb={(rss_loaded-rss_before)/1e6:.1f} "
          f"combined_rss_max_mb={rss_max/1e6:.1f}", flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--speech-cache", type=Path, default=Path(".jarvis-local/speech"))
    parser.add_argument("--questions-only", action="store_true",
                        help="Measure both recognizers on the same completed questions without wake")
    args = parser.parse_args()
    with patch.object(socket, "socket", side_effect=AssertionError("Unexpected network")):
        return run(args.speech_cache, questions_only=args.questions_only)


if __name__ == "__main__":
    raise SystemExit(main())

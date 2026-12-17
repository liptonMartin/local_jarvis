"""Offline Windows speech qualification. Live microphone use requires --live."""
import argparse
import io
import json
import math
import os
import statistics
import subprocess
import tempfile
import time
import wave
from importlib.metadata import version
from pathlib import Path

import numpy as np
import onnxruntime as ort
import psutil
import sounddevice as sd
from piper import PiperVoice, SynthesisConfig
from piper.config import PiperConfig
from scipy.signal import chirp, correlate, resample_poly
from vosk import KaldiRecognizer, Model, SetLogLevel

CACHE = Path(".jarvis-local/speech")
RATE = 16000
WAKE = "джарвис"
QUESTION = "сколько будет два плюс два"
SHORT = "Проверка звука. Слышно хорошо?"
LONG = "Сегодня мы проверяем голос на ноутбуке. Сначала звучит короткая фраза, затем длинная. После небольшой паузы проверка закончится."
NEGATIVES = (
    "Сегодня тихий вечер", "Сколько будет два плюс два?", "Что такое сервис?",
    "Дарья, сколько времени?", "Жар висит над землёй", "Здравствуй, Борис",
    "Джаз звучит по радио", "Проверь сервис доставки", "Два плюс два будет четыре",
    "Почему небо голубое?", "Сервис техподдержки закрыт", "Я ведь уже говорил",
    "Борис ушёл домой", "Жарко на улице", "Джазовый концерт начался",
    "Джарвисон живёт в романе", "Произнеси слово Джарвис", "Марс виден утром",
)
BLOCK = RATE // 50
GRAMMARS = (
    ("free", None),
    ("name+unknown", [WAKE, "[unk]"]),
    ("name+question+unknown", [WAKE, f"{WAKE} {QUESTION}", "[unk]"]),
    ("name+distractors", [WAKE, "[unk]", "сервис", "жар висит", "борис", "джаз",
                          "я весь", "я ведь", "дарья", "джем", "жар", "два"]),
)


def load(bounded_piper=False):
    SetLogLevel(-1)
    start = time.perf_counter()
    model = Model(str(CACHE / "vosk-model-small-ru-0.22"))
    vosk_ms = (time.perf_counter() - start) * 1000
    start = time.perf_counter()
    voice_path = CACHE / "ru_RU-denis-medium.onnx"
    if bounded_piper:
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.enable_cpu_mem_arena = False
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        config_path = voice_path.with_suffix(".onnx.json")
        config = PiperConfig.from_dict(json.loads(config_path.read_text(encoding="utf-8")))
        voice = PiperVoice(ort.InferenceSession(str(voice_path), sess_options=options,
                                               providers=["CPUExecutionProvider"]), config)
    else:
        voice = PiperVoice.load(voice_path, use_cuda=False)
    print(f"Loaded Vosk {vosk_ms:.1f} ms, Piper {(time.perf_counter()-start)*1000:.1f} ms")
    print(f"Piper {version('piper-tts')}, ONNX providers: {voice.session.get_providers()}")
    print("Exact vocabulary ID:", model.vosk_model_find_word(WAKE))
    return model, voice


def resample(pcm, source, target):
    if source == target:
        return pcm
    divisor = math.gcd(source, target)
    audio = resample_poly(pcm.astype(np.float32), target // divisor, source // divisor)
    return np.clip(np.rint(audio), -32768, 32767).astype("<i2")


def recognition(model, blocks, grammar=None):
    recognizer = KaldiRecognizer(model, RATE, json.dumps(grammar, ensure_ascii=False)) if grammar else KaldiRecognizer(model, RATE)
    texts = []
    partial_at = None
    endpoint_at = None
    frames = 0
    for block in blocks:
        frames += len(block) // 2
        if recognizer.AcceptWaveform(block):
            text = json.loads(recognizer.Result())["text"]
            texts.append(text)
            if text.startswith(WAKE) and endpoint_at is None:
                endpoint_at = frames / RATE
        elif partial_at is None:
            partial = json.loads(recognizer.PartialResult())["partial"]
            if partial.split()[:1] == [WAKE]:
                partial_at = frames / RATE
    texts.append(json.loads(recognizer.FinalResult())["text"])
    return " ".join(filter(None, texts)), partial_at, endpoint_at


def blocks_for(pcm):
    return (pcm[offset:offset + BLOCK].tobytes() for offset in range(0, len(pcm), BLOCK))


def piper_chunks(voice, phrase, speed=None):
    if speed is None:
        return voice.synthesize(phrase)
    config = SynthesisConfig(length_scale=speed, noise_scale=0, noise_w_scale=0)
    return voice.synthesize(phrase, syn_config=config)


def fixture(voice, phrase, speed, noisy):
    chunks = list(piper_chunks(voice, phrase, speed))
    pcm = resample(np.concatenate([chunk.audio_int16_array for chunk in chunks]),
                   chunks[0].sample_rate, RATE)
    pcm = np.pad(pcm, (RATE // 5, RATE * 6 // 5))
    if noisy:
        rng = np.random.default_rng(1)
        pcm = np.clip(pcm.astype(float) + rng.normal(0, 250, len(pcm)), -32768, 32767).astype("<i2")
    return pcm


def summary(values):
    return "n/a" if not values else (
        f"n={len(values)} median={statistics.median(values):.1f} "
        f"p95={sorted(values)[math.ceil(.95 * len(values)) - 1]:.1f} "
        f"max={max(values):.1f}"
    )


def whisper_text(pcm):
    executable = CACHE / "whisper/Release/whisper-cli.exe"
    model_path = CACHE / "ggml-base-q5_1.bin"
    if not executable.is_file() or not model_path.is_file():
        raise SystemExit("Install the optional whisper.cpp assets from the benchmark instructions.")
    audio = io.BytesIO()
    with wave.open(audio, "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        wav.writeframes(pcm.tobytes())
    # The Windows CLI maps "-of -" to CON, outside redirected stdout.
    with tempfile.TemporaryDirectory(dir=CACHE) as scratch:
        output = Path(scratch) / "synthetic"
        subprocess.run(
            [str(executable), "-m", str(model_path), "-l", "ru", "-t", "4",
             "-ng", "-np", "-nt", "-nf", "-otxt", "-of", str(output), "-f", "-"],
            input=audio.getvalue(), capture_output=True, timeout=40, check=True,
        )
        return output.with_suffix(".txt").read_text(encoding="utf-8").strip()


def load_zipformer():
    import sherpa_onnx

    directory = CACHE / "sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16"
    return sherpa_onnx.OnlineRecognizer.from_transducer(
        tokens=str(directory / "tokens.txt"),
        encoder=str(directory / "encoder.int8.onnx"),
        decoder=str(directory / "decoder.onnx"),
        joiner=str(directory / "joiner.int8.onnx"),
        provider="cpu", num_threads=2, sample_rate=RATE, model_type="zipformer2",
    )


def zipformer_text(recognizer, pcm):
    stream = recognizer.create_stream()
    audio = pcm.astype(np.float32) / 32768
    for offset in range(0, len(audio), BLOCK):
        stream.accept_waveform(RATE, audio[offset:offset + BLOCK])
        while recognizer.is_ready(stream):
            recognizer.decode_stream(stream)
    stream.input_finished()
    while recognizer.is_ready(stream):
        recognizer.decode_stream(stream)
    return recognizer.get_result(stream)


def fixtures(model, voice, cases, compare_whisper, compare_zipformer):
    zipformer = load_zipformer() if compare_zipformer else None
    grammars = GRAMMARS if model.vosk_model_find_word(WAKE) >= 0 else GRAMMARS[:1]
    phrases = (WAKE, f"{WAKE}, {QUESTION}?", *NEGATIVES, f"{WAKE} {QUESTION}?",
               f"{WAKE} почему небо голубое?", f"{WAKE} какая завтра погода?")
    if cases and any(index < 0 or index >= len(phrases) for index in cases):
        raise SystemExit(f"Fixture IDs range from 0 to {len(phrases)-1}.")
    for phrase_id, phrase in enumerate(phrases):
        if cases and phrase_id not in cases:
            continue
        for speed, noisy in ((0.85, False), (1.0, False), (1.15, True)):
            pcm = fixture(voice, phrase, speed, noisy)
            results = []
            for label, grammar in grammars:
                start = time.perf_counter()
                words, partial, endpoint = recognition(model, blocks_for(pcm), grammar)
                elapsed = (time.perf_counter() - start) * 1000
                results.append(f"{label}={words!r} decode_wall={elapsed:.0f}ms partial={partial} endpoint={endpoint}")
            if zipformer is not None:
                start = time.perf_counter()
                words = zipformer_text(zipformer, pcm)
                elapsed = (time.perf_counter() - start) * 1000
                results.append(f"zipformer={words!r} decode_wall={elapsed:.0f}ms")
            if compare_whisper:
                start = time.perf_counter()
                words = whisper_text(pcm)
                elapsed = (time.perf_counter() - start) * 1000
                results.append(f"whisper={words!r} cold_wall={elapsed:.0f}ms")
            print(f"fixture={phrase_id} length_scale={speed} noise={noisy} " + " | ".join(results))


def devices():
    print(sd.query_devices())
    api = next(api for api in sd.query_hostapis() if "WASAPI" in api["name"])
    for direction in ("input", "output"):
        index = api[f"default_{direction}_device"]
        if index < 0:
            print(f"WASAPI default {direction}: unavailable")
            continue
        device = sd.query_devices(index)
        check = getattr(sd, f"check_{direction}_settings")
        for rate in sorted({16000, 22050, int(device["default_samplerate"])}):
            try:
                check(index, channels=1, dtype="int16", samplerate=rate)
            except sd.PortAudioError as error:
                print(f"WASAPI {direction} mono int16 {rate}: {error}")
            else:
                print(f"WASAPI {direction} mono int16 {rate}: accepted")
    return api


def voice_timings(voice):
    for phrase in (SHORT, LONG):
        results = []
        for trial in range(10):
            start = time.perf_counter()
            chunks = iter(piper_chunks(voice, phrase))
            first = next(chunks)
            first_ms = (time.perf_counter() - start) * 1000
            duration = sum(len(chunk.audio_int16_array) / chunk.sample_rate for chunk in (first, *chunks))
            results.append((first_ms, (time.perf_counter() - start) * 1000, duration))
        cols = list(zip(*results))
        print(f"Piper {len(phrase)} chars first chunk ms: cold={cols[0][0]:.1f} {summary(cols[0][1:])}")
        print(f"Piper {len(phrase)} chars total ms: cold={cols[1][0]:.1f} {summary(cols[1][1:])}; audio s={cols[2][0]:.2f}")


def resources(model, voice):
    process = psutil.Process()
    logical = os.cpu_count()
    fixture_pcm = fixture(voice, f"{WAKE}, {QUESTION}?", 1, False)
    recognizer = KaldiRecognizer(model, RATE)
    silence = bytes(BLOCK * 2)
    for phase, seconds in (("idle", 60), ("active", 15)):
        peak = process.memory_info().rss
        start = time.perf_counter()
        cpu = time.process_time()
        samples = 0
        while (elapsed := time.perf_counter() - start) < seconds:
            if phase == "idle":
                recognizer.AcceptWaveform(silence)
                samples += 1
                time.sleep(max(0, start + samples * BLOCK / RATE - time.perf_counter()))
            else:
                list(piper_chunks(voice, LONG))
                recognition(model, blocks_for(fixture_pcm))
                samples += 1
            peak = max(peak, process.memory_info().rss)
        cpu_pct = 100 * (time.process_time() - cpu) / (elapsed * logical)
        print(f"{phase}: {elapsed:.2f}s, CPU={cpu_pct:.2f}% of {logical}, "
              f"RSS final={process.memory_info().rss/1e6:.1f} MB sampled max={peak/1e6:.1f} MB, "
              f"process peak={process.memory_info().peak_wset/1e6:.1f} MB, iterations={samples}")


def capture_blocks(stream, rate, seconds, state):
    frames = rate // 50
    for _ in range(seconds * 50):
        raw, overflowed = stream.read(frames)
        state["overflows"] += int(overflowed)
        pcm = np.frombuffer(raw, dtype="<i2")
        state["peak"] = max(state["peak"], np.max(np.abs(pcm.astype(np.int32))))
        yield resample(pcm, rate, RATE).tobytes()


def device_check():
    api = devices()
    input_id = api["default_input_device"]
    output_id = api["default_output_device"]
    if min(input_id, output_id) < 0:
        raise SystemExit("A default WASAPI endpoint is unavailable.")
    try:
        sd.RawInputStream(device=9999, channels=1, dtype="int16", samplerate=48000)
    except (ValueError, sd.PortAudioError):
        print("Invalid microphone selection reproduced. Reopening the default endpoint.")
    else:
        raise RuntimeError("Unexpected success opening an invalid device.")
    with sd.RawInputStream(device=input_id, channels=1, dtype="int16", samplerate=48000):
        with sd.RawOutputStream(device=output_id, channels=1, dtype="int16", samplerate=48000):
            print("Both endpoints opened and started. No PCM read or submitted.")


def echo_trial(model, voice, input_id, output_id, rate):
    input("Enter for quiet speaker/mic calibration. Keep silent until it ends: ")
    marker = (chirp(np.arange(rate // 10) / rate, 600, 0.1, 3200)
              * np.hanning(rate // 10) * 4000).astype("<i2")
    wake = next(iter(piper_chunks(voice, WAKE)))
    wake_pcm = resample(wake.audio_int16_array, wake.sample_rate, rate)
    pre_roll = rate // 3
    speaker = np.concatenate((np.zeros(pre_roll, dtype="<i2"), marker,
                              np.zeros(rate // 2, dtype="<i2"), wake_pcm,
                              np.zeros(rate * 6 // 5, dtype="<i2")))
    captured = np.zeros_like(speaker)
    offset = 0
    disruptions = 0

    def exchange(indata, outdata, frames, timing, status):
        nonlocal offset, disruptions
        count = min(frames, len(speaker) - offset)
        outdata.fill(0)
        outdata[:count, 0] = speaker[offset:offset + count]
        captured[offset:offset + count] = indata[:count, 0]
        disruptions += bool(status)
        offset += count
        if offset == len(speaker):
            raise sd.CallbackStop

    with sd.Stream(device=(input_id, output_id), channels=1, dtype="int16", samplerate=rate,
                   callback=exchange) as stream:
        deadline = time.monotonic() + len(speaker) / rate + 3
        while stream.active and time.monotonic() < deadline:
            time.sleep(0.02)
    mic = captured.astype(np.float64)
    template = marker.astype(np.float64)
    score = correlate(mic, template, mode="valid", method="fft")
    candidate = slice(max(0, pre_roll - rate // 4), pre_roll + rate // 2)
    lag = candidate.start + int(np.argmax(np.abs(score[candidate])))
    received = mic[lag:lag + len(template)]
    norm = np.linalg.norm(received) * np.linalg.norm(template)
    confidence = abs(score[lag]) / norm if norm else 0
    print(f"Acoustic marker correlation={confidence:.3f}, stream disruptions={disruptions}")
    if confidence >= 0.1 and not disruptions and offset == len(speaker):
        print(f"Duplex render-to-capture offset={(lag - pre_roll)*1000/rate:.1f} ms")
    else:
        print("Acoustic offset unavailable for this trial.")
    wake_start = pre_roll + len(marker) + rate // 2
    echo = resample(captured[wake_start - rate // 5:], rate, RATE)
    for label, grammar in GRAMMARS:
        words, _, _ = recognition(model, blocks_for(echo), grammar)
        print(f"Speaker-only {label}: wake_first={words.split()[:1] == [WAKE]}")


def play_phrases(voice, output_id, rate):
    for phrase in (SHORT, LONG):
        start = time.perf_counter()
        chunks = list(piper_chunks(voice, phrase))
        pcm = resample(np.concatenate([chunk.audio_int16_array for chunk in chunks]),
                       chunks[0].sample_rate, rate)
        above_floor = np.flatnonzero(np.abs(pcm.astype(np.int32)) >= 32)
        if not len(above_floor):
            raise RuntimeError("The synthetic output is silent.")
        onset = int(above_floor[0])
        offset = 0
        disruptions = 0
        render_ms = None

        def output(outdata, frames, timing, status):
            nonlocal offset, disruptions, render_ms
            count = min(frames, len(pcm) - offset)
            outdata.fill(0)
            outdata[:count, 0] = pcm[offset:offset + count]
            if offset <= onset < offset + count:
                dac_offset = timing.outputBufferDacTime - timing.currentTime
                if dac_offset > 0:
                    render_ms = 1000 * (time.perf_counter() - start + dac_offset + (onset-offset)/rate)
            disruptions += int(status.output_underflow or status.output_overflow)
            offset += count
            if offset == len(pcm):
                raise sd.CallbackStop

        ready_ms = (time.perf_counter() - start) * 1000
        with sd.OutputStream(device=output_id, channels=1, dtype="int16", samplerate=rate,
                             prime_output_buffers_using_stream_callback=True, callback=output) as stream:
            deadline = time.monotonic() + len(pcm) / rate + 3
            while stream.active and time.monotonic() < deadline:
                time.sleep(0.02)
            latency_ms = stream.latency * 1000
        rendered = offset == len(pcm)
        estimate = f"{render_ms:.1f} ms" if render_ms is not None else "unavailable"
        print(f"Playback {len(phrase)} chars: ready={ready_ms:.1f} ms, DAC estimate={estimate}, "
              f"output latency={latency_ms:.1f} ms, disruptions={disruptions}, all_pcm={rendered}")
        time.sleep(0.35)


def live(model, voice):
    api = devices()
    input_id = api["default_input_device"]
    output_id = api["default_output_device"]
    if input_id < 0 or output_id < 0:
        raise SystemExit("WASAPI endpoints unavailable. Enable the built-in microphone and speakers or use the interactive Windows session.")
    input_rate, output_rate = (int(sd.query_devices(index)["default_samplerate"])
                               for index in (input_id, output_id))
    print("Live local microphone trial. Only match flags and signal statistics are printed.")
    for phrase, expected, attempts in (
        ("Сегодня обычный день", None, 1),
        ("Джарвис", WAKE, 3),
        ("Джарвис, сколько будет два плюс два?", f"{WAKE} {QUESTION}", 3),
    ):
        for trial in range(1, attempts + 1):
            input(f"{trial}/{attempts}. Enter, then say «{phrase}» after GO: ")
            state = {"overflows": 0, "peak": 0}
            with sd.RawInputStream(device=input_id, samplerate=input_rate,
                                   channels=1, dtype="int16", blocksize=input_rate // 50) as stream:
                print("GO", flush=True)
                captured = list(capture_blocks(stream, input_rate, 4, state))
            print(f"trial={trial} {state}")
            for label, grammar in GRAMMARS:
                words, partial, endpoint = recognition(model, captured, grammar)
                wake_first = words.split()[:1] == [WAKE]
                match = words == expected if expected else not wake_first
                print(f"{label}: match={match} wake_first={wake_first} "
                      f"question_intact={words.endswith(QUESTION)} partial_s={partial} endpoint_s={endpoint}")
            del captured
    input("Enter to play the short and long Denis phrases: ")
    play_phrases(voice, output_id, output_rate)
    if input_rate == output_rate:
        echo_trial(model, voice, input_id, output_id, output_rate)
    print("Report whether both phrases were audible, distinctly male and intelligible. Do not share a recording.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("devices", "device-check", "bench", "fixtures", "play", "live"))
    parser.add_argument("--live", action="store_true", help="enable an intentional local microphone trial")
    parser.add_argument("--case", type=int, action="append", help="limit fixtures to the given ID")
    parser.add_argument("--compare-whisper", action="store_true", help="run optional CPU Whisper on synthetic fixtures")
    parser.add_argument("--bounded-piper", action="store_true", help="test two threads and no ONNX arena")
    parser.add_argument("--compare-zipformer", action="store_true", help="run optional CPU Zipformer on synthetic fixtures")
    args = parser.parse_args()
    if args.mode == "live" and not args.live:
        parser.error("live mode requires --live")
    try:
        if args.mode == "device-check":
            device_check()
            return
        if args.mode == "devices":
            devices()
            return
        model, voice = load(args.bounded_piper)
        if args.mode == "bench":
            voice_timings(voice)
            resources(model, voice)
        elif args.mode == "fixtures":
            fixtures(model, voice, args.case, args.compare_whisper, args.compare_zipformer)
        elif args.mode == "play":
            output_id = devices()["default_output_device"]
            if output_id < 0:
                raise SystemExit("No default WASAPI output endpoint.")
            play_phrases(voice, output_id, int(sd.query_devices(output_id)["default_samplerate"]))
        else:
            live(model, voice)
    except sd.PortAudioError as error:
        raise SystemExit(f"Audio endpoint unavailable: {error}. Check Windows microphone permissions "
                         "and endpoint selection, then rerun the probe.") from error


if __name__ == "__main__":
    main()

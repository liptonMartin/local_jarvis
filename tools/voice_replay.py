"""Replay synthetic S1 PCM through the integrated wake and question decoder."""

import argparse
import gc
import os
import socket
import time
from pathlib import Path
from unittest.mock import patch

from jarvis.audio import Frame, SPEECH_BLOCK, SPEECH_RATE
from jarvis.config import load_config
from jarvis.output import PiperSynthesizer
from jarvis.speech import VoskModel, observe_frame, reset_activity
from jarvis.voice import Turn, VoiceTurns
from speech_probe import NEGATIVES, fixture

CASES = (
    ("isolated", "Джарвис", Turn("greeting")),
    ("continuous_arithmetic", "Джарвис, сколько будет два плюс два?",
     Turn("question", "сколько будет два плюс два")),
    ("continuous_sky", "Джарвис, почему небо голубое?",
     Turn("question", "почему небо голубое")),
    ("continuous_no_comma", "Джарвис сколько будет два плюс два",
     Turn("question", "сколько будет два плюс два")),
    ("wake_exit", "Джарвис, отбой", Turn("exit")),
    *((f"negative_{index:02}", phrase, None) for index, phrase in enumerate(NEGATIVES)),
)
CONDITIONS = ((0.85, False), (1.0, False), (1.15, True))


class WakeCount:
    def __init__(self):
        self.count = 0

    def event(self, name, **fields):
        self.count += int(name == "WAKE")


def replay(turns, pcm):
    observed = []
    for start in range(0, len(pcm), SPEECH_BLOCK):
        frame = Frame(start, start / SPEECH_RATE,
                      pcm[start:start + SPEECH_BLOCK].tobytes())
        observe_frame(frame.pcm)
        turn = turns.feed(frame)
        if turn is not None:
            observed.append(turn)
    return observed


def resources(model, piper, config):
    import psutil

    process = psutil.Process()
    turns = VoiceTurns(model.decoder, config, WakeCount(),
                       wake_decoder_factory=model.wake_decoder)
    pcm = fixture(piper.voice, CASES[2][1], 1.0, False)
    phrase = "Проверочная фраза. Проверка завершена."
    replay(turns, pcm)
    piper.render(phrase)
    turns.reset()
    gc.collect()
    idle = process.memory_info().rss
    silence = bytes(SPEECH_BLOCK * 2)
    cpu = time.process_time()
    started = time.perf_counter()
    for index in range(3000):
        wait = started + index * .02 - time.perf_counter()
        if wait > 0:
            time.sleep(wait)
        turns.feed(Frame(index * SPEECH_BLOCK, index * .02, silence))
        if index % 50 == 0:
            idle = max(idle, process.memory_info().rss)
    elapsed = time.perf_counter() - started
    cpu_pct = (time.process_time() - cpu) / elapsed / os.cpu_count() * 100
    print(f"idle_s={elapsed:.1f} cpu_pct={cpu_pct:.2f} rss_max_mb={idle / 1e6:.1f}")
    for _ in range(6):
        turns.reset()
        replay(turns, pcm)
        piper.render(phrase)
    print(f"active_peak_mb={process.memory_info().peak_wset / 1e6:.1f}")


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--case", action="append", choices=[case[0] for case in CASES])
    mode.add_argument("--resources", action="store_true", help="Measure 60 seconds of synthetic idle")
    args = parser.parse_args()
    cache = Path(".jarvis-local/speech")
    config = load_config()
    with patch.object(socket, "socket", side_effect=AssertionError("Unexpected network")):
        model = VoskModel(cache / "vosk-model-small-ru-0.22", config.wake_word)
        piper = PiperSynthesizer(cache / f"{config.voice}.onnx")
        if args.resources:
            resources(model, piper, config)
            return 0
        by_group = {}
        for name, phrase, expected in CASES:
            if args.case and name not in args.case:
                continue
            success = 0
            for speed, noisy in CONDITIONS:
                events = WakeCount()
                turns = VoiceTurns(model.decoder, config, events,
                                   wake_decoder_factory=model.wake_decoder)
                reset_activity()
                observed = replay(turns, fixture(piper.voice, phrase, speed, noisy))
                if expected is None:
                    success += int(not observed and events.count == 0)
                else:
                    success += int(observed == [expected] and events.count == 1)
            group = "negative" if expected is None else name
            hits, count = by_group.get(group, (0, 0))
            by_group[group] = hits + success, count + len(CONDITIONS)
            if expected is not None or success != len(CONDITIONS):
                print(f"{name}: {success}/{len(CONDITIONS)}", flush=True)
    for group, counts in by_group.items():
        print(f"total {group}: {counts[0]}/{counts[1]}", flush=True)
    return int(any(hits != count for hits, count in by_group.values()))


if __name__ == "__main__":
    raise SystemExit(main())

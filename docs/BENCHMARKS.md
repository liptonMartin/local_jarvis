# S1 · Local speech qualification

## Run conditions and artifacts

Tests ran on the project laptop with Windows x64, Core i5-13500H and CPython 3.13.3. The probe used model files already on disk, CPU inference and no cloud model. Synthetic PCM and live capture buffers exist only in memory. Fixtures are deterministic Piper speech at length scales 0.85, 1.00 and 1.15. The third variant adds seeded white noise at 250 PCM counts RMS after 16 kHz conversion. These are one synthetic speaker and three conditions. Multiple variants do not substitute for distinct speakers or acoustic room noise.

| Asset | Bytes | SHA-256 |
| --- | ---: | --- |
| [Alpha Cephei Vosk Russian small 0.22 ZIP](https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip) | 46,236,750 | `961d5ff98a17f4aa6de69864d0aa71fa5bac682301d2b5d17a3f24c5c99a46d4` |
| [Piper Denis medium ONNX and JSON](https://huggingface.co/rhasspy/piper-voices/tree/main/ru/ru_RU/denis/medium) ONNX | 63,221,984 | `879bc365cb14d1380e3f5ed6044162ccf54c99f6161871569b7f830aec3ce841` |
| Denis JSON | 6,196 | `5891b94580ae739a8cdc5d17591db6800333f85164d13599aca893883d99b9eb` |
| Denis model card | 418 | `917110d5056810771fd3daea2644bbadf1341816b7631f2043b33be245903432` |

The Vosk runtime and Russian small model are Apache 2.0 per [PyPI](https://pypi.org/project/vosk/0.3.45/) and the [model catalog](https://alphacephei.com/vosk/models). [Piper 1.5.0](https://pypi.org/project/piper-tts/1.5.0/) is GPL-3.0-or-later. The downloaded Denis card lists CC0 for the Russian training dataset and Flemish rdh base and requires Piper ≥1.5. The [Piper licensing guide](https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/COMMERCIAL_USE.md) describes voice and dataset terms separately. The probe imports separately installed packages and bundles neither engine nor model. Review terms before distribution.

The experimental lock records what ran. PyPI supplied the Vosk universal Windows x64 wheel, the Piper CPython abi3 x64 wheel and Windows wheels for sounddevice, psutil, SciPy and ONNX Runtime. Vosk's pure-Python SRT dependency 3.5.3 required a source build. The all-binary installation failed at SRT, then the targeted exception passed. ONNX Runtime reported only `CPUExecutionProvider`. Vosk loaded its local graph and exposed vocabulary ID 211934 for the exact word. The first pass used 1.4.1 for exploration. The supported [Piper 1.5.0 Windows wheel](https://pypi.org/project/piper-tts/1.5.0/#files) was then SHA-256 verified, installed with pathvalidate and retested. The index and direct CDN temporarily failed after initial setup. An existing local loopback test also failed during that interval with WinError 10055. All 21 existing tests and the S1 pip dependency check passed after recovery.

## Audio endpoints

PortAudio via sounddevice 0.5.5 enumerated MME, DirectSound and WASAPI endpoints. The selected candidate is WASAPI shared with the built-in Intel Smart Sound mic array (up to 4 input channels) and Realtek speakers (2 output channels). Mono signed 16-bit PCM at 48 kHz passed format negotiation in both directions. Both rejected 16 and 22.05 kHz with PortAudio -9997 in the tested configuration. The probe converts input to 16 kHz for Vosk and output from Denis's 22.05 kHz to 48 kHz. System.Speech exposed only Microsoft Zira Desktop (female, en-US) in this session. Pavel was unavailable in that API.

WASAPI format negotiation gives endpoint availability evidence. See [Microsoft's WASAPI reference](https://learn.microsoft.com/en-us/windows/win32/coreaudio/wasapi) for the optional capture-side AEC control. PortAudio's tested stream configuration does not request an echo reference. The live command checks the untreated speaker-only path with a synthetic wake clip and measures a known acoustic marker in full duplex. If necessary, test a communications capture stream with a native render reference first, then a software AEC with that reference. Require echo-only, human-only and overlapping speech checks before adopting either option. Keep M4 full-duplex interruption.

## Recognition and interpretation

The fixture suite uses 20 ms PCM blocks. Each decoded result has its first wake-bearing partial and first wake-bearing endpoint on the input sample timeline. These timestamps include a 200 ms lead-in and are not calibrated wake-to-audio latencies. Free-mode decoding receives the entire utterance and preserves the original question audio for evaluation. The phrase grammar is deliberately overfitted and serves as an experiment. A trigger that treats the first partial as decisive is less conservative than the final prefix results.

| Vosk setting | Name alone | Wake at start of arithmetic question | Full name and question | False start-of-utterance wakes | Negative partials starting with name |
| --- | ---: | ---: | ---: | ---: | ---: |
| Free decoding | 0/3 | 1/3 | 1/3 | 0/54 | 0/54 |
| Name plus unknown | 3/3 | 3/3 | 0/3 | 16/54 | 32/54 |
| Name, exact arithmetic question and unknown | 3/3 | 3/3 | 3/3 | 16/54 | 21/54 |
| Name, unknown and phonetic distractors | 0/3 | 2/3 | 0/3 | 0/54 | 1/54 |

Exploratory run with Piper 1.4.1 fixtures (IDs 0–19, 20 phrases × three conditions). “Что такое сервис?” and “Жар висит над землёй” triggered both narrow grammars in all three conditions. Free decoding retained the complete arithmetic suffix in 3/3, including the first word, but misheard the isolated wake word. A prompt that mentions the name later than the first token is counted as a negative. On continuous arithmetic, name-plus-unknown first reported the wake at 640/640/880 ms and endpointed at 1600/2080/1840 ms after fixture start. The grammar produced unknown tokens for the question, so its transcript cannot be used for the suffix. On standalone wake the same grammar reported partials at 640/640/880 ms and endpoints at 1600/1840/1840 ms after fixture start. Across all 60 inputs, decode work in wall time had median/p95/max 792/1635/2384 ms for free decoding and 73/165/227 ms for name-plus-unknown. Actual audio delivery and endpoint waiting are separate.

## Synthesis and joint CPU/RAM

Use `bench` with both models in one Python process. First chunk is ready-to-render PCM, prior to format conversion and speaker submission. The short phrase has two sentences, the long sample has three. Each row uses one first call for that phrase and nine repeats. The long phrase's first call occurs after the short group. Default Piper model settings are used on 1.5.0. Quantiles use nearest-rank p95. RSS values are decimal MB of Windows working set, which can include shared pages. CPU uses process CPU time divided by wall time and by 16 logical processors. There were no worker subprocesses. The idle simulation sends 3,000 silent 20 ms blocks over 60 seconds with both engines warm. Active mode repeatedly synthesizes the long phrase and decodes a complete arithmetic fixture over at least 15 seconds in the same process. It represents a stress loop and has no audio I/O. The app and its provider are outside this probe.

| Engine and metric | First call, ms | Warm median / p95 / max, ms (n=9) |
| --- | ---: | ---: |
| 1.5.0 default, short first PCM | 80.4 | 50.9 / 61.5 / 61.5 |
| 1.5.0 default, short all PCM | 119.9 | 92.8 / 111.1 / 111.1 |
| 1.5.0 default, long first PCM | 102.4 | 86.6 / 125.5 / 125.5 |
| 1.5.0 default, long all PCM | 307.5 | 270.9 / 397.4 / 397.4 |
| 1.4.1 exploratory, short first PCM | 2641.1 | 500.5 / 1607.3 / 1607.3 |
| 1.4.1 exploratory, short all PCM | 3809.4 | 985.1 / 2274.3 / 2274.3 |
| 1.4.1 exploratory, long first PCM | 990.8 | 682.9 / 19596.7 / 19596.7 |
| 1.4.1 exploratory, long all PCM | 2663.3 | 2548.5 / 42762.3 / 42762.3 |

Fresh process initialization in the 1.5.0 default run took 582.1 ms for Vosk and 410.2 ms for Piper. Synthesized audio was about 2.96 and 8.94 s. The earlier exploratory run had concurrent work, much slower timings, and one transient phoneme table warning. Its conditions and Piper settings differ from the supported run, so their timing ratio cannot be attributed to the version alone. A RAM snapshot returned 6.23 GB available out of 16.89 GB before the supported run. RAM availability varies with other laptop activity.

| Engine configuration | Idle working set final / max, MB | Idle CPU | Active working set sampled max / process peak, MB | Active CPU |
| --- | ---: | ---: | ---: | ---: |
| Piper 1.5.0 default with Vosk | 531.5 / 531.5 | 0.72% | 560.4 / 580.9 | 31.62% |
| Piper 1.4.1 exploratory with Vosk | 327.6 / 400.6 | 0.47% | 452.2 / 528.3 | 34.61% |
| Piper 1.5.0 with two threads, no CPU arena and spinning disabled, plus Vosk | 427.0 / 427.0 | 0.64% | 428.8 / 485.9 | 7.14% |

In the bounded run, Vosk and Piper load took 435.7 and 343.0 ms. Short first PCM was 127.8 ms on the first call and 370.0 / 567.3 / 567.3 ms at warm median/p95/max. Short full PCM was 219.1 ms first and 706.3 / 1214.2 / 1214.2 ms warm. Long first PCM was 578.6 ms first and 554.6 / 2022.2 / 2022.2 ms warm. Long full PCM was 2260.0 ms first and 1852.1 / 3350.3 / 3350.3 ms warm. The bounded run overlapped comparison work. Choose the bounded configuration as the resource candidate, with another clean timing pass before adding production scheduling. Its measured idle RSS, active RSS and idle CPU met the probe's component budgets.

## Owner trial

The owner spoke seven prompted inputs into the built-in mic. There were zero overflows and PCM peaks of 1,470–2,547. All four Vosk settings rejected the one unrelated phrase. Free decoding produced an exact name in 3/3 isolated samples and an exact continuous name and intact question in 3/3 complete captures, including the first word. It showed first name partials 1.36–1.60 s after the capture start in both positive groups. The first two continuous trials endpointed at the last 4.00 s block. The third required the final flush. Standalone endpoints appeared at 2.56–2.80 s from capture start. These times include the owner's reaction to the prompt and are relative to capture start. The constrained arithmetic grammar matched 3/3 continuous trials but had prior synthetic false wakes and was specific to one question. Both other grammars spotted the name 3/3 with the question, but recovered the full question in 0/3. Distance and room noise were not recorded. A second speaker and wider reliability trials remain for MVP acceptance.

The original blocking output submitted short and long PCM after 80.6 and 88.7 ms, respectively. PortAudio reported a 22.0 ms output latency estimate for both. The user heard both phrases with interruptions and heard the calibration wake clip normally. There were no printed underflow flags. The live log did not print the Piper version and cannot establish which pin was present during the trial. The duplex calibration gave one detectable marker, 194.9 ms render/capture frame offset at correlation 0.167 and zero stream disruptions. Confidence was low. The offset includes the duplex buffers and room path, and cannot be added to the separate blocking output timing. Speaker-only playback of the wake clip produced no final wake in 1/1 on each Vosk setting. This is a baseline without explicit echo control or a simultaneous speaker.

The playback retest prepares entire phrases, then sends them from a prefilled WASAPI callback. It reports ready-to-render time, first signal DAC estimate, PortAudio latency and any underflow/overflow. The acoustic test is a separate stream. Use `play --bounded-piper` to check these synthetic phrases without opening the microphone. The owner's retest confirmed both phrases sounded clear. Piper 1.5.0 reported CPU-only inference. It prepared short/long PCM at **241.3/659.1 ms**, and the estimated first nontrivial signal at the DAC was **785.7/1157.7 ms** (one run each, including synthesis and opening a new stream). PortAudio reported 22.0 ms for both streams, zero disruptions and complete delivery of both buffers. The owner confirmed audible quality for both. Denis is catalogued as a [male Russian voice](https://huggingface.co/4-alokk/piper-voices). These DAC times estimate software-to-render behavior. The owner did not time acoustic onset and the duplex offset is separate from this render path. Measure acoustic wake-to-reply on the integrated app.

## Alternative recognition engines

The Whisper test used the MIT-licensed [whisper.cpp v1.8.3 Windows CPU archive](https://github.com/ggml-org/whisper.cpp/releases/tag/v1.8.3) (3,968,674 bytes, SHA-256 `d824b1e37599f882b396e73f1ee0bfd5d0529f700314c48311dcbd00b803321d`) and [multilingual base Q5_1](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-base-q5_1.bin) (59,707,625 bytes, SHA-256 `422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898`). Run `fixtures --compare-whisper --case 0 --case 1 --case 4 --case 6 --case 17 --case 18 --case 20 --case 21 --case 22` after extracting the archive under `.jarvis-local/speech/whisper` with its original Release folder and placing the model under `.jarvis-local/speech`. The test fed WAV bytes through stdin in Russian mode, with four CPU threads and a fresh process per file. The Windows CLI routes its stdout-file option to the console. The working test captured synthetic text via a temporary output under the ignored cache and removed it immediately. An earlier stdout attempt yielded empty captures due to the CLI transport and was discarded. On 1.5.0-generated fixtures the verified run had **0/15** exact wake prefixes on positives and **0/12** on negatives. Cold wall time including launch, load and decode was median/p95/max 1841/2673/2738 ms, n=27. Reject this unprompted configuration as wake detector. The tool's experimental modes never send live audio to Whisper.

The second comparison used [Apache-2.0 Alpha Cephei Zipformer small Russian](https://huggingface.co/alphacep/vosk-model-small-streaming-ru) via `sherpa-onnx==1.12.27` and `sherpa-onnx-core==1.12.27` Windows wheels. To reproduce, install those optional pins and extract the [int8 release archive](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16.tar.bz2) into the speech cache, retaining the original directory name. The archive is 24,110,855 bytes, SHA-256 `6ba68a01ff3c5445aaf2d61e9b97b026f1149dcc9049d11af3f44f55176341d8`. Run `fixtures --compare-zipformer`. Two CPU threads with greedy decoding retained the arithmetic suffix in 6/6 trials with and without the comma but produced the exact wake prefix on only 1/15 positives and 0/54 negatives. Decode work took 79 / 399 / 552 ms median/p95/max over 69 fixtures. These included a period of concurrent comparison work. The model remains optional, outside the primary environment lock. No owner audio was sent to either alternative decoder.

## S1 exit

The verified local path is free Vosk small Russian through shared WASAPI capture plus Piper 1.5.0 Denis through prefilled WASAPI output. Use the bounded ONNX configuration as the initial candidate. This single owner trial qualifies a working path and does not establish wake reliability or M4. Keep the phrase buffer separate from the wake decision. In S3 use diverse synthetic voices and held-out negatives, repeat the recognition check at the planned distances and noise conditions, and qualify any dedicated Russian verifier before promoting a wake policy. In S4 keep bounded prefill and test cancellation before drain. Run AEC overlap and acoustic wake-to-reply timing on the integrated path.

## S3–S5 · Integrated local speech

Run on 2026-12-15 from the project root in PowerShell with `$env:PYTHONPATH = 'src'`. The local speech environment uses the existing S1 pins and cached artifacts. The replay and resource commands open no devices and block Python socket creation. The authorizations for the speaker demo and guided voice check were limited to this local test. No recorded audio or live transcript was written.

| Command or check | Observed result |
| --- | --- |
| `.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests` | 43 tests ran, 42 passed and the SciPy capture test skipped in the S0 environment. |
| `.\.venv-s1\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_voice*.py'` | All 16 passed, including 48-to-16 kHz input, sample-clock overflow recovery, exact in-frame suffix replay, configurable continuation onset, silence and pause handling, local exits and output cancellation. |
| `.\.venv-s1\Scripts\python.exe -u -X utf8 tools/voice_replay.py` | Vosk matched the exact complete turn in 0/3 isolated, 2/3 continuous arithmetic, 3/3 continuous sky, 1/3 arithmetic without a comma, and 1/3 wake-plus-exit trials. No wake in 54/54 negative replays. The command reports a failed exit on these positive misses. |
| `.\.venv-s1\Scripts\python.exe -u -X utf8 tools/playback_demo.py` | Shared WASAPI reported start, stop, start and drain. On the repeat, the owner heard truncation of the first phrase and clean completion of the second. The second drain submitted 149,351 frames at 48 kHz. Missing/disconnected output was simulated in the unit tests. |
| `.\.venv-s1\Scripts\python.exe -u -X utf8 tools/voice_check.py` | One guided owner trial each for isolated wake, continuous sky question, standalone “Пока” and standalone “Всё, спасибо”. All four matched. One wake and the corresponding continuation decision were emitted for each wake pattern. The local fake reply was synthesized after both successful wakes, then the mic closed. |
| `.\.venv-s1\Scripts\python.exe -u -X utf8 tools/voice_replay.py --resources` | 60.0 s synthetic idle, 417.9 MB peak sampled idle working set, 0.04% process CPU as a share of all logical CPUs. Six decode-and-synthesize cycles, 450.7 MB Windows process working-set peak. One process, warmed models, no physical devices. The preliminary run measured 416.6 MB idle, 0.05% idle CPU and 450.4 MB peak. |

Each replay case has three speed/noise conditions of the same Denis voice. The negatives are the S1 set. A five-alternative free-decoder diagnostic returned no exact name for any of the three isolated fixtures. Eight punctuation, capitalization or stress spellings of the standalone Denis stimulus at the default speed also yielded zero exact names. These are diagnostic variants of the same voice. The live trial proves the tested owner interaction; its size does not qualify cross-speaker wake recall, distance, background noise or echo immunity. The one-second acoustic greeting target remains unmeasured.

## S8 · Full-duplex and echo-control measurements

**Offline measurements · 2026-12-15.** No microphone or output device was opened. The test fixture is deterministic synthetic band-limited noise at 16 kHz with a synthetic room impulse response (bulk delay 180 ms plus four early reflections) and modest noise, injected at three gains. Each run feeds 20 ms frames through `EchoCanceller` and `BargeInDetector`.

| Condition | Ready time after reference start | Measured suppression | Speaker-only barge triggers |
| --- | ---: | ---: | ---: |
| Echo gain 0.35 | 0.74 s | 29.4 dB | 0 |
| Echo gain 1.0 | 0.74 s | 31.4 dB | 0 |
| Echo gain 2.0 | 0.74 s | 31.7 dB | 0 |

The human-overlap fixture mixed a different synthetic voice at levels 0.5/1.0/2.0 into the gain-1.0 echo; all three triggered with the first candidate frame at the human onset and retained the 250 ms pre-roll and 8 candidate frames. Piper-based offline probes showed the same 28–33 dB suppression range and blocked early echo-only frames. The filter deliberately needs about 0.5 s of echo-only samples plus a 150 ms holdout, so the first estimate completes near 0.7–0.9 s after playback starts.

Commands verified from the project root with `PYTHONPATH=src` and `PYTHONUTF8=1`:

| Command | Observed result |
| --- | --- |
| `.\.venv-s1\Scripts\python.exe -X utf8 -m unittest tests.test_s8` | 14 tests OK, exit 0. |
| `.\.venv-s1\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_[sv]*.py'` | 86 tests OK, exit 0. |
| `.\.venv-s2\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_s6*.py'` | 36 tests OK, exit 0. |

**Live measurements · 2026-12-15.** Built-in WASAPI input 14 (Intel Smart Sound microphone array, endpoint volume 77.7%, not muted) and output 13 (Realtek speakers, Windows endpoint scalar set to the stated levels through the Core Audio endpoint volume interface and restored afterward). Shared WASAPI at 48 kHz mono, quiet room, owner at the laptop, no headphones. `tools/duplex_check.py --live` used a 10.1 s synthetic phrase for echo-only runs and a 15.2 s phrase for overlap runs. The platform/room showed essentially no acoustic speaker echo at the microphone: raw microphone RMS was 1.8–4.1 counts during echo-only playback, the echo canceller validated no linear echo signature, and the bypass path was active from ~1.0 s. The synthetic filter path remains the tested echo-control path for systems with real echo.

| Live condition | Echo state | Raw mic RMS / max | Speaker-only triggers | Tail frames over VAD |
| --- | --- | --- | ---: | ---: |
| Realtek 30% | bypass at 1.02 s | 4.1 / 64.3 | 0 | 0 of 31 |
| Realtek 60% | bypass at 1.04 s | 1.8 / 35.0 | 0 | 0 of 31 |
| Realtek 100% | bypass at 1.03 s | 2.1 / 31.3 | 0 | 0 of 31 |

| Live overlap condition | Trigger | Onset to detection | Onset to playback stop | Voiced samples | Buffered frames |
| --- | ---: | ---: | ---: | ---: | ---: |
| Realtek 60% | 1 of 1 | 188.3 ms | 250.9 ms | 160 ms | 21 |
| Realtek 100% | 1 of 1 | 218.8 ms | 267.4 ms | 160 ms | 26 |

Onset is the first adaptive-threshold voiced residual frame after the owner began speaking; playback stop is the `PLAYBACK_STOP` event from the WASAPI player. The acoustic decay after the abort was not separately measured; the output device buffer is the remaining source of delay. The owner spoke the required interruption and confirmed that playback stopped. Earlier development runs missed overlap because the fixed 300 RMS threshold missed quiet speech and the filter blocked when no echo signature was present; after the bypass and adaptive-VAD fixes, both final overlap runs interrupted. The owner also heard a 1 kHz diagnostic tone and the synthetic phrases from the built-in speakers.

**Integrated M4 live session · 2026-12-15.** `jarvis.cli --voice --config config.deepseek.example.yaml --input-device 14 --output-device 13`, DeepSeek `deepseek-flash` with thinking disabled, session `5a40c11e90c24822b2e3291b3ae93285`. The isolated wake and greeting completed (three greeting phrases). The owner said «Расскажи длинную историю из пяти предложений»; Jarvis played two story phrases, then the owner interrupted during the following answer. `BARGE_IN` reported `onset_to_detect_ms=408.1`, `onset_to_stop_ms=408.2`, `heard_phrases=2`, `voiced_ms=160`, `buffered_frames=21`. The unplayed remainder began with «Первые три дня всё шло отлично…» and was not in the heard history. The new request was recognized as «мне нужно короче» and answered «Ладно, короче: утро, кроссовки, дождь, я передумал.». The follow-up «Что ты успел сказать до этого?» was misrecognized as «и тут успел сказать до этого»; the reply referred to the promised five-sentence story rather than quoting the heard phrases, so the live heard-context check was not clean. Exact heard-history retention is verified by offline integration tests. A later barge-in during a follow-up answer stopped playback with `heard_phrases=2` and then produced an empty utterance that reset the session; the owner described the abrupt stop. Whether that trigger was owner speech (for example an exit phrase) or non-speech noise was not determined; it remains an open low-level issue. A final retry produced 0/5 wake detections with the owner's voice, consistent with the open S3 wake-recall issue. Owner confirmation: interruption worked and the built-in speakers were audible. DeepSeek usage recorded for the two S8 live sessions was 1,409 tokens (925 input, 484 output), estimated at $0.00042915 at the off-peak Flash rates used in prior records; interrupted requests without a usage event may add a small unrecorded amount. All recorded Jarvis live usage through S8 is 2,648 tokens (2,041 input, 607 output), estimated at $0.00067035.

## S9 · Profiling, protocol and tuning measurements

**Run conditions · 2026-12-15.** Offline measurements used the installed `.venv-s1` environment (CPython 3.13.3, Vosk small Russian model, Piper 1.5.0 Denis medium, CPU) with `PYTHONPATH=src`, `PYTHONUTF8=1`. `tools/latency_bench.py` opens no microphone, speaker, network connection or cloud provider. It replays deterministic Piper-synthesized fixtures through the real Vosk wake/question path, the real Piper synthesis path and a simulated in-memory player. `LATENCY` fields are monotonic stage deltas in milliseconds; `device_ms` is a simulated device buffer delay in offline runs. The live sample used the built-in Intel Smart Sound microphone array (WASAPI input 14) and Realtek speakers (WASAPI output 13).

**Instrumentation.** `TurnTiming` records the end of the name, wake confirmation, endpoint decision, request start, first text delta, first complete phrase, first ready PCM, playback submission, first WASAPI callback, estimated audible start and drain. `PLAYBACK_START` now also reports `submit_monotonic`, `callback_monotonic`, `setup_ms` and `device_ms`; the `LATENCY` event separates scheduler/stream setup from device delay and never contains dialogue text. A turn that fails or is interrupted still emits its partial summary with `interrupted` or `error` metadata. The new `tests/test_s9.py` has 10 instrumentation tests.

**Warmed idle and process-tree memory.** `resources --idle-seconds 60 --active-seconds 10` loaded and warmed both models, then ran the real `run_voice` idle loop on paced silent frames (single process tree). CPU is process-tree CPU divided by elapsed time and 16 logical CPUs; RSS is the sum of working sets in the tree. Idle RAM and CPU targets in the MVP are ≤500 MB and ≤3%; both are met in this synthetic idle run. Shared pages caveat applies.

| Phase | Seconds | CPU % of 16 logical CPUs | Process-tree RSS final / sampled max | Process peak |
| --- | ---: | ---: | ---: | ---: |
| Warmed idle | 60.3 | 0.19% | 421.1 / 421.2 MB | 452.1 MB |
| Active synthetic decode + synthesis loop | 10.9 | 6.79% | — / 427.1 MB | 456.9 MB |

Cold model loading measured **885–1030 ms for Vosk** and **548–936 ms for Piper** across the runs. The first turn after loading was close to the warm pipeline: first `request_to_audible_ms` 405.5 ms versus warm median 416.6 ms (4 warm trials); first `name_end_to_audible_ms` 2979.3 ms versus warm median 2850.6 ms. Model loading itself is the visible cold cost; loaded-model warmth does not remove the Vosk wake or WASAPI setup delay.

**Offline pipeline stages.** `latency --pattern continuous --repeats 5` used the synthetic «Джарвис, почему небо голубое?» fixture, fake text provider with immediate deltas, and simulated playback with 2 ms setup and 30 ms device delay. Rows are warm trials (n=5) in ms; the low p95 for small samples is nearest-rank. Isolated synthetic wake produced no complete turn (0/20 in the recall protocol), so no offline isolated-greeting latency is claimed; the live sample below covers that path.

| Stage | median | p95 | max |
| --- | ---: | ---: | ---: |
| `name_end_to_wake_ms` (audio name end to Vosk confirmation) | 1551.1 | 1562.6 | 1562.6 |
| `endpoint_decision_ms` (frame audio end to endpoint decision) | 151.3 | 218.2 | 218.2 |
| `wake_to_endpoint_ms` (continuation/question capture to endpoint) | 914.1 | 976.8 | 976.8 |
| `endpoint_to_request_ms` | 5.7 | 8.5 | 8.5 |
| `request_to_first_delta_ms` (fake provider) | 0.0 | 0.0 | 0.0 |
| `first_delta_to_first_phrase_ms` | 0.1 | 0.1 | 0.1 |
| `first_phrase_to_first_pcm_ms` (Piper) | 369.1 | 443.4 | 443.4 |
| `first_phrase_to_audible_ms` (includes simulated setup/device) | 409.3 | 483.0 | 483.0 |
| `first_pcm_to_submit_ms` (event-loop/lock scheduling) | 0.0 | 0.0 | 0.0 |
| `submit_to_callback_ms` (stream open/start to first callback) | 10.8 | 17.9 | 17.9 |
| `callback_to_audible_ms` / `device_latency_ms` (simulated) | 30.0 | 30.0 | 30.0 |
| `first_pcm_to_audible_ms` | 40.8 | 47.9 | 47.9 |
| `request_to_audible_ms` | 409.4 | 483.1 | 483.1 |
| `name_end_to_audible_ms` | 2875.4 | 3019.8 | 3019.8 |
| `first_audible_to_first_drain_ms` | 3982.8 | 4029.7 | 4029.7 |
| `name_end_to_drain_ms` | 6875.8 | 6958.3 | 6958.3 |

**Offline MVP protocol repetitions.** `protocol --protocol-part recall --trials 5` used five deterministic Piper speed variants per condition and 250 RMS synthetic white noise for moderate conditions; "far" attenuated the synthetic voice by 0.35 (about −9 dB) without room reverb, so it is a level proxy rather than a two-metre acoustic measurement. There were no wrong greetings and no clipped questions; every miss was a complete no-wake/no-turn miss. Sample size is 40 trials total.

| Pattern / condition | Matched | Missed | Clipped | Wrong | Wake events |
| --- | ---: | ---: | ---: | ---: | ---: |
| isolated / quiet desk | 0/5 | 5 | 0 | 0 | 0 |
| isolated / moderate desk | 0/5 | 5 | 0 | 0 | 0 |
| isolated / quiet far proxy | 0/5 | 5 | 0 | 0 | 0 |
| isolated / moderate far proxy | 0/5 | 5 | 0 | 0 | 0 |
| continuous / quiet desk | 4/5 | 1 | 0 | 0 | 4 |
| continuous / moderate desk | 2/5 | 3 | 0 | 0 | 2 |
| continuous / quiet far proxy | 4/5 | 1 | 0 | 0 | 4 |
| continuous / moderate far proxy | 0/5 | 5 | 0 | 0 | 0 |

`protocol --protocol-part false --false-seconds 600` streamed **600.6 s** of unrelated synthetic negatives in 187 segments with four rotating quiet/moderate/far variants: **0 false wakes and 0 false turns**. `protocol --protocol-part interrupt` ran five synthetic echo + human-overlap trials: **5/5 triggered**, detection 160 ms each, onset error 0 or −10 ms, 160 voiced ms and 21 buffered frames; synthetic echo suppression was 21.6–30.5 dB. These are synthetic detector fixtures, not a denial of the S8 live findings or a replacement for live moderate-noise trials.

**One-factor comparisons.**

| Factor | Variants | Result |
| --- | --- | --- |
| Continuation gap | 250 / 350 / 500 ms | All matched the continuous question; 250 ms clipped a question after a synthetic 300 ms pause while 350 and 500 ms preserved it. Keep 350 ms. |
| Input block size | 20 / 40 / 80 ms | Continuous quiet/modest matches 6/10, 7/10, 6/10; median `confirm_delay_ms` 1530, 1530, 1500 ms. No clear gain; 40/80 ms would also require capture-path changes. Keep 20 ms. |
| Phrase boundary | 320 / 120 / 60 chars | First phrase median 646 / 556 / 292 ms; `request_to_audible_ms` 1426 / 1260 / 703 ms (3 repetitions each, 30 ms simulated device delay, word-streamed long answer). Shorter phrases expose earlier cues but risk choppy prosody; not adopted without live listening/owner judgment. |
| Warm models | cold load + first turn vs warm | Cold Vosk load ~0.9–1.0 s and Piper ~0.7–0.9 s; first `request_to_audible_ms` 405.5 ms vs warm median 416.6 ms. Keep models loaded and warmed; do not add a cache or provider switch. |

**Live true-latency sample · 2026-12-15.** After the D45 warning and explicit owner yes, `tools/latency_live.py --live --config config.deepseek.example.yaml --input-device 14 --output-device 13` opened the built-in Intel mic array and Realtek speakers. The first 15 s attempt ended with `no_wake_in_window` and made **no API call**. The owner approved a repeat with a 25 s listen window; the owner said «Джарвис» once. One live DeepSeek request followed and the greeting's playback drained three phrases.

| Live stage | Result |
| --- | ---: |
| `name_end_to_wake_ms` | 923.0 |
| `endpoint_decision_ms` | 563.8 |
| `wake_to_endpoint_ms` | 0.8 |
| `endpoint_to_request_ms` | 0.6 |
| `request_to_first_delta_ms` | 905.3 |
| `first_delta_to_first_phrase_ms` | 41.5 |
| `first_phrase_to_first_pcm_ms` | 163.6 |
| `first_phrase_to_audible_ms` | 689.9 |
| `first_pcm_to_submit_ms` | 0.0 |
| `submit_to_callback_ms` | 526.3 |
| `callback_to_audible_ms` / `device_latency_ms` | 0.0 |
| `first_pcm_to_audible_ms` | 526.3 |
| `request_to_audible_ms` | 1636.7 |
| `name_end_to_audible_ms` | **2561.1** |
| `wake_to_audible_ms` | 1638.1 |
| `first_audible_to_first_drain_ms` | 964.8 |
| `name_end_to_drain_ms` | 6846.0 |

The one-second wake-to-audible target is **not met**: the live name-end-to-audible estimate was 2.56 s, with the main costs being Vosk partial confirmation (0.92 s after name end), DeepSeek first delta (0.91 s), and stream open/start to first callback (0.53 s); Piper first PCM was 0.16 s. PortAudio reported a zero output delay in this run, so the live value is a software/DAC-estimate latency rather than an acoustic stopwatch measurement; acoustic onset and moderate-noise/distances live checks remain open. The live sample used one greeting request and did not repeat the live context test; context remains covered by the S7 live evidence and offline tests to avoid extra cloud calls. The greeting was generated and kept even though slow (no canned fallback, no provider switch).

DeepSeek usage for the live S9 sample: 85 prompt + 11 completion = 96 tokens, cache hit 0, estimated **$0.00001935** at the off-peak Flash rates used in prior records. All recorded Jarvis live usage through S9: **2,744 tokens** (2,126 input, 618 output), estimated **$0.00068970**. The platform billing page is authoritative; interrupted requests without a usage event can add a small unrecorded amount.

Verified offline commands on 2026-12-15 from the project root with `PYTHONPATH=src` and `PYTHONUTF8=1`:

| Command | Observed result |
| --- | --- |
| `.\.venv-s1\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_[sv]*.py'` | 96 tests OK, exit 0. |
| `.\.venv-s1\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_s6*.py'` | 36 tests OK, exit 0. |
| `.\.venv-s1\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_voice*.py'` | 16 tests OK, exit 0. |
| `.\.venv-s1\Scripts\python.exe -X utf8 -m unittest tests.test_s9` | 10 tests OK, exit 0. |
| `compileall` on `src`, `tools`, `tests` | succeeded. |

Open misses/limitations: S3 wake recall (isolated synthetic 0/20, continuous synthetic 10/20, live first attempt no wake; second attempt woke), no live acoustic stopwatch, PortAudio's zero device delay, moderate background noise/distance/two-speaker reliability and the S8 follow-up/EMPTY_UTTERANCE limitations remain open. No secrets, raw audio or transcripts were saved for S9.

## S10.3 · Wake recall, latency and barge-in

**Run conditions · 2026-12-15–16.** Offline measurements use the pinned `.venv-s1` environment, the Vosk small Russian model, Piper 1.5.0 Denis medium and synthetic fixtures; no network, microphone or speaker is opened. Live measurements used the built-in Intel Smart Sound microphone and built-in Realtek speakers. WASAPI indices changed during the work (built-in mic/output were seen as 14/13 and 9/8 as WH-CH520 Bluetooth endpoints appeared); the tools now resolve devices by name or prefer non-headphone built-in endpoints. Reports live only under ignored `.jarvis-local/tmp/` and contain sanitized flags/timings, no audio or transcript.

### Wake recall

D78 added n-best wake alternatives, 500 ms wake finalization and a lazy 1.1 s prefix decoder. The live owner trials used `tools/wake_trial.py` after the D45 warning and explicit consent. The synthetic replay uses `tools/voice_replay.py`; the protocol uses `tools/latency_bench.py`.

| Condition | Isolated | Continuous | Negatives |
| --- | ---: | ---: | ---: |
| Owner live, first run | 3/3 | 2/3 | 4/4 |
| Owner live, adaptive VAD run | — | 3/5 | 4/4 |
| Owner live, after prefix verifier | — | **5/5** | 4/4 (separate earlier run) |
| Synthetic `voice_replay` | **0/3** | 2/3 arithmetic, 3/3 sky, 1/3 no comma, 2/3 wake+exit | 54/54 |
| Synthetic protocol (5 trials per condition) | **0/20** | **13/20** | 600.6 s / 187 segments, **0 false wakes, 0 false turns** |

All reported live wake-trial entries had `input_gaps=0`. The first continuous trial run before the prefix verifier was 2/3; with the adaptive VAD but before the prefix verifier it was 3/5. The prefix verifier recovered the owner's continuous misses; synthetic isolated Piper Denis remains a Vosk acoustic-model limitation and is still 0/3.

### Latency

Offline S9 baseline and S10.3 after D78, using the same simulated player/fake provider (`latency --pattern continuous --repeats 5`):

| Stage | S9 median | S10.3 median |
| --- | ---: | ---: |
| `name_end_to_wake_ms` | 1551.1 | **935.0** |
| `endpoint_decision_ms` | 151.3 | 47.2 |
| `wake_to_endpoint_ms` | 914.1 | 1448.9 |
| `request_to_audible_ms` | 409.4 | 288.8 |
| `name_end_to_audible_ms` | 2875.4 | **2648.3** |

Live M1 (`tools/latency_live.py --live --config config.deepseek.example.yaml`, built-in devices, one isolated «Джарвис», one generated DeepSeek greeting): S9 baseline **2561.1 ms** name-end-to-audible; S10.3 after **1974.8 ms** software estimate, owner stopwatch **about 3 s**. S10.3 values: `name_end_to_wake_ms=440.0`, `request_to_first_delta_ms=1175.7`, `request_to_audible_ms=1533.6`, `submit_to_callback_ms=200.2`. The one-second target remains missed; the owner accepts 2–3 s during the MVP. That sample recorded 94 tokens (85 input, 9 output), estimated $0.00001815.

D80 later added output prewarm during the provider wait. In live S10.3 sessions after that change, `PLAYBACK_PREWARM` measured 194–541 ms and the remaining `submit_to_callback_ms` was 1.6–13.5 ms. The 1974.8 ms DeepSeek sample did not show a prewarm event and still had 200.2 ms setup, so it does not include this later benefit.

### Barge-in diagnosis and 240 ms onset

The M2 live session cut off a generated answer with `BARGE_IN` about 0.7 s after playback start, `voiced_ms=160`, `heard_phrases=0`, then `EMPTY_UTTERANCE`; the owner was silent. A local fake-provider session reproduced it with `echo_state=bypass`, `mic_rms=116.2`, VAD threshold 70.0, `echo_ratio=None`, and 160 ms above threshold. D82 raised the default onset to 240 ms and added sanitized echo diagnostics to `BARGE_IN`.

| Check | Result |
| --- | --- |
| Offline interruption protocol | **5/5 triggered** at 240 ms, onset error 0 or −10 ms, 25 buffered frames, synthetic suppression 21.6–30.5 dB |
| Live controlled overlap (`duplex_check.py --live --mode overlap`) | **1/1 interrupted**, detection 204.8 ms, onset-to-stop 253.1 ms, `voiced_ms=240`, `echo_state=bypass` |
| Live clean fake-provider answers after the change | 2 answers drained with **no false barge-in**; owner attempted to interrupt the short ~3 s fake answer and did not beat it |
| Offline tests | 106 active tests OK, including a 160 ms transient that does not trigger and a 240 ms human signal that does |

The 240 ms onset costs about 80 ms versus the S8 160 ms threshold. Longer non-speech transients can still trigger; moderate-noise/two-metre M4 and live heard-context quoting remain open. M4's S8 live timings at 160 ms are historical.

### Clean S1 environment

A clean `.jarvis-local/tmp/venv-s1-clean` was attempted: `python -m venv` failed in `ensurepip` under the DSH sandbox; `--without-pip` plus `.venv-s1` `pip --python` installed nothing and spun a process until killed. The incomplete environment and temporary model copies were removed. The existing pinned `.venv-s1` and the fresh `.venv-s2` were verified. Clean S1 installation remains unverified.

Verified final commands on 2026-12-16 from the project root with `PYTHONPATH=src` and `PYTHONUTF8=1`:

| Command | Observed result |
| --- | --- |
| `.\.venv-s1\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_[sv]*.py'` | **106 tests OK, exit 0**. |
| `.\.venv-s2\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_s2.py'` | **6 tests OK**. |
| `.\.venv-s2\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_s6*.py'` | **36 tests OK**. |
| `.\.venv-s1\Scripts\python.exe -X utf8 -m unittest tests.test_s9` | **10 tests OK**. |
| `.\.venv-s1\Scripts\python.exe -X utf8 -m compileall -q src tests tools` | exit 0. |
| `.\.venv-s1\Scripts\python.exe -m pip check` | No broken requirements found. |

## GigaAM-v4 offline comparison

**2026-12-16 · D88.** The pinned [GigaAM-v4 INT8 CTC export](https://github.com/k2-fsa/sherpa/blob/master/docs/source/onnx/pretrained_models/offline-ctc/nemo/gigaam-v4.rst) passed both artifact checksums. Windows Python 3.13 used sherpa-onnx 1.12.27 on CPU with 64 mel bins at 16 kHz and three threads. `tools/compare_gigaam.py` passes identical Piper Denis PCM with three speed/noise settings to the Vosk product path and the GigaAM full-utterance recognizer. It blocks sockets and opens no audio device.

| Scenario | Vosk integrated replay | GigaAM exact wake and turn |
| --- | --- | --- |
| Isolated wake | 0/3 | 0/3 |
| Continuous arithmetic | 2/3 | 0/3 |
| Continuous sky question | 3/3 | 0/3 |
| Continuous without comma | 1/3 | 0/3 |
| Wake and exit | 2/3 | 0/3 |
| Negatives without wakes/turns | 54/54 | 54/54 |

The normal-speed quiet probes returned «Диавис» for the standalone wake, «Жавис, почему небо голубое?» for the sky question, and «ДJарвис отбой.» for wake plus exit. The ordinary «Сегодня тихий вечер» control was recognized. These are synthetic fixture transcripts.

GigaAM decode time across 69 full clips was 62.4 ms median, 76.1 ms p95 and 80.3 ms max. Model load was 1269.8 ms. Loading GigaAM after Vosk and Piper raised RSS by 290.7 MB, with 777.4 MB max sampled combined RSS during replay. Vosk integrated replay wall time was 873.7 ms median and includes per-frame wake and question behavior. Neither timing measures live end-to-end latency, and the two stages do different work. The export is an offline decoder, so the result does not qualify an always-on GigaAM streaming wake path.

### Ready-question speed and accuracy

Run `tools/compare_gigaam.py --questions-only`. Six Russian questions without a wake word were synthesized at three speed/noise settings, for 18 matched PCM inputs. Both models were warm and received each complete clip from RAM. Timing includes creation of the per-clip recognizer and transcription. The nearest-rank p95 equals the maximum for 18 samples.

| Metric | Vosk | GigaAM-v4 INT8 CTC |
| --- | ---: | ---: |
| Median ready-clip decode | 540.7 ms | 73.5 ms |
| p95 ready-clip decode | 646.7 ms | 98.4 ms |
| Exact words after case and punctuation normalization | 18/18 | 15/18 |
| Accuracy treating `2` and `два` as equivalent | 18/18 | 18/18 |

GigaAM's median ready-clip decode took 7.4 times less elapsed time, a 467.2 ms reduction. Its three literal mismatches were the arithmetic fixture transcribed with digits (`2 плюс 2`). In continuous-wake fixtures, the words after the first token matched 3/3 for the sky question. The six arithmetic variants also use the literal word criterion in the wake comparison. These samples are from one synthetic voice. The measured speedup excludes audio capture, endpointing, network and playback. Vosk in Jarvis decodes during capture, so this difference cannot be read as live response latency.

## S10.3 · Live post-wake A/B

**2026-12-16 · D90.** After explicit consent, `tools/post_wake_live.py --live --confirm-plan-only --trial N` used the built-in Intel Smart Sound microphone (WASAPI 9) and Realtek output (8). Run from the project root with `$env:PYTHONPATH = 'src;.'` and `.\.venv-s1\Scripts\python.exe -u -X utf8`. Each trial allows 30 seconds to finish one prompted question and 12 seconds for one answer. The captured PCM stayed in RAM. The tool printed timing, exact-match flags and token counts; it sent only a recognized prompt that matched the expected phrase. The mic closed before playback to isolate onset measurements from echo and barge-in. This harness uses the production Vosk wake, continuation, endpoint, ChatGPT streaming and Piper/WASAPI components.

Vosk transcribed continuously. GigaAM decoded exactly the same post-wake PCM at the shared endpoint. The GigaAM-ready estimate replaces Vosk's finalization with measured GigaAM decode on that turn. Actual GigaAM playback in the harness includes the paired Vosk pass as well. The first answer estimates use the last above-threshold capture block and the WASAPI DAC timestamp, with owner confirmation that both replies were heard.

| Successful speech capture | VAD end to audio endpoint | VAD end to Vosk ready | GigaAM decode | Estimated VAD end to GigaAM ready | Request to first delta | Request to audible | VAD end to audible |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Sky, initial OAuth path diagnosis | 960.0 ms | 975.0 ms | 68.7 ms | 1016.8 ms | — | — | — |
| Sky, Vosk answer | 960.0 ms | 986.1 ms | 68.6 ms | 1010.7 ms | 2541.5 ms | 4001.9 ms | 5052.9 ms |
| Sky, GigaAM answer | 960.0 ms | 998.6 ms | 76.0 ms | 1027.3 ms | 1864.0 ms | 3541.2 ms | 4672.3 ms |

Both transcribers matched the three successfully captured sky questions. The estimated candidate penalty at the shared endpoint was 24.6–41.8 ms. The two actual calls used 71 and 76 tokens (147 total). The first batch had four empty wake windows, including one where the owner did not speak. The first captured sky question stopped at local OAuth module loading before inference. Including the project root on `PYTHONPATH` corrected that. The arithmetic GigaAM window had no above-threshold frames (peak 0.7 RMS). The arithmetic Vosk window had 61 above-threshold frames and peak 403.4 RMS with no wake and no input gaps. Neither arithmetic window reached question capture or inference.

The GigaAM playback was about 381 ms earlier in the two-sample end-to-end comparison. Its request-to-audible segment was 461 ms shorter, while its request started 80 ms later after the measured speech end. The post-wake replacement showed no latency gain at the current endpoint. The 1 s target in the MVP applies to a generated greeting after an isolated name. This experiment measures question-to-answer time.

Before the owner ruled out both alternative names, a brief in-memory Piper screen tested «Ладога» and «Маяк» with three speed/noise conditions. Neither recognizer passed any isolated trial for either candidate. Continuous scores were 3/3 Vosk and 2/3 GigaAM for «Ладога», and 2/3 Vosk and 3/3 GigaAM for «Маяк». Each candidate had 9/9 clean negatives for each recognizer. Both names are rejected by the owner (D91).

### Gated A/B repeat protocol

The D93 repeat uses `tools/post_wake_live.py --live --confirm-plan-only --wait-for-start --winter-question` from the same PowerShell environment. Intel Smart Sound records each attempt for at most 30 seconds. Realtek plays at most one short ChatGPT response within a 12-second response window. The two fixed questions are «Джарвис, почему небо голубое?» and «Джарвис, почему зимой темнеет раньше?». Each question is tried once per active decoder. The tool waits for the operator before opening the mic for each turn. Report from the last VAD-voiced capture block to endpoint, request, first delta, first speakable phrase, first ready PCM and estimated DAC onset. The network response uses only the text from the selected decoder after it matches the expected question. Live repeat requires explicit owner consent.

**Repeat results · D94.** The owner consented to the four gated attempts and one additional GigaAM attempt on the same devices. The initial sky Vosk attempt had one wake and no complete turn (0 input gaps). The sky GigaAM attempt had audible input activity and no wake (0 gaps). The initial winter GigaAM attempt and its retry each had one wake, two input gaps and no complete turn, so neither reached question decoding or provider inference. The winter Vosk attempt had one wake, no input gaps and an exact question from both decoders on the same post-wake PCM. Vosk finalization took 12.4 ms, versus 72.0 ms for GigaAM's whole-clip decode. The estimate for replacing Vosk finalization on this capture adds 59.6 ms.

| Winter Vosk stage | Time |
| --- | ---: |
| Last VAD-active frame to audio endpoint | 960.0 ms |
| Last VAD-active frame to request | 1021.3 ms |
| Request to first text delta | 2558.5 ms |
| First delta to first speakable phrase | 841.0 ms |
| First phrase to first PCM | 774.9 ms |
| First PCM to estimated DAC onset | 17.9 ms |
| Last VAD-active frame to estimated DAC onset | 5213.6 ms |

One request recorded 78 plan tokens. The harness logged `reply_timeout` after playback onset. The owner also reported that playback appeared to stop when they pressed a key during the fourth trial. The harness had already closed the input stream before playback, and this session has no evidence that microphone barge-in caused the stop. D95 tracks reproducing the owner's observation and checking keyboard handling, reply timeout and the acoustic barge-in threshold separately in the appropriate modes. No new end-to-end GigaAM time was measured in the repeat. The earlier live sky pair remains the prior end-to-end comparison.

### Input queue diagnosis and corrected A/B

**D96–D97 · 2026-12-16.** The owner consented to one mic-only diagnostic and up to two live replies using Intel Smart Sound and Realtek. The diagnostic used `--diagnose-input --wait-for-start --winter-question --trial 3`. The corrections kept 20 ms capture blocks and expanded the bounded queue from 50 to 100 blocks. The two post-fix A/B attempts used `--live --confirm-plan-only --wait-for-start --winter-question` with `--trial 4` for Vosk and `--trial 3` for GigaAM. They used the same winter question and capture settings.

| Capture | Max capture queue | Queue drops | Host overflow / unexpected block size | Longest Vosk processing step | Gaps after wake |
| --- | ---: | ---: | ---: | ---: | ---: |
| Diagnostic on 50-frame queue | 50 | 4 | 0 / 0 | 1050.0 ms | 2 |
| Vosk arm on 100-frame queue | 55 | 0 | 0 / 0 | 1042.6 ms | 0 |
| GigaAM arm on 100-frame queue | 49 | 0 | 0 / 0 | 934.8 ms | 0 |

The diagnostic produced no turn. A fake-driver regression accumulated 54 callbacks with no consumer and verified a contiguous read after processing resumed. Both live arms decoded the exact post-wake question with both recognizers (2/2 each), and both streamed replies reached playback. The following values use VAD capture timestamps and the WASAPI DAC estimate.

| Stage | Selected Vosk (ms) | Selected GigaAM (ms) |
| --- | ---: | ---: |
| Last VAD-active audio to shared endpoint audio | 960.0 | 960.0 |
| Last VAD-active audio to request | 1034.2 | 1082.9 |
| Request to first text delta | 2315.9 | 4234.9 |
| First delta to first speakable phrase | 589.9 | 572.8 |
| First phrase to first PCM | 458.2 | 679.8 |
| First PCM to estimated DAC onset | 13.0 | 13.5 |
| Last VAD-active audio to estimated DAC onset | 4411.3 | 6583.9 |

On the matched captures the Vosk finalization timings were 20.6 and 22.1 ms. GigaAM decode took 74.4 and 61.5 ms on those same inputs. Replacing the Vosk finalization with GigaAM at the current endpoint would add 53.8 and 39.4 ms respectively. The harness runs both decoders and the actual requests are separate. The sample shows no post-wake speed gain from the offline GigaAM candidate and does not establish a provider latency distribution. Each request recorded 67 plan tokens, for 134 total. The mic-only diagnostic sent nothing.

## S10.3 · Owner acceptance, 2026-12-16–17

Use the instrumented standard voice loop from `tools/latency_live.py` with `PYTHONPATH=src;.`, `--live --wait-for-start --input-name Intel --output-name Realtek`. Use `--config config.chatgpt.example.yaml --confirm-plan-only --acceptance m1` for the greeting and add `--acceptance m2-exit` in a separate invocation for the continuous question and standalone exit. Local rehearsals use `config.example.yaml` and one of `--acceptance m4`, `m5-playback`, or `m5-escape`. The tool serializes only timing and fixed flags, and its real-provider arm forwards at most one exact expected prompt per session. Live use requires the device, phrase and duration warning and explicit owner consent.

| Scenario | Observed result |
| --- | --- |
| M1, 2026-12-16 | 60 s warmed idle, 49 above-threshold frames during the unrelated-prompt window, zero prior wakes, one isolated wake, one generated greeting and two playback drains. Zero input gaps or capture drops. WASAPI name-end to estimated audio 3741.8 ms, including 930.5 ms to wake and 2558.8 ms request to first delta. Usage 93 plan tokens. |
| M2, 2026-12-17 | Exact forwarded question, continuation true, question endpoint and one real response, zero separate greetings and zero input gaps. Estimated name-end to audio 6714.4 ms. The 35 s window ended after three drained phrases and stopped the fourth. No independent voice-exit result. Usage 189 plan tokens. An earlier attempt during the previous series had no wake; the log of a later attempt before the session restart was unavailable. |
| M4, 2026-12-17 | Condition requested: around two metres with moderate owner-played music. The offline story began, two phrases drained and the following barge event prevented the third phrase from playing. Detection/stop estimates 327.2/327.3 ms. The follow-up command did not exactly match the expected fixture, and heard-context verification did not complete. The music source and level were not independently measured. |
| M5, 2026-12-17 | Intended voice exit stopped the current playback in 279.2 ms, but the captured utterance was classified as a question and did not reset the session locally. The separate Escape rehearsal ended with no wake and no playback; a silent probe verified Escape delivery to the Windows terminal key detector. |
| Resources | Real input, 60 s post-warmup: idle CPU 0.314% normalized across logical CPUs, maximum sampled RSS 402.7 MB. Sampled active RSS: 428.1 MB in M1, 547.7 MB for the M2 reply. These are process working-set samples at 0.5 s cadence; this tool runs a single process. |

**Offline follow-up.** The active post-wake Vosk path was exercised with identical 20 ms input blocks from synthesized Piper phrases at three speeds/noise conditions. Standalone «Джарвис, отбой» classified as exit 1/3, while «Стоп, давай короче» was exact 2/3 and retained «давай короче» in the third. All 3/3 quoted-exit negatives remained questions. The release command still requires an exact whole utterance; the rehearsal can now log heard-prefix retention independently of stop wording (D100–D101).

### Final checkpoint · 2026-12-17

The desk M4 rehearsal, with moderate music requested, produced `BARGE_IN` with 429.5 ms detection and 438.9 ms stop, no input gaps or drops, and `HEARD_CONTEXT match=1 retained_phrases=2 story_phrases=3 prompt_match=1 prompt_exact=0`. It replayed only the first two fully drained phrases. The recorded continuous M2 retry had no wake and made no provider request. In the standalone exit window, the fixture timed out during the third story phrase. In the subsequent voice-exit and Escape windows there was no wake. The requested playback-only Escape follow-up was not started (D103).

### Targeted offline diagnosis

- M2: the shipped Vosk wake and continuation path returned the exact sky question at five Piper length scales from 0.75 through 1.25, including scale 1.15 with seeded Gaussian noise at 250 PCM counts. It also returned the exact question in 12/12 trials with 150 or 300 PCM counts of seeded white noise preceding the speech. The noise lasted 0.25, 0.65 or 1.25 s and was followed by 0.10 or 0.45 s of quiet. A past live miss remains unexplained. The new M2 capture summary reports a peak and a count above the 70-count activity floor before wake, alongside existing capture-gap counters.
- M5: the same five rate/noise conditions yielded 3/5 exact voice exits from idle and 1/5 from an active session. Active Vosk confused the wake word and sometimes the command. Five quoted-command and five extended-command active controls remained questions. The fixture results do not qualify the owner’s playback or standalone voice exit.
- M5 synthetic interruption capture: the current 240 ms barge detector fired in 4/4 rescaled Piper trials using the exact buffered-frame handoff. With 20 ms peak RMS 350/900 PCM counts, length scale 0.85 yielded exit in both trials and length scale 1.0 yielded question at 350 and exit at 900. There was no speaker reference. This reproduces a question after a valid barge at one signal level and leaves the cause of the live recognition miss open.

### Targeted live attempts

- M2: the Intel capture produced an exact alternative wake, a positive continuation and an exact expected question. ChatGPT authentication stopped at `plan_setup` because the clean S1 environment holds speech dependencies only. No inference was transmitted. The local error message drained. The final counters showed 328 application queue drops over the whole window, which includes the period when the error message was playing. The request guard matched before that message. The harness now checks the S0 imports before opening a device. The existing `.venv-s1` has both dependency sets.
- M4: the two-metre trial reached exact wake with continuous-voice detection disabled for the isolated name as expected. The 33 s limit ended the turn before any story audio started. Capture had zero drops, host overflows and unexpected blocks. A ready-gated retry was approved.
- M5 standalone: the short greeting played and drained in 2.318 s, then the first post-drain endpoint was `exit`. The voice loop returned to idle with zero drops or input gaps.
- M5 playback: the first utterance that interrupted the story registered as a question. Stop took 379.3 ms and history included the one fully played phrase. A later utterance independently registered as an exit. The original run-wide harness marker reported pass for those two distinct events. The harness now grades the first endpoint after the barge or drain.
- M5 Escape: a real console Escape interrupted the remaining story between phrases and reset to idle with the microphone closed. The first phrase had drained, so there was no active output buffer to stop. The next fixture starts with the longer story phrase to allow a mid-buffer press.
- M4 ready-gated retry: the story stopped in 452.3 ms with no drops. Exact provider history held the one fully played phrase. The control prompt did not match the abbreviated request and no continuation audio played. The harness now requires a drained follow-up reply in its pass result.
- M2 ready-gated retry: running the script needed `PYTHONPATH=src;.` to expose the repo-root OAuth package. An initial invocation failed before device use. With the corrected path and both dependency sets, `--wait-for-start` reached `WAIT` and the silent `stop` preflight exited 0. The consented live retry then ended after 25 s without wake or plan traffic. It measured 119 pre-wake frames above the 70-count floor, peak RMS 906.6, queue peak 86 frames and zero queue drops, host overflows or unexpected blocks. These counters show microphone signal and intact callback delivery. The rejected speech and its Vosk hypothesis are unavailable.
- Final local checks in the approved 33 s windows: the longer Escape phrase drained in 4.812 s without a keyboard event, voice playback drained the full story without `BARGE_IN`, and the two-metre M4 window ended without wake. M4 capture had zero queue drops and host overflows. All three stricter result markers were 0. No inference requests were transmitted during the checkpoint.

The fresh CPython 3.13 environment `.jarvis-local/s10-s1-clean` successfully installed all 22 pinned packages from PyPI after bootstrapping `setuptools==80.9.0` and `wheel==0.45.1` and using `--no-build-isolation --only-binary=:all: --no-binary=srt -r requirements-s1.txt`. Pip check, 112 active tests and compileall passed. The preceding interrupted isolated build left pip temporary directories in the workspace. The dependency lock and existing working environments were preserved (D102).

### Residual offline diagnosis

- M2 paired Piper Denis PCM at 20 ms peak RMS 350 and 900, preceded by half a second of quiet. Without the synthetic word «Секунду», the exact sky question decoded in 2/2 cases. With that word and 100 or 300 ms of quiet, the wake count was zero in 4/4 cases. With gaps of 480, 500, 550 and 900 ms, 7/8 decoded the exact question. Exact-first-word wake can therefore miss an otherwise decodable continuous question when preceded closely by speech. The actual live signal was not available to replay.
- M5 compared the ordinary active turn with the production 250 ms barge handoff on the same synthetic frames, at Piper length scales 0.85 and 1.0. At peak RMS 350, both ordinary and interrupted paths returned a question at both rates, with different Vosk substitutions. At peak RMS 900, both paths returned the exact exit classification at both rates. This reproduced an error without a barge and showed how the handoff can also alter a weak utterance. A simulated gate set to 40% of peak RMS prevented barge in all four M5 cases. There was no live echo reference.
- M4 used the same pair of rates and signal levels. Ordinary capture decoded «Стоп, давай короче» in 4/4 cases. The barge event arrived after «Стоп» had fallen outside the retained audio in all four cases and decoded «Давай короче». On a separate 900-RMS pair, 650 ms pre-roll recovered the first word at one rate and changed it to another word at the other. The same pre-roll experiment also changed a weak M5 exit to a question at one of the two rates. Keep the production thresholds and pre-roll pending acoustic evidence (D110).

### Four consented windows · 2026-12-17

The owner approved the Intel Smart Sound microphone and Realtek speakers for these windows and confirmed that paid credits were disabled or unavailable and their balance was zero. The split environment from D112 resolved both WASAPI names and loaded OAuth and speech dependencies. Three checks used local fixtures. The original Escape process stopped at `WAIT` when the owner closed the terminal, so a speaker-only terminal reopened that unused fourth window.

| Window | Measured result |
| --- | --- |
| M2 continuous question | Prefix wake and positive continuation, one exact guarded question and zero greeting turns. ChatGPT returned 142 reported plan tokens (76 input, 66 output). First audible output was 4,506.1 ms after the request, and all three started phrases drained in 15,366.8 ms from first onset to last drain. No output errors, input gaps or queue drops. `M2_REPLY pass=1`. |
| M4 two-metre protocol | The story woke and all three phrases drained. The next question endpoint was 5,935.0 ms after the final drain. No barge, retained-context check or shorter reply. Zero capture drops. `M4_CONTINUATION pass=0`. |
| M5 voice during playback | The long phrase drained after 4,803.1 ms. No barge or command endpoint. The owner said they did not manage to say the command in time, so this window does not test recognition of the exit utterance. `M5_EXIT pass=0`. |
| M5 Escape during playback | The real-console Escape path interrupted the undrained phrase, logged the buffer stop 2,909.5 ms after DAC onset, reset to idle and shut down. Microphone closed throughout. `ESCAPE_PLAYBACK pass=1`. |

The owner confirmed hearing one complete M2 answer with no greeting, and confirmed that Escape stopped a phrase they could still hear. In the music trial the owner was about two metres away and missed the chance to issue the M4 command during playback. The M4 continuation and M5 voice exit remain open (D113). All four audio loops shut down. The local logs passed checks for request count, phrase drains, event order and the absence of a microphone in the Escape window.

### Cued M4 and M5 windows · 2026-12-17

The owner approved two windows of up to 33 s with the Intel Smart Sound microphone and Realtek speakers. The one-shot visual cue appeared at the second phrase in M4 and the first phrase in M5. Both windows used the fake provider and shut down with zero input gaps, queue drops, host overflows or unexpected blocks. No inference was sent.

| Window | Measured and owner-confirmed outcome |
| --- | --- |
| M4 at two metres with moderate music | The owner said the requested command, heard the second phrase cut and heard the short reply about the umbrella. Barge onset to output stop was 331.1 ms. Exactly one fully played phrase was retained in the follow-up history. The shortening prompt matched as «давай короче» and the two continuation phrases drained in 3,223.5 ms from first onset. `M4_CONTINUATION pass=1`. |
| M5 voice exit during playback | The owner said «Джарвис, отбой» once during the phrase and heard the stop. Barge onset to output stop was 502.2 ms. The first endpoint after the barge was a question and no `voice_exit` reset occurred. `M5_EXIT pass=0`. |

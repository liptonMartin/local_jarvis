# Local Jarvis

A Russian-speaking Windows assistant for one laptop. Wake it with “Джарвис”, ask a question in the same breath or after a greeting, and continue hands-free. Audio stays local. Text answers use the owner's ChatGPT subscription.

**Personal-use MVP · `v0.2.0`.** The Windows CLI, local Vosk/Piper voice path, streaming ChatGPT, conversation state and voice interruption are ready for the owner's daily use. The [acceptance record](docs/ACCEPTANCE.md) lists the measured limitations and accepted exceptions.

## Start here

1. Open [the handoff](docs/CONTEXT.md) for the next task and its status.
2. Use the [Codex chat guide](docs/CHATS.md) to resume the current block.
3. Codex owns architecture, implementation, verification and documentation under the [repository instructions](AGENTS.md) and [checklist](docs/TASKS.md). Jarvis uses its own ChatGPT OAuth grant for live replies.

## Project references

| Question | Document |
| --- | --- |
| Who is it for and where is it going? | [Vision](docs/VISION.md) |
| What must work before shipping? | [MVP and acceptance tests](docs/MVP.md) |
| How will audio, text, authentication and cancellation work? | [Architecture](docs/ARCHITECTURE.md) |
| Which work depends on which result? | [Roadmap](docs/ROADMAP.md) |
| What is the acceptance status and how is it verified? | [Acceptance record](docs/ACCEPTANCE.md) |
| What was decided and why? | [Decision log](docs/DECISIONS.md) |

The MVP has no music controls, agent tools, MCP or local language model; live text answers use the included ChatGPT plan allowance. Verified installation and launch commands are below. Project code is covered by [Apache 2.0](LICENSE). Third-party software and voices have their own licenses.

## Run the S2 offline terminal on Windows

S2 uses only the Python standard library. The example `.yaml` is JSON-compatible YAML, parsed without an extra package. From the project root in PowerShell:

```powershell
python -m venv .venv-s2
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
& .\.venv-s2\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_s2.py'
'Привет' | & .\.venv-s2\Scripts\python.exe -X utf8 -m jarvis.cli
```

The sample piped input is noninteractive and exits at end-of-file. For an interactive fake session, run `& .\.venv-s2\Scripts\python.exe -X utf8 -m jarvis.cli`, enter text and type `выход` or press Ctrl+C. Override settings with `--config path\to\config.yaml` or `JARVIS_CONFIG`. The persona is loaded as UTF-8 from `persona.ru.txt`. Change the persona independently of Python code.

The complete project suite includes the S0 OAuth fixture tests and therefore needs the S0 dependencies. In the existing S0 environment, run:

```powershell
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
& .\.venv\Scripts\python.exe -X utf8 -m pip check
& .\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests
```

The fake provider returns deterministic offline text and observes cancellation. The active providers are `fake` and `chatgpt`. The CLI refuses the historical DeepSeek configuration. The text entry point runs directly from `PYTHONPATH` without a build backend.

## Run ChatGPT through the subscription on Windows

Jarvis uses the official Sign in with ChatGPT grant kept in the project's ignored Windows DPAPI store. The existing S0 sign-in is reused when valid. From the project root:

```powershell
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
```

If the grant expires or is revoked, use the OAuth environment to reconnect through the browser. To disconnect Jarvis use `--live logout`.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-s0.txt
.\.venv\Scripts\python.exe -X utf8 -m jarvis_plan --live login
```

In [ChatGPT Settings → Usage](https://chatgpt.com/settings/usage), verify paid credits are disabled or unavailable and the balance is zero. The launch flag confirms that check. If the included allowance is exhausted, Jarvis reports the limit without retrying or switching providers.

For the verified split setup, use both local dependency sets in the launch command's environment:

```powershell
$env:PYTHONPATH = 'src;.;.venv/Lib/site-packages'
```

```powershell
.\.venv-s1\Scripts\python.exe -X utf8 -m jarvis.cli --config config.chatgpt.example.yaml --confirm-plan-only
```

The same config supports voice after the D45 warning and explicit consent. The speaker-only greeting uses `--live-greeting` in place of `--voice` and needs the same consent for playback.

```powershell
.\.venv-s1\Scripts\python.exe -X utf8 -m jarvis.cli --config config.chatgpt.example.yaml --confirm-plan-only --voice --input-name Intel --output-name Realtek
```

### Daily voice launch with a local log

1. Open PowerShell at the project root. Use the existing `.venv-s1` speech environment, local Vosk/Piper models and Jarvis OAuth grant. The setup commands are in this section and [Run the S1 offline speech probe](#run-the-s1-offline-speech-probe-on-windows).
2. Check that paid credits are disabled or unavailable and the balance is zero in [ChatGPT Settings → Usage](https://chatgpt.com/settings/usage).
3. Run the launcher below. When it shows `[IDLE]`, address «Джарвис» and ask a question. The launcher selects the Intel microphone and Realtek speakers. Escape resets the conversation in the focused terminal. Ctrl+C closes Jarvis.

```powershell
.\tools\start_jarvis.ps1 -ConfirmPlanOnly -SessionLog
```

The console shows `Распознано:` after a question is finalized and `Джарвис:` before each answer phrase is submitted for speech. `[PLAYBACK_DRAIN]` confirms playback completion for a phrase. `[LATENCY]`, `[USAGE]`, `[BARGE_IN]` and error codes record the corresponding events.

`-SessionLog` mirrors the application's console output to a new UTF-8 `.log` file under the ignored `.jarvis-local/dialogue/` directory on each run. The file path appears at startup. The log contains readable dialogue text and diagnostic events, so review it before sharing. Run without `-SessionLog` for console output only. The JSONL conversation transcript remains a separate optional config setting. For owner-run live acceptance (D164), use the command prepared for the current checkout. Report the phrase, audible result and log path. Keep the dialogue log local for review. To find the latest console log:

```powershell
Get-ChildItem .\.jarvis-local\dialogue\jarvis-*.log |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First 1 -ExpandProperty FullName
```

## Control Yandex Music on Windows (S11)

The Windows ChatGPT voice mode accepts each of these complete local commands after the wake word.

| Say | Expected action |
| --- | --- |
| «Джарвис, включи музыку» or «Джарвис, запусти музыку» | Keep active playback, resume the paused item, or start My Wave from a closed client on the verified build. |
| «Джарвис, включи избранное» or «Джарвис, запусти избранное» | Open and play «Мне нравится» in the accessible desktop client. |
| «Джарвис, следующий» or «Джарвис, включи следующий трек» | Advance the playing Yandex Music session once. |
| «Джарвис, отключи музыку» or «Джарвис, пауза» | Pause the exact Yandex Music session. |

Music is the success feedback. Jarvis speaks a local error if the action is unavailable or cannot be confirmed. These commands bypass inference and normal dialogue history. Say the wake word again for the next command. Escape cancels a pending request. An action Windows already accepted may still complete.

Run the read-only check from the project root in an interactive Windows session.

```powershell
powershell.exe -NoProfile -NonInteractive -File .\src\jarvis\defaults\yandex_music.ps1 -Inspect
```

Cold My Wave and Liked automation are qualified on build `5.132.0.r22696840`. The executor starts the client with `--enable-features=UiaProvider --force-renderer-accessibility=complete` and waits for its My Wave Play control. Liked needs the same renderer access and a responsive Collection page. A client started manually may need to be relaunched with those flags for Liked. [S11 evidence](docs/MUSIC_RESEARCH.md#closed-client-to-liked-executor-run--2026-12-17)

## Run the S1 offline speech probe on Windows

The isolated experiment uses CPython 3.13.3 x64, with an experimental dependency lock in `requirements-s1.txt`. See [the benchmarks](docs/BENCHMARKS.md) for artifact checksums and qualification status. The lock uses Piper 1.5.0 as required by the current Denis card.

```powershell
python -m venv .venv-s1
.\.venv-s1\Scripts\python.exe -m pip install --only-binary=:all: --no-binary=srt -r requirements-s1.txt
.\.venv-s1\Scripts\python.exe -m pip check
```

Download the Vosk archive and Denis files into the ignored cache. Verify the SHA-256 values against the benchmark table before using the files.

```powershell
$speechCache = '.jarvis-local/speech'
New-Item -ItemType Directory -Force $speechCache | Out-Null
curl.exe --fail --location --output "$speechCache/vosk-model-small-ru-0.22.zip" https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip
foreach ($voiceFile in 'ru_RU-denis-medium.onnx', 'ru_RU-denis-medium.onnx.json', 'MODEL_CARD') {
    curl.exe --fail --location --output "$speechCache/$voiceFile" "https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/denis/medium/$voiceFile"
    if ($LASTEXITCODE -ne 0) { throw "Download failed for $voiceFile" }
}
Get-ChildItem -File $speechCache | Get-FileHash -Algorithm SHA256
Expand-Archive -LiteralPath "$speechCache/vosk-model-small-ru-0.22.zip" -DestinationPath $speechCache
.\.venv-s1\Scripts\python.exe -u -X utf8 tools/speech_probe.py devices
.\.venv-s1\Scripts\python.exe -u -X utf8 tools/speech_probe.py fixtures
.\.venv-s1\Scripts\python.exe -u -X utf8 tools/speech_probe.py bench
```

Use `device-check` to start and close both default streams without reading or submitting PCM. Use the intentional live trial from an interactive Windows terminal. Wait for the prompts, use the built-in devices, and report only match flags, timings, audio quality and conditions. The probe processes microphone buffers locally and keeps no recording or live transcript.

```powershell
.\.venv-s1\Scripts\python.exe -u -X utf8 tools/speech_probe.py live --live
```

Repeat the playback check independently with `play --bounded-piper`. It opens only the WASAPI output device. Compare CPU and RAM with `bench --bounded-piper`. Run this benchmark without concurrent fixtures for cleaner wall-time figures.

```powershell
.\.venv-s1\Scripts\python.exe -u -X utf8 tools/speech_probe.py play --bounded-piper
.\.venv-s1\Scripts\python.exe -u -X utf8 tools/speech_probe.py bench --bounded-piper
```

## Run the local voice preview on Windows

Use the installed S1 environment and local speech artifacts. From the project root in PowerShell:

```powershell
$env:PYTHONPATH = 'src'
.\.venv-s1\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_voice*.py'
.\.venv-s1\Scripts\python.exe -X utf8 -m unittest tests.test_s7
.\.venv-s1\Scripts\python.exe -X utf8 -m unittest tests.test_s8
.\.venv-s1\Scripts\python.exe -u -X utf8 tools/voice_replay.py
.\.venv-s1\Scripts\python.exe -u -X utf8 tools/voice_replay.py --resources
.\.venv-s1\Scripts\python.exe -u -X utf8 tools/playback_demo.py
```

The replay never opens devices. Its nonzero status means at least one expected result failed. On 2026-12-16 the Denis fixtures gave isolated 0/3, arithmetic 2/3, sky 3/3, no-comma 1/3, wake+exit 2/3 and negatives 54/54; the isolated miss remains the S3 blocker. The playback demo opens speakers only and stops the first synthetic phrase before playing the second.

The following commands intentionally open the microphone and speakers. Run them only after the owner explicitly agrees to a sound test, and warn the owner first (D45). Audio is processed in RAM. The guided check reports match flags. The regular preview can show dialogue in the terminal. Set `terminal.show_dialogue` to `false` in a local config to hide it.

```powershell
.\.venv-s1\Scripts\python.exe -u -X utf8 tools/voice_check.py
.\.venv-s1\Scripts\python.exe -u -X utf8 -m jarvis.cli --voice
```

The S8 measurement tool also opens the microphone and built-in speakers. It has no offline mode and requires `--live`; it prints only metrics and saves no audio. Run it only after the D45 warning and explicit consent:

```powershell
$env:PYTHONPATH = 'src'
.\.venv-s1\Scripts\python.exe -u -X utf8 tools/duplex_check.py --live --mode echo --label "builtin"
.\.venv-s1\Scripts\python.exe -u -X utf8 tools/duplex_check.py --live --mode overlap --label "builtin"
```

`--mode echo` plays one synthetic Russian phrase (about 10 s) and counts speaker-only barge-in triggers and post-playback tail frames over the VAD threshold. `--mode overlap` plays a longer synthetic phrase (about 15 s); speak `Стоп, давай короче` during it and the tool stops playback on detection and reports detection and onset-to-stop times. With no indices the tool prefers the non-headphone built-in WASAPI endpoints and prints the selected devices. Use explicit `--input-device`/`--output-device` only if the printed selection is wrong; current indices with Bluetooth endpoints connected have changed during testing. `--gain` in `(0, 1]` scales the synthetic playback level for controlled level checks. `--label` is printed only for the measurement record; it is not saved.

## Profile and protocol checks (S9)

The S9 profiling tools run offline with the installed local speech cache and the fake text provider; they open no microphone, speaker or network connection. They use a simulated in-memory player with explicit setup/device delays, so the results isolate the software pipeline. From the project root in PowerShell:

```powershell
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
.\.venv-s1\Scripts\python.exe -u -X utf8 tools\latency_bench.py latency --pattern continuous --repeats 5
.\.venv-s1\Scripts\python.exe -u -X utf8 tools\latency_bench.py resources --idle-seconds 60 --active-seconds 10
.\.venv-s1\Scripts\python.exe -u -X utf8 tools\latency_bench.py protocol --protocol-part recall --trials 5
.\.venv-s1\Scripts\python.exe -u -X utf8 tools\latency_bench.py protocol --protocol-part false --false-seconds 600
.\.venv-s1\Scripts\python.exe -u -X utf8 tools\latency_bench.py compare --factor gap
.\.venv-s1\Scripts\python.exe -u -X utf8 tools\latency_bench.py compare --factor phrase
```

The voice loop emits one `LATENCY` event per turn with stage deltas: end of name to wake, endpoint decision, wake to endpoint, endpoint to request, request to first delta/first phrase/first PCM, first PCM to playback submission, submission to first callback (stream setup), callback to estimated audible start/device delay, and drain. `PLAYBACK_PREWARM` and `PLAYBACK_START` print sanitized setup/device timings; no dialogue text is placed in telemetry. After S10.3, synthetic isolated wake recall remains 0/20; continuous synthetic questions matched 13/20, and the 600.6 s false-wake run had 0 false wakes. See [BENCHMARKS](docs/BENCHMARKS.md#s103--wake-recall-latency-and-barge-in) for S10.3 tables and conditions.

`tools/latency_live.py --live` is the intentional one-turn live latency check. It opens the selected microphone and speakers, waits for one wake, makes at most one generated reply call and exits after that turn; it saves no audio and prints sanitized metrics. It prefers the non-headphone built-in WASAPI endpoints when no index or name is given. Warn the owner about the device, phrase and duration and wait for explicit yes before running it (D45):

```powershell
$env:PYTHONPATH = 'src;.'
.\.venv-s1\Scripts\python.exe -u -X utf8 tools\latency_live.py --live --config config.chatgpt.example.yaml --confirm-plan-only --input-name Intel --output-name Realtek
```

ChatGPT voice checks require both `requirements-s0.txt` for OAuth and `requirements-s1.txt` for speech in the selected virtual environment. The latency tool checks the OAuth imports before opening either device. Use `--acceptance m2 --wait-for-start` for the single guarded M2 question, and say it after the tool prints `READY scenario=m2`.

For the existing split Windows setup with S0 in `.venv` and S1 in `.venv-s1`, both on 64-bit CPython 3.13.3, set `$env:PYTHONPATH = 'src;.;.venv/Lib/site-packages'` before running the `.venv-s1` command. The full offline suite also runs with that setting.

The gate starts the selected check on Enter. Typing `stop` at `WAIT` exits before an audio stream opens. For `--acceptance m5-escape --wait-for-start`, use the fake config in a focused interactive Windows terminal. After the long phrase becomes audible, press Escape while it is still playing. The acceptance result requires an audio-buffer stop and an Escape reset.

For the local M4 or M5 voice checks, use `config.example.yaml` with `--acceptance m4`, `--acceptance m5-standalone` or `--acceptance m5-playback`. `--acceptance m5-escape` uses the same configuration and a real speaker in a focused Windows terminal with no microphone. Press Escape during the local story and check for `ESCAPE_PLAYBACK pass=1`.

In M4 and M5 playback, say «Джарвис» after `READY`, then say the displayed command at `ГОВОРИТЕ СЕЙЧАС`. The cue appears as the long phrase starting «В дальнем окне» begins. Use the two-metre music condition for M4 and turn the music off for M5.

The S10.3 live M1 sample on the built-in Intel microphone and Realtek speakers measured **1974.8 ms** name-end-to-audible (S9 baseline 2561.1 ms); the owner's stopwatch was about 3 s. Output prewarm later measured 1.6–13.5 ms remaining stream setup, so the one-second target remains missed. The owner accepts 2–3 s during the MVP.

`tools/wake_trial.py --live` is the mic-only sanitized wake-recall check. It prints fixed prompts, waits for Enter before each phrase, reports only flags, wake counts, input gaps and timing, and writes the same sanitized report to ignored `.jarvis-local/tmp/wake_trial_report.txt`; no audio is saved and no network or speaker is opened. Give `--trials` a comma-separated list of `isolated`, `continuous`, `negative`, `negative_service`, `negative_quoted`, `negative_name`; without an index it prefers the built-in Intel microphone:

```powershell
$env:PYTHONPATH = 'src'
.\.venv-s1\Scripts\python.exe -u -X utf8 tools/wake_trial.py --live --input-name Intel --trials isolated,isolated,isolated,continuous,continuous,continuous,negative,negative_service,negative_quoted,negative_name
```

After “Джарвис”, either ask immediately or wait for the reply and ask a follow-up without the wake word. The active session keeps only its own dialogue in RAM. “Пока”, “Всё, спасибо” and “Джарвис, отбой” end the active exchange; the next wake starts a fresh session. The 20 s timer starts after playback drains, pauses while you speak, and resets the session when it expires. Escape in the focused terminal cancels the current turn and resets the session. Ctrl+C exits the app. For a sanitized live session, create ignored `config.local.yaml` with `terminal.show_dialogue: false`; then only telemetry is printed. The local S10.3 reports contain no dialogue or audio.

### Run the second release from its worktree

Use the existing Local Jarvis installation directory when the models, virtual environments and
DPAPI profile are in the daily-use checkout. Confirm the plan-only Usage settings before launch.
From the second-release worktree:

~~~powershell
tools/start_jarvis.ps1 -SetupRoot 'C:\path\to\the\daily-use\local_jarvis' -ConfirmPlanOnly
~~~

The launcher uses the worktree's code and configuration, the supplied installation's dependencies,
speech models and existing Local Jarvis DPAPI profile. With `-SessionLog`, the log is written to
the supplied setup's ignored `.jarvis-local/dialogue` directory. It selects the built-in Intel and Realtek
endpoints by name. Say «Джарвис» by itself for a local reply. Say «Джарвис, включи музыку» or follow the
local reply with «включи музыку». Explicit commands include «включи Мою волну», «продолжи трек»,
«включи избранное» and «следующий трек». The local player is the installed, signed-in Windows
Yandex Music client. The adapter verifies the supported build for UI-based playback. The current
candidate leaves an active Liked queue in place if asked to switch directly to My Wave.

Debug transcripts are off by default. Set `conversation.debug_transcripts` to `true` in a local config to write text-only JSONL files per session under the ignored `.jarvis-local/dialogue/` folder. No audio is written and transcript files are never loaded as conversation memory. The preview defaults to local speech assets and the fake text provider; with `config.chatgpt.example.yaml`, a stored OAuth grant and `--confirm-plan-only`, it uses the ChatGPT subscription. Run it from the project root or pass local config and cache paths with `--config` and `--speech-cache`.

## Compare GigaAM-v4 offline

The experimental comparison uses the [pinned GigaAM-v4 INT8 CTC export and checksums](https://github.com/k2-fsa/sherpa/blob/master/docs/source/onnx/pretrained_models/offline-ctc/nemo/gigaam-v4.rst). Place the verified `model.int8.onnx` and `tokens.txt` under ignored `.jarvis-local/speech/gigaam-v4-ctc-e2e/`. The comparison ran with `sherpa-onnx==1.12.27` on the existing Python 3.13 speech environment. It synthesizes the same fixtures in memory and never opens audio devices.

```powershell
$env:PYTHONPATH = 'src'
.\.venv-s1\Scripts\python.exe -u -X utf8 tools/compare_gigaam.py
.\.venv-s1\Scripts\python.exe -u -X utf8 tools/compare_gigaam.py --questions-only
```

The candidate missed every exact isolated wake in this fixture set. On 18 completed questions, both models scored 18/18 with digit equivalence. GigaAM median decode took 73.5 ms versus 540.7 ms for Vosk. Vosk remains the production recognizer. See [comparison results](docs/BENCHMARKS.md#gigaam-v4-offline-comparison).

The consented live comparison used the same Vosk wake for both decoders and measured the resulting answers through ChatGPT and WASAPI. Vosk retained its advantage at the live endpoint. See [live post-wake results and command](docs/BENCHMARKS.md#s103--live-post-wake-ab).

Use the A/B tool's `--diagnose-input` option for a consented microphone-only check of host overflow, queue drops and decoder stalls. It leaves the speakers closed and sends no request. See [capture diagnostics and the corrected A/B run](docs/BENCHMARKS.md#input-queue-diagnosis-and-corrected-ab).

## Acceptance status (S10)

The [S10 acceptance record](docs/ACCEPTANCE.md) contains the evidence for the personal-use release and the remaining engineering checks:

- M3, M6, M7 and owner-only M8 pass. M1 recorded the exact owner sequence, with 3741.8 ms to audible greeting against the 1,000 ms target. The active provider is ChatGPT through the included plan.
- S3 remains open. Prior owner wake recall passed isolated 3/3 and continuous 5/5. Synthetic Piper Denis isolated recall remains 0/3, and the S9 replay was 0/20 isolated and 13/20 continuous. The experimental Vosk/GigaAM-v4 post-wake arms remain available in the comparison harness.
- M2 complete standard-path playback, M4 continuation at two metres with moderate noise and M5 Escape with an active output buffer passed. M5 voice exit on the interruption utterance remains open.
- The clean S1 installation passed. Live idle and active memory measurements met the resource targets in the owner sample. See [ACCEPTANCE](docs/ACCEPTANCE.md#resource-and-spend-targets) for the measured target and spend results.

Offline verification from the project root in PowerShell (`PYTHONPATH=src`, `PYTHONUTF8=1`; no microphone, speaker or network opened):

```powershell
.\.venv-s1\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_[sv]*.py'
.\.venv-s1\Scripts\python.exe -X utf8 -m unittest tests.test_s9
.\.venv-s2\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_s2.py'
.\.venv-s2\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_s6*.py'
.\.venv-s1\Scripts\python.exe -X utf8 -m compileall -q src tests tools
```

On 2026-12-16 these gave **106 active tests OK** in `.venv-s1`, 10 S9 tests OK, **6 S2 and 36 S6 tests OK** in the fresh standard-library `.venv-s2`, and `compileall` exit 0; `.venv-s1` `pip check` was clean. On 2026-12-17 a separate clean S1 venv reproduced all 22 pins. Where the isolated SRT build stalled, install `setuptools==80.9.0 wheel==0.45.1` first and add `--no-build-isolation` to the S1 dependency command. In that environment, `pip check`, 112 active tests and `compileall` passed. The Codex handoff reran all 106 active tests, `pip check` and `compileall`, and verified the offline terminal exited 0 at EOF. [TASKS](docs/TASKS.md#s10--accept-or-hold-the-mvp) tracks the remaining S10.3 work. The separate [S11 branch](docs/TASKS.md#s11--yandex-music-after-mvp) passed 149 offline tests.

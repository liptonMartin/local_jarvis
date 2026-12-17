# MVP acceptance record · S10

**Date:** 2026-12-17 (S10 audit 2026-12-15, S10.3 evidence 2026-12-15–17)
**Scope:** [release rule](MVP.md#targets-and-evidence), scenarios M1–M8, resource and spend targets, privacy, restart and troubleshooting instructions, S10 audit evidence and S10.3 live/offline evidence.

**Verdict: HOLD — the MVP is not accepted yet.**

The S10 audit's offline, privacy, cost and outbound checks still pass, and S10.3 materially improved the owner's live wake path. The release rule is still not met:

- S3 owner live recall now passes (isolated 3/3, continuous 5/5, negatives 4/4 twice, no input gaps), but the synthetic Piper Denis isolated replay remains **0/3** (S9 protocol **0/20**) and synthetic wake qualification remains open. Live acceptance is scoped to the owner’s voice (D98).
- M2 completed in the A/B harness and still needs full playback on the standard voice path. M4 stopped and retained the heard context at two metres and still needs a spoken continuation at that distance. M5 confirmed standalone «Джарвис, отбой» and Escape between phrases. Voice exit on the interruption utterance and Escape during active sound remain open.
- The one-second greeting target is still missed: live name-end-to-audible **1974.8 ms** software estimate and about **3 s** by the owner's stopwatch. The owner accepts 2–3 s during the MVP.
- A clean S1 pip install was not reproduced in this session.

M8 remains partial. The owner rated the style **5/5** and S7 demonstrated multi-turn conversation. A live trial with a second person has no recorded evidence. S11 has not started.

## Codex handoff verification · 2026-12-16

The 106 active offline tests passed again. The fake terminal exited 0 at EOF, `pip check` found no broken requirements and `compileall` exited 0. The offline Vosk/Piper replay (`.\.venv-s1\Scripts\python.exe -X utf8 tools/voice_replay.py`) reproduced isolated 0/3, arithmetic 2/3, sky 3/3, no comma 1/3, wake plus exit 2/3 and negatives 54/54. The replay exited 1 because some positive cases missed.

## Current provider and speech checkpoint · 2026-12-16

- **D87.** The normal text CLI with the ChatGPT plan config returned «Четыре» on one synthetic request through the existing OAuth grant (`gpt-6-luna`, 91 tokens, exit 0). The owner confirmed paid credits were disabled or unavailable and the balance was zero before inference. Audio devices were closed. ChatGPT live voice and provider-specific failure behavior on the laptop remain to be qualified.
- **D88–D89.** GigaAM-v4 INT8 CTC ran on CPU and failed exact-first-word activation on all 15 synthetic positives. All 54 negatives stayed clean. Both models scored 18/18 for completed questions with `2` equivalent to `два`. GigaAM decoded the ready clips in median 73.5 ms versus 540.7 ms for Vosk. Vosk remains the default. [Comparison](BENCHMARKS.md#gigaam-v4-offline-comparison).

## Live post-wake A/B · 2026-12-16

The owner's sky question reached ChatGPT and played a correct response in both decoder arms, without a separate greeting. The owner heard both replies. Both transcribers matched 3/3 successfully captured sky questions. The reported onset estimates were 5052.9 ms (Vosk) and 4672.3 ms (GigaAM) from the last voiced block. The candidate added an estimated 24.6–41.8 ms at the shared endpoint. The faster GigaAM reply came with a faster provider/playback stage. The arithmetic attempts did not reach post-wake recognition. Keep M2 partial pending repeatable standard voice-path behavior. [Measurements](BENCHMARKS.md#s103--live-post-wake-ab).

The gated repeat produced one exact paired winter capture and a Vosk device-onset estimate of 5.214 s. The GigaAM trials with input discontinuities did not yield end-to-end measurements. The owner reported a key press coinciding with playback stopping on the fourth trial. The A/B input stream was closed during playback and the harness logged a reply timeout. Reproduce production key handling and acoustic false barge-in separately (D95). [Repeat results](BENCHMARKS.md#gated-ab-repeat-protocol).

The D96 diagnostic isolated the input gaps to application queue saturation. After increasing the bounded queue to 100 frames, the two A/B turns recorded zero input gaps. Both decoders matched the winter questions. The measured Vosk and GigaAM onset estimates were 4.411 s and 6.584 s on separate live provider requests. The standard CLI still needs its remaining M2 repeatability and other scenario checks. [Capture and timing details](BENCHMARKS.md#input-queue-diagnosis-and-corrected-ab).

## S10.3 evidence · 2026-12-16

### Wake recall and S3

D78 added Vosk n-best wake alternatives, a 500 ms wake-finalization quiet window and a lazy 1.1 s prefix decoder. The prefix decoder only confirms an exact first word; no prefix result is reused for the question, which still receives PCM after the timed name end.

| Test | Result |
| --- | --- |
| Owner live isolated «Джарвис» | **3/3**, all exact, `confirm_delay_ms` 100–140 ms in the first trial run |
| Owner live continuous «Джарвис, почему небо голубое?» | **5/5** with the prefix verifier, all question text matched; before it, 2/3 and 3/5 in two live runs |
| Owner live negative phrases | **4/4** in two runs: «Сегодня тихий вечер», «Что такое сервис?», «Произнеси слово Джарвис», «Джарвисон живёт в романе» |
| Live input gaps | `input_gaps=0` in the reported trials |
| Synthetic replay (`tools/voice_replay.py`) | isolated **0/3**, arithmetic 2/3, sky 3/3, without comma 1/3, wake+exit 2/3, negatives **54/54** |
| Offline protocol recall | isolated **0/20**, continuous **13/20** (quiet desk 5/5, moderate desk 2/5, quiet far 5/5, moderate far 1/5) |
| Offline false wakes | **600.6 s / 187 segments, 0 false wakes, 0 false turns** |
| Offline wake latency | median name-end-to-wake **935.0 ms** (was 1551.1 ms); name-end-to-audible 2648.3 ms (was 2875.4 ms) |

The owner live path now works, but the synthetic isolated failure is the S3 replay-isolated check. D83 records the open owner decision: accept the residual Vosk cross-speaker risk for the MVP or address it with the post-MVP Sber/GigaAM model/verifier.

### Greeting latency and M1

S10.3 live M1 sample (`tools/latency_live.py --live --config config.deepseek.example.yaml`): built-in Intel microphone and built-in Realtek speakers, one isolated «Джарвис», one generated DeepSeek greeting. `name_end_to_wake_ms=440.0`, `request_to_first_delta_ms=1175.7`, `request_to_audible_ms=1533.6`, **`name_end_to_audible_ms=1974.8`** (S9 baseline 2561.1). The owner timed about **3 s** from the end of the name to first sound. The run recorded 94 tokens (85 prompt, 9 completion), estimated $0.00001815. The one-second target remains missed; the owner accepts 2–3 s during the MVP.

D80 later added output-stream prewarm during the provider wait. Live later sessions showed `PLAYBACK_PREWARM` 194–541 ms and remaining `submit_to_callback_ms` 1.6–13.5 ms. The 1974.8 ms DeepSeek sample did not show a prewarm event and still had 200.2 ms setup, so it does not include this later benefit. Generated greetings remain mandatory; no canned fallback was added.

### M2, M4, M5 and M8 live findings

- **M2.** One DeepSeek session was run with a continuous phrase. The first phrase was detected as a wake via the prefix verifier but the continuation decision was `false`, so a greeting request was started; the owner's re-ask interrupted it before audio. The re-asked question received one full answer. A later follow-up answer was cut by a `BARGE_IN` with `voiced_ms=160`, `heard_phrases=0`, followed by `EMPTY_UTTERANCE` while the owner was silent. The owner accepted Vosk's ASR misrecognition as a model limitation to revisit with the Sber/GigaAM model after MVP. A clean live continuous-wake M2 answer is still not recorded.
- **M4 and false barge-in.** The M2 session's false interruption was reproduced in a local fake-provider session: `BARGE_IN` about 0.7 s after playback start, `echo_state=bypass`, `mic_rms=116.2`, VAD threshold 70, 160 ms above threshold, `heard_phrases=0`, `EMPTY_UTTERANCE`, owner silent. D82 raised the default barge onset from 160 to 240 ms and added sanitized echo diagnostics. Offline synthetic interruptions are **5/5 at 240 ms**; live controlled overlap (`tools/duplex_check.py --live --mode overlap`) interrupted **1/1**, detection **204.8 ms**, onset-to-stop **253.1 ms**, `voiced_ms=240`. Two clean fake-provider answers after the change had no false barge-in. Longer non-speech transients can still trigger; live moderate-noise/two-metre M4 conditions and live heard-context quoting remain unverified.
- **M5.** A live fake-provider session verified the **20 s idle reset** after a greeting. Live Escape, standalone «Джарвис, отбой» and exit during playback were not confirmed in S10.3; S5/S7 live exit phrases after playback remain the earlier evidence. The owner's short fake answer was too short to verify interruption; the controlled M4 overlap test above covers the barge threshold.
- **M8.** Owner rating **5/5** for the DeepSeek answer style: male Russian voice, informal «ты», calm, confident, concise, with appropriate tone. Playback was verified on WH-CH520 headphones and built-in Realtek speakers. S7 demonstrated multi-turn conversation with the owner. The second-person trial was removed from live acceptance for personal use (D98).

### Offline suite and S1 environment

| Command (project root, `PYTHONPATH=src`, `PYTHONUTF8=1`) | Result |
| --- | --- |
| `.\.venv-s1\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_[sv]*.py'` | **106 tests OK, exit 0** |
| `.\.venv-s2\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_s2.py'` | **6 tests OK** |
| `.\.venv-s2\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_s6*.py'` | **36 tests OK** |
| `.\.venv-s1\Scripts\python.exe -X utf8 -m unittest tests.test_s9` | **10 tests OK** |
| `.\.venv-s1\Scripts\python.exe -X utf8 -m compileall -q src tests tools` | exit 0 |
| `.\.venv-s1\Scripts\python.exe -m pip check` | No broken requirements found |

A fresh S1 environment under `.jarvis-local/tmp/venv-s1-clean` was attempted. `python -m venv` failed in `ensurepip` under the DSH sandbox; recreating with `--without-pip` and using `.venv-s1` `pip --python` installed nothing and spun a process until it was killed. The incomplete environment and temporary model copies were removed. The existing pinned `.venv-s1` and the fresh S2 environment were verified; clean S1 installation remains a setup-reproduction gap.

### Cost

Recorded S10.3 DeepSeek usage: 94 tokens for the M1 latency sample (85 input, 9 output) plus 280 tokens for two completed M2-session requests (217 input, 63 output), **374 tokens / estimated $0.00008850**. The interrupted greeting request recorded no usage. Cumulative recorded Jarvis live usage is **3,118 tokens (2,428 input, 690 output), estimated $0.00077820**. The platform billing page is authoritative. No top-up, paid fallback or provider switch occurred; the separate key remains in DPAPI `.jarvis-local/deepseek.key`.

### Repository, privacy and outbound audit

The S10 audit remains valid: no real keys, secrets, audio, recordings or saved dialogue in non-ignored files; the mocked outbound body contains exactly `model`, `messages`, `stream` and `thinking`, with system/user roles, `model=deepseek-flash`, `stream=true`, `thinking={"type": "disabled"}`, no tools and no audio fields. S10.3 added no network payload fields and no audio writes. New live reports are sanitized flags/timings/RMS under the ignored `.jarvis-local/tmp/` directory; no transcript or audio is stored there. `config.local.yaml` is ignored and sets `terminal.show_dialogue: false` for sanitized live sessions. `.jarvis-local/` and `.venv-s1/` remain ignored; `.idea/` stays untracked and ignored.

## Acceptance matrix

Status legend: **Pass** — required observation demonstrated; **Partial** — core observed but a required live condition or sub-case remains open; **Open** — not yet verified; **Miss** — measured result outside target.

| ID | Required observation | Evidence | Status | Open item |
| --- | --- | --- | --- | --- |
| M1 | Start, wait, speak unrelated Russian, then say «Джарвис» alone. Terminal shows readiness; no pre-wake conversation traffic; one fresh short spoken Russian greeting from the configured provider; no prerecorded greeting. | Exact owner sequence observed on 2026-12-16: zero pre-wake activation or traffic, one isolated wake, one ChatGPT greeting and playback drain. | **Pass** | The greeting speed target has a separate measured miss. S3 synthetic qualification remains open. |
| M2 | Say «Джарвис, почему небо голубое?» without a pause. Answer once; keep the first word after the name; no separate greeting. | Exact continuous question reached ChatGPT once in the standard voice path on 2026-12-17. No greeting preceded the answer. A later run matched the question before a local setup failure. A ready-gated retry in the corrected environment ended with signal, zero drops and no wake. | **Partial** | The prior plan reply was cut by the agreed capture window. Verify repeatable wake and complete playback. |
| M3 | Say «Запомни число 37», then «Какое число я назвал?». Continue without a wake word and answer 37; keep context in RAM while active. | S7 live follow-up conversation and offline history/session tests. | **Pass** | None for the core scenario; context is RAM-only by design. |
| M4 | During a long answer say «Стоп, давай короче». Stop playback, handle the new request, ignore late audio and retain only the heard part of the interrupted reply; speaker output alone must never start a turn. | S8 echo-only check was clean. The two-metre music rehearsals verified stopping and retaining only fully drained phrases, including exact history at 452.3 ms to stop. The desk trial verified the abbreviated request and exact heard-prefix quote. | **Partial** | The two-metre control prompt did not match and there was no spoken continuation. |
| M5 | Say «Всё, спасибо», «Пока» or «Джарвис, отбой» standalone; also Escape in the focused terminal and 20 s of silence after playback. Each ends the session independently; cancel work, clear conversation and resume listening; do not end on quoted words; a new wake starts fresh. | All three standalone phrases and 20 s idle have live evidence. Real Escape cancelled the story between phrases and returned to idle. The during-playback voice command stopped sound in 379.3 ms, then produced a question. A later separate utterance caused voice exit. | **Partial** | Verify voice exit on the same utterance that interrupts playback. Verify Escape during active audio for direct speaker-stop evidence. |
| M6 | Simulate offline, timeout, invalid key, insufficient balance, denied mic and missing output. Explain locally in Russian when sound works, show actionable terminal status, recover safely; no retry loop, purchase or paid switch; a new wake works after connectivity returns without restart. | S6/S4/S1 offline failure and device tests; S5/S7 local error recovery. | **Pass** | No live paid error was induced (deliberately avoided); M6 specifies simulation and that is covered. |
| M7 | Watch the terminal, inspect transport, files and shutdown during use. Show states, dialogue, latency, RAM and sanitized errors; no saved conversation or recordings by default; optional debug transcripts stay in the ignored folder and never in Git; no audio uploaded; Ctrl+C closes devices and sessions cleanly. | S10 audit: no secrets/audio/transcripts; outbound payload text-only; sanitized telemetry; S9 RAM/CPU and per-turn `LATENCY`; S2/S5/S7/S8 offline shutdown/transcript tests; S10.3 sanitized reports under ignored `.jarvis-local/tmp`. | **Pass** | Live idle/active CPU/RAM with real audio was not separately sampled; shutdown paths are covered by tests and live tool exits. |
| M8 | Try a normal multi-turn conversation with the owner. Male Russian voice, informal «ты», calm, confident, concise, occasional appropriate humour; no owner identification; personality editable independently. | S7 multi-turn live with the owner; Piper Denis medium; persona file; S10.3 owner rating **5/5**. Playback was heard through two audio outputs. | **Pass** | The owner confirmed that second-person testing is outside the personal-use acceptance scope (D98). |

The D110 offline probes reproduced wake loss with preceding speech, low-signal command substitutions and loss of «Стоп» during the barge handoff. These establish failure mechanisms on synthetic input. M2, M4 and M5 still require acoustic evidence. With D111, the harness reports a completed error-free M2 question reply and requires a stopped undrained phrase for M4 and both M5 playback checks. [Offline measurements](BENCHMARKS.md#residual-offline-diagnosis).

## Resource and spend targets

| Goal | Measurement and evidence | Status |
| --- | --- | --- |
| Wake to spoken greeting ≤ 1,000 ms | S9 baseline live **2561.1 ms** name-end-to-audible; S10.3 live **1974.8 ms** software estimate and **about 3 s** by owner stopwatch; S10.3 wake fixes reduced median offline name-end-to-wake from 1551.1 to 935.0 ms. Prewarm later replaced 526.3 ms setup with 1.6–13.5 ms in other live sessions, but the 1974.8 ms sample did not include it. The exact M1 retest using ChatGPT measured **3741.8 ms** at the device. | **Miss** — still above 1 s. The owner accepts 2–3 s during the MVP; S10.3 optimization is recorded. |
| Idle RAM ≤ 500 MB | 402.7 MB max sampled RSS with live audio during 60 s of warmed idle (D99). | **Met in the measured live run.** |
| Active RAM ≤ 1,000 MB | Peak sampled working set 547.7 MB in the live ChatGPT question response (D100). | **Met in the measured live run.** |
| Idle CPU ≤ 3% | 0.314% over 60 warm seconds normalized across the logical CPUs, with Intel input open (D99). | **Met in the measured live run.** |
| Additional spend only through the included ChatGPT plan | Jarvis OAuth, owner confirmed paid credits disabled or unavailable and balance zero. Current M1 and M2 observations recorded 93 and 189 plan tokens. | **Met by the observed plan-only flow.** |

## Historical DeepSeek setup, privacy, restart and troubleshooting

Use the [current ChatGPT setup](../README.md#run-chatgpt-through-the-subscription-on-windows) for live requests. The historical DeepSeek account and spend notes below describe the earlier acceptance runs.

### Account and key

- The MVP uses the owner's prepaid DeepSeek balance through a **separate Jarvis API key** under the same account; it may share the balance with DSH (D48). Never paste a key into chat, docs, fixtures or logs and never reuse DSH, browser or OpenCode credentials.
- Store the key through hidden terminal input: `.\.venv\Scripts\python.exe -X utf8 -m jarvis.cli --set-deepseek-key`. Windows DPAPI encrypts it into ignored `.jarvis-local/deepseek.key`. `DEEPSEEK_API_KEY` is used only when that file is absent; a stored key wins; a corrupt file gives a local credentials error.
- Use `config.deepseek.example.yaml` only for intentional live calls; `config.example.yaml` keeps the offline `fake` provider. There is no automatic top-up, credit purchase, paid fallback or silent provider switch. Revoke or rotate the key at the DeepSeek platform and rerun the hidden-input command; check the platform billing page for authoritative usage.
- Provider failures are local Russian phrases plus terminal codes (401 authorization, 402 balance, 429 rate limit, 5xx server, timeout/offline, credentials, protocol/request). Fix the key/balance/network, then wake again; there is no retry loop.

### Privacy

- Microphone audio stays in RAM and on the local device. Only the persona system message and the active dialogue text needed for the request are sent to `api.deepseek.com/chat/completions`; audio is never uploaded. The request contains no tools.
- Follow the DeepSeek data-policy note in D54 and README: customer inputs/outputs may be used to improve models after encryption and de-identification unless separately agreed in writing. Avoid personal data in prompts.
- Debug transcripts are **off by default** (`conversation.debug_transcripts: false`). If enabled for troubleshooting, they are text-only JSONL files per session under the ignored `.jarvis-local/dialogue/` folder, are never loaded as conversation memory and must never be committed. `terminal.show_dialogue: false` hides terminal dialogue.
- S10.3 live reports under `.jarvis-local/tmp/` contain only sanitized flags, timings, RMS, thresholds, device names and token usage; no transcript or audio. They remain ignored and local.
- Local state: `.jarvis-local/deepseek.key` (DPAPI key), `.jarvis-local/profile.dpapi` (historical ChatGPT plan state, unused), `.jarvis-local/speech/` (downloaded Vosk/Piper artifacts), optional `.jarvis-local/dialogue/` and temporary reports under `.jarvis-local/tmp/`. These are ignored by Git. To wipe local state, close the app and remove `.jarvis-local/` (you will need to store the DeepSeek key and re-download speech models afterward); `config.local.yaml` is also ignored.

### Restart and shutdown

- Ctrl+C exits the app and closes the active devices/sessions; EOF and the standalone exit phrases end a session. Escape in the focused terminal cancels the current turn, stops playback and resets the conversation; 20 s of silence after playback drains resets it too. Live 20 s idle was confirmed in S10.3; live Escape and exit during playback remain listed in the matrix.
- A new process starts in IDLE with no persisted dialogue. The DPAPI key and downloaded speech cache persist; no conversation history is loaded from disk. The next wake starts a fresh session.
- Device indices can change when Bluetooth endpoints appear or disappear. Prefer `--input-name`/`--output-name` (case-insensitive substring) or enumerate with `tools\speech_probe.py devices`. On 2026-12-16 the built-in mic and Realtek output were observed as input 9/output 8; the values 14/13 were valid earlier. The test tools prefer non-headphone built-in devices when no index is given.

### Troubleshooting

| Symptom | Check and action |
| --- | --- |
| No wake on «Джарвис» | Use the exact word and the built-in mic; choose it by name (`--input-name Intel`) or enumerate devices with `tools\speech_probe.py devices`. The owner live path now passes isolated 3/3 and continuous 5/5; synthetic Piper Denis isolated still fails (0/3, S9 0/20), so cross-speaker recall remains a known Vosk limitation. A live `tools/wake_trial.py --live` run needs the D45 warning and consent. |
| No sound or missing output | Check Windows output and choose the built-in endpoint by name (`--output-name Realtek`) or explicit index. A missing/disconnected endpoint is handled locally with a visible status and released streams (simulated in tests). The default output can change when headphones are connected. |
| Provider error phrase | Read the local code: 401 replace the key with the hidden-input command; 402 is insufficient balance (owner action; no auto top-up); 429 wait; 5xx/network/timeout retry later with a new wake. Do not paste secrets or edit provider fallback settings; none exists. |
| Missing speech files | Re-download the Vosk archive and Denis files into `.jarvis-local/speech`, verify the SHA-256 values in [BENCHMARKS](BENCHMARKS.md#s1--local-speech-qualification), extract the archive and rerun the offline tests. |
| Dialogue or audio privacy concern | Confirm `conversation.debug_transcripts: false` and `terminal.show_dialogue` as desired; check that `.jarvis-local/dialogue/` is absent or ignored; no recordings are written by default. S10.3 reports are sanitized and ignored. Run the repository scan for key/token/audio patterns before any commit; keep `.idea/` ignored. |
| Offline test failure | Set `PYTHONPATH=src` and `PYTHONUTF8=1`, use `.venv-s1` for speech tests, and rerun the full active suite. The historical `jarvis_plan` S0 tests are separate and unused. |
| False interruption from a short sound | D82 raised the default onset to 240 ms; the reproduced 160 ms transient no longer triggers in tests. Longer non-speech transients can still trigger. Use the new `BARGE_IN` echo fields (`echo_state`, `echo_ratio`, `mic_rms`, `residual_rms`, thresholds) for diagnosis. |

[Owner acceptance run details](BENCHMARKS.md#s103--owner-acceptance-2026-12-1617).

[Final checkpoint and clean-install evidence](BENCHMARKS.md#final-checkpoint--2026-12-17).

## Open limitations and next work

1. **S3 synthetic isolated recall (blocker).** Owner live recall now passes, but Piper Denis isolated is 0/3 (S9 protocol 0/20), and continuous synthetic recall is 13/20. The S3 exit remains open. Qualify wake under the approved requirement. Any proposed waiver requires an explicit owner decision. The offline GigaAM-v4 comparison is recorded under D88.
2. **M2 complete live continuous-wake answer.** An exact question reached ChatGPT once and the response started. The consented window cut the long response. Complete the remaining playback observation.
3. **M4/M5 live conditions.** Complete the two-metre continuation. Verify voice exit on the utterance that interrupts playback, and Escape while a phrase is still audible.
4. **Clean S1 install.** Passed in a fresh CPython 3.13 venv. All 22 pinned packages installed using the explicitly bootstrapped SRT build dependencies. Pip check, 112 tests and compileall passed (D102).
5. **Latency.** The one-second target is still missed (1974.8 ms software / about 3 s stopwatch). The owner accepts 2–3 s during the MVP. The prewarm optimization was verified in later live sessions but not in the recorded DeepSeek M1 sample.
6. **Barge onset trade-off.** The 240 ms onset removed the reproduced 160 ms false trigger and still interrupted in the controlled live overlap test; longer non-speech transients remain a limitation. S8's live timings at 160 ms are historical.

**Next task.** Continue the open M2, M4 and M5 trials in [Codex](CHATS.md#chat-g) after owner consent. The M2 miss was not reproduced offline, and the M5 command still has synthetic misses. [Targeted offline diagnosis](BENCHMARKS.md#targeted-offline-diagnosis). The S3 exit remains open under the owner-only scope in D98. Re-apply the release rule before S11.

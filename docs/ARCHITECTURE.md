# Implemented MVP architecture

Python on Windows, one terminal process, small bounded queues, local audio workers, an asyncio coordinator and a streaming text provider. Vosk and Piper run on CPU. Codex owns further architecture and implementation (D84). The current readiness evidence is in [ACCEPTANCE](ACCEPTANCE.md).

## Data flow

```text
microphone -> echo control -> local speech detection -> Russian recognition
                                     |                       |
speaker reference -------------------+              wake + trailing words
                                                             |
                                               conversation coordinator
                                                |                    |
                                        local end commands    active text only
                                                                    |
                                                           ChatGPT Responses stream
                                                                    |
speakers <- cancellable player <- local male voice <- phrase buffer <-+
    |                                  ^
    +---- playback reference           +---- local error messages
```

| Module under `src/jarvis` | Responsibility |
| --- | --- |
| `cli.py`, `config.py`, `keyboard.py` | Entry points, JSON-compatible YAML validation, persona loading, Escape and shutdown |
| `audio.py`, `speech.py` | WASAPI input, timestamps, 48 kHz to 16 kHz resampling, Vosk wake detection, VAD and continuation decision |
| `voice.py`, `conversation.py` | Coordinate audio and requests, capture complete questions, classify local exits, own session state and heard history |
| `duplex.py` | Playback reference, echo cancellation and interruption detection |
| `streaming.py`, `output.py` | Segment streamed text, synthesize local speech and play cancellable WASAPI output |
| `chatgpt.py`, `http_stream.py`, `jarvis_plan/`, `fakes.py` | Plan Responses protocol, cancellable HTTPS transport, local OAuth session and deterministic offline dependencies |
| `metrics.py`, `interfaces.py` | Turn timings, terminal telemetry and adapter interfaces |

## Text provider

The MVP uses the official Sign in with ChatGPT grant (D87). The app loads its own Windows DPAPI profile under `.jarvis-local/` and refreshes the access token as needed. The existing `jarvis_plan` OAuth code handles sign-in, refresh and revocation. The active CLI uses `config.chatgpt.example.yaml` and requires `--confirm-plan-only` before starting a live mode. The flag records the owner's account check. ChatGPT controls the account's credit settings.

`chatgpt.py` sends one direct HTTPS Responses API request to `api.openai.com/v1/responses`. It supplies the persona in `instructions` and only the necessary active user/assistant text in `input`. It sets `store: false` and `stream: true`. The provider emits text deltas and requires `response.completed`. The shared transport enforces deadlines and cancellation. No tools, audio, API-key billing, retry or fallback are configured. The retired DeepSeek config is refused before device setup or credential access.

The live text entry point verified `gpt-6-luna` with the owner's existing grant on 2026-12-16. Actual model entitlement is established by a completed turn. The test did not open audio devices. [Official plan request contract](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations).

## Local speech experiments

The [laptop measurements](BENCHMARKS.md) qualify shared WASAPI at 48 kHz, test free Vosk and three grammars, and record Piper 1.5.0 with the Denis voice on CPU. Free Vosk recognized both owner wake patterns and retained the continuous question. Its synthetic isolated misses and the narrow grammars' false positives keep the production wake policy provisional. Keep the full input window for free recognition. The measured bounded ONNX Runtime settings meet the component resource budget. The owner verified prefilled WASAPI rendering. Preserve a bounded prefill when implementing cancellable playback, and qualify acoustic echo and overlap during integration.

- Baseline: [Vosk small Russian](https://alphacephei.com/vosk/models) shared by wake and free recognition. Check vocabulary and actual pronunciation of “джарвис” before relying on constrained grammar. A restricted grammar alone can hallucinate the name on unrelated speech. Evaluate negatives. If weak, test a lightweight dedicated Russian keyword detector or local phonetic variants against the same samples. Preserve the spoken trigger.
- Use a short bounded in-memory lookback around the trigger and timestamps to retain trailing words. Strip audio and text before the wake boundary. Only a confirmed activation enables sending text. One recognizer must not consume samples the other needs.
- Start with [Piper Denis](https://huggingface.co/rhasspy/piper-voices/tree/main/ru/ru_RU/denis/medium). Measure warm start and CPU. Validate engine, voice and dataset terms before downloading or distributing. Compare installed Microsoft Pavel through System.Speech if Piper misses the budget. The owner confirmed audible playback in S1. Keep heavy model downloads out of Git.
- Detect native capture/render formats and resample once per path as necessary. Keep audio callbacks short. Benchmark Windows echo cancellation with the actual devices, then a render-reference software solution if needed. Suppressing all mic input during speech breaks M4. Test echo-only, human-only and simultaneous speech.
- Resolve Windows Python wheel support in an isolated environment. Try installed 3.13.3 first. If a dependency is incompatible, select a supported interpreter for the project and document it. Keep the global installation untouched.

**GigaAM-v4 experiment (D88).** The INT8 CTC model was evaluated with sherpa-onnx on CPU. The full-utterance decoder is useful for checking transcript quality after an utterance is available. It did not confirm the exact wake word on the synthetic positives. The online Vosk path remains active. See [BENCHMARKS](BENCHMARKS.md#gigaam-v4-offline-comparison).

### Implemented local voice preview

`python -m jarvis.cli --voice` loads installed Vosk and Piper files from the ignored speech cache and opens shared WASAPI. The text-only command still runs on the standard library. In voice mode, a 100-block input queue holds at most two seconds of 48 kHz mono int16 PCM (D96). ADC timing maps into monotonic time using each contiguous sequence's sample count. The consumer carries the low-pass filter state across blocks and resets it after a gap. A gap abandons the speech turn and requires quiet before the next wake. PortAudio may report an overflow without the number of samples lost. The live A/B harness records host overflows, unexpected callback sizes, application queue drops and decoder wall time to distinguish capture failures (D96).

Free Vosk confirms the exact first timed word in a stable partial, a final result or a final n-best alternative. Wake decoding finalizes after 500 ms of quiet. If the main decoder is still undecided, a separate decoder can verify the first 1.1 s of the segment (D78). One model backs both recognizers. Only the sample interval after the confirmed name reaches the question recognizer. The 350 ms continuation decision uses a timed following word or sustained local activity. The 40 ms acoustic guard affects only activity detection. The capture keeps the in-frame suffix. Lookback and capture are bounded to 12 s, with 200 ms of quiet lead-in at speech starts. Activity starts at 300 counts RMS and adapts using the rolling minimum measured outside active requests, with a 70-count floor (D70). Question recognition collects Vosk finals across native endpoints and ends after 950 ms of silence or the capture limit. Exit matching uses complete normalized utterances. S3's real-model replay remains open for wake recall.

Piper uses two CPU threads, no CPU arena, and no spinning. Render is limited to 320 characters and 20 s of 48 kHz PCM per call. Playback uses a prefilled WASAPI callback, logs a first-buffer DAC estimate, and reports drain or abort. The voice loop pre-opens the output stream while awaiting the provider (D80). Devices can be selected by index or name (D79). The offline coordinator asks the fake provider for a greeting or a question response, and can speak typed local failure messages. S7 implements session/turn IDs, active RAM history, the 20 s post-playback timer with speech-onset pause, voice-exit/error/Escape resets and opt-in text-only transcripts under the ignored `.jarvis-local/dialogue/` folder (D58–D61). S8 implements full-duplex capture, playback-reference echo control and the heard-part ledger (D64–D70). `PlaybackReference` records the rendered 16 kHz PCM timeline and estimated DAC start. `EchoCanceller` finds the bulk delay by normalized cross-correlation, fits and holdout-validates a short Wiener FIR on an echo-only window, freezes it, and raises the barge threshold by its residual/reference ratio. When loud reference audio produces no linear echo signature it enters a validated echo-free bypass after about 1 s and rechecks periodically. While an echo estimate is unready, barge detection is blocked rather than risking a self-trigger. `BargeInDetector` uses a base threshold of 60, a 240 ms sustained-voice requirement (D82) and the adaptive VAD threshold; on a trigger `run_voice` cancels the provider, synthesis and playback, asks `Conversation` to retain only fully confirmed played phrases, and starts a new question from 250 ms of pre-roll plus buffered echo-controlled frames. A playback-confirmed ledger replaces the old phrase callback. `tools/duplex_check.py --live` measures the same path on explicit devices. S9 adds `TurnTiming`/`LATENCY` milestones in `metrics.py` and stage fields in `voice.py`, `streaming.py`, `output.py` and `cli.py`, separating playback scheduling, stream setup and device delay; `tools/latency_bench.py` runs offline pipeline, resource, protocol and tuning checks, and `tools/latency_live.py --live` runs the consented one-turn live check. Live results and their limits are recorded in [BENCHMARKS](BENCHMARKS.md) and decisions D71–D83.

## Conversation loop

| State | Event | Transition and effect |
| --- | --- | --- |
| STARTING | Dependencies ready | IDLE. No conversation request on startup. |
| IDLE | Confirmed wake | Decide whether speech continues with a short configurable gap, initially 350 ms for testing. Never wait for a full greeting before accepting speech. |
| WAKE | Speech continues | LISTENING. Keep the suffix. Send one question after endpoint detection. |
| WAKE | Name only | REQUESTING. Ask for a brief fresh greeting. |
| LISTENING | Complete utterance | End locally on an exit phrase, otherwise REQUESTING with active context. |
| REQUESTING | First speakable phrase | SPEAKING while subsequent text streams. Group tokens by sensible boundaries, preserve punctuation, avoid speaking partial numbers. |
| REQUESTING or SPEAKING | Genuine user speech | Invalidate turn, cancel stream and synthesis, flush queued output, retain played words only, transition to LISTENING with buffered speech. |
| SPEAKING | Stream ended and playback drained | LISTENING. Start 20 s idle timer after last sound. Pause countdown on speech onset. |
| Any active state | Escape, exit phrase or idle expiry | Cancel and clear history, audio, timers and outstanding work. Return to IDLE. |
| Any state | Failure or Ctrl+C | Recover to safe idle with local status or release resources and exit on shutdown. |

Use one owner for state transitions. Tag every event with a session and turn ID. Ignore stale deltas, timers and audio even if underlying operations finish after cancellation. Keep a playback ledger at phrase boundaries. Record only confirmed played text in history. Carry user turns within the current session, discard oldest complete pairs only if needed to bound provider input, and disclose truncation in the terminal.

## Configuration shape

```yaml
provider: chatgpt
chatgpt:
  model: gpt-6-luna
speech:
  language: ru
  wake_word: "Джарвис"
  recognizer: vosk
  voice: ru_RU-denis-medium
  continuation_gap_ms: 350
conversation:
  idle_seconds: 20
  persona_file: persona.ru.txt
  debug_transcripts: false
terminal:
  show_dialogue: true
```

The loader validates JSON-compatible YAML. `config.example.yaml` selects the offline fake. Machine-specific overrides and credentials stay outside Git. Terminal scrollback may retain dialogue. Set `terminal.show_dialogue: false` to hide it and leave `conversation.debug_transcripts: false` unless local troubleshooting requires text-only logging.

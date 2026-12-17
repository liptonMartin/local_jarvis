# MVP contract

Run from a Windows terminal. After a single startup and any first-time authorization, wait locally for the Russian wake word. Use the built-in mic and speakers, including at up to two metres with moderate background noise. Live acceptance covers the owner’s voice (D98). The wake word does not authenticate a speaker.

## Acceptance scenarios

| ID | Action | Required observation |
| --- | --- | --- |
| M1 | Start, wait, speak unrelated Russian, then say “Джарвис” alone. | Terminal shows readiness. No pre-wake conversation traffic. One fresh short spoken Russian greeting from the configured text provider (official ChatGPT plan usage in the MVP). No prerecorded greeting. |
| M2 | Say “Джарвис, почему небо голубое?” without a pause. | Answer the question once. Keep the first word after the name. No separate greeting. |
| M3 | Say “Запомни число 37”, then “Какое число я назвал?” | Continue without a wake word and answer 37. Keep context in RAM while active. |
| M4 | During a long answer say “Стоп, давай короче”. | Stop playback, handle the new request, ignore late audio and retain only the heard part of the interrupted reply. Speaker output alone must never start a turn. |
| M5 | Say “Всё, спасибо”, “Пока” or “Джарвис, отбой” as a standalone utterance. Also try Escape in the focused terminal and 20 s of silence after playback. | Each ends the session independently. Cancel work, clear conversation and resume local listening. Do not end on quoted words within a question. A new wake starts fresh. |
| M6 | Simulate offline, timeout, invalid key, insufficient balance, denied mic and missing output. | Explain the issue locally in Russian when sound works, show actionable terminal status, recover safely. No retry loop, purchase or paid switch. After connectivity returns, a new wake works without restarting. |
| M7 | Watch the terminal, inspect transport, files and shutdown during use. | Show states, dialogue, latency, RAM and sanitized errors. No saved conversation or recordings by default; optional local debug transcripts stay in the ignored `.jarvis-local/dialogue/` folder and never in Git; no audio uploaded. Ctrl+C closes devices and sessions cleanly. |
| M8 | Try a normal multi-turn conversation with the owner. | Male Russian voice, informal “ты”, calm, confident, concise, occasional appropriate humour. No owner identification. Personality editable independently. |

## Targets and evidence

| Metric | Initial goal | How to measure |
| --- | --- | --- |
| Wake to spoken greeting | ≤1,000 ms | Last acoustic sample of the name to first audible speech, including endpoint wait, network and playback. Keep slow results. |
| Idle RAM / active RAM | ≤500 MB / ≤1,000 MB | Sum working sets for app and its helpers, report steady idle and active peak. Record shared pages caveat. |
| Idle CPU | ≤3% | Average app process tree CPU as a share of total logical CPU capacity over 60 s after warmup. |
| Additional spend | Only the included ChatGPT plan allowance | Use Jarvis's own OAuth grant. Confirm paid credits are disabled or unavailable and the balance is zero. Record usage per live turn. Stop on limit or authorization errors with no paid fallback or provider switch. |

Use monotonic timestamps. Mark device-render estimates separately from acoustic measurements. Calibrate with an in-memory known test signal or a supervised stopwatch estimate with stated uncertainty. Log cold and warm results separately. Report count, median, p95, maximum, failures and measurement method. Separate wake detection time from true end-to-end latency.

**Proposed test protocol.** Use repeatable local fixtures first. Test both wake patterns five times each in quiet and with moderate background sound at desk distance and at two metres. Count misses, wrong greetings and clipped questions. Include ten minutes of unrelated audio for false wakes and five speaker interruptions. Record noise source, distance, volume and device without saving private speech. Use a fake text provider for repetitions. Use a small intentional live sample for true latency and context. Report the real sample size and avoid inferring reliability from a few calls.

**Release rule.** Verify M1–M8 on the laptop and publish a sanitized result for each. An untested case stays open. A personal release with a known exception requires explicit owner acceptance and a decision entry that preserves the measured result. Resource and speed misses need explicit reporting and an optimization task. Privacy, the owner-approved cost policy and dialogue requirements outside an explicitly approved exception remain mandatory. The exceptions for personal release `v0.2.0` are recorded in D117.

Music, GUI, autostart, persistent memory, local LLMs and prerecorded greeting fallback stay outside this release.

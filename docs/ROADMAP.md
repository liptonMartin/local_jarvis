# Delivery order

See [TASKS](TASKS.md) for work and [CHATS](CHATS.md) for the owner's next prompt. S1–S10 are MVP work; S0 is historical ChatGPT plan history. S11 starts a separate release.

| Chat | Stage | Dependency | Result the owner can verify |
| --- | --- | --- | --- |
| A | S0 | existing grant | Jarvis OAuth foundation, reused by the approved ChatGPT plan path (D87) |
| B | S1 | Independent of S0 | Measured local voice stack and memory baseline |
| C | S2 | S1 findings, S0 interface or fake | Reproducible terminal startup and offline tests |
| D | S3–S5 | S2 | Detect the wake, speak a test phrase and capture a question locally |
| E | S6–S7 | S5 and authorized ChatGPT plan usage | Real greeting and multi-turn Russian chat |
| F | S8 | S7 | Interrupt speech through built-in speakers without self-triggering |
| G | S9–S10 | S8 | Performance report, acceptance evidence and release verdict |
| H | S11 | Accepted MVP and explicit start of next release | One verified Yandex Music action |
| I | S12 | Offline S10.3 results and an owner-consented live trial | Evidence for replacing Vosk or retaining it |
| J | S13 | Accepted MVP, S11 and owner request | One verified local action through an agent or MCP route |

S0 supplies the existing OAuth grant. The active provider gate is ChatGPT plan usage without paid credits. The fake provider allows offline work. A fake dialogue cannot certify the MVP.

## Release workflow

The personal-use release `v0.2.0` is the initial stable `main` baseline (D116–D117). Use a `codex/` feature branch for each change and review it through a PR targeting `main`. Verify the release checklist and offline suite before merging. Use owner-consented laptop tests for changes that affect microphone, playback or player control. See [acceptance status and measurements](ACCEPTANCE.md).

## Next release


1. Qualify the installed Yandex Music desktop client using documented addressable playback. Check paused, playing, closed and signed-out states and a competing media session. Verify both resumable cold state and the context with nothing to resume.
2. If the qualification passes, send one typed music action from the explicit wake command phrases to a separate local executor. The executor owns the player and verifies playback. When the app is already playing, leave the playback alone. Speak on failure.
3. Verify repeat handling, absent or ambiguous sessions, loss of streaming connectivity, and accidental or quoted commands. Leave the first release open if closed-app playback or My Wave cannot be started as required. UI Automation falls outside the approved playback path.
4. Keep S12 speech qualification separate. Design remote action transport and optional Codex routing after local music works.

The playback gate remains open after the documented-interface review (D125). Resume qualification when a documented Windows playback path covers both cold resume and My Wave.

[Requirements, sources and qualification plan](MUSIC_RESEARCH.md)

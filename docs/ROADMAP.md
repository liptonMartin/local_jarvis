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


1. Qualify the addressed Yandex Music operations for warm resume, cold My Wave, the Liked playlist and Next. Check paused, playing, closed and signed-out states and a competing media session.
2. Send typed default playback, Liked playback and Next actions from complete wake command phrases to a separate local executor after qualification. The executor owns the player and verifies playback. Speak on failure.
3. Verify repeat handling, absent or ambiguous sessions, loss of streaming connectivity, and accidental or quoted commands. Use UI Automation for Liked and cold My Wave on the qualified build (D135, D149).
4. Keep S12 speech qualification separate. Design remote action transport and optional Codex routing after local music works.

D124 verified warm resume. D129 sets the updated scope. D131 verifies audible addressed Next and competing-player isolation. D137 verifies audible Liked playback. The executor and voice routing are implemented in D141–D142. D149 replaces cold URI startup with the verified My Wave page control. D150 closes S11 after a successful executor run from the closed client through My Wave, Liked and final pause. The signed-in client was already prepared. Sign-in and network-loss trials were outside the closing run.

[Requirements, sources and qualification plan](MUSIC_RESEARCH.md)

## Second release · local acknowledgements and music

S11 provides the qualified Windows music executor (D150). The owner confirmed the interaction and host scope in D153. The exact greeting pool is under review in D154.

- Keep Vosk as the standard recognizer, GigaAM-v4 in the comparison path and Piper for speech output. Keep the current Windows laptop as the music target.
- For isolated «Джарвис», play one locally prepared Piper reply from the owner-approved pool. Randomize the choice and avoid consecutive repeats. Measure name-end-to-audible onset against a 1 s target. For an attached question, preserve the continuation and use the existing dialogue path with one answer and zero greeting.
- Route complete music commands locally after an attached wake or in the listening turn opened by an isolated wake. Recognize common aliases and polite variants. Quoted, negated, ambiguous and named-song requests must cause no playback action.
- Keep active playback or resume a paused item for «включи музыку» and «включи песню». Start My Wave when no item can be resumed. Explicit My Wave, resume, Liked and Next select separate actions. Verify that explicit My Wave replaces a different active selection.
- Start a local acknowledgement before dispatch and measure command-end-to-audible onset against a 1 s target. Verify the addressed playback separately and speak briefly if the result cannot be confirmed. Check the local routes with a fake provider before owner-consented audio verification. Keep remote transport deferred.

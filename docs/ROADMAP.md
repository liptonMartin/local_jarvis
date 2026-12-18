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

The personal-use release `v0.2.0` is the initial stable `main` baseline (D116–D117). Use a `codex/` feature branch for each change and review it through a PR targeting `main`. Codex runs offline checks independently. Use a focused smoke check and targeted regression tests for changed behavior and the main release scenarios. Run broader checks when the change spans shared components, a concrete risk warrants them or an applicable exit criterion requires them. Reuse verified evidence for unchanged behavior. Keep pending live criteria open until owner evidence arrives. The owner runs the required laptop checks with a local session log (D164). See [acceptance status and measurements](ACCEPTANCE.md).

## Next release


1. Qualify the addressed Yandex Music operations for warm resume, cold My Wave, the Liked playlist and Next. Check paused, playing, closed and signed-out states and a competing media session.
2. Send typed default playback, Liked playback and Next actions from complete wake command phrases to a separate local executor after qualification. The executor owns the player and verifies playback. Speak on failure.
3. Verify repeat handling, absent or ambiguous sessions, loss of streaming connectivity, and accidental or quoted commands. Use UI Automation for Liked and cold My Wave on the qualified build (D135, D149).
4. Keep S12 speech qualification separate. Design remote action transport and optional Codex routing after local music works.

D124 verified warm resume. D129 sets the updated scope. D131 verifies audible addressed Next and competing-player isolation. D137 verifies audible Liked playback. The executor and voice routing are implemented in D141–D142. D149 replaces cold URI startup with the verified My Wave page control. D150 closes S11 after a successful executor run from the closed client through My Wave, Liked and final pause. The signed-in client was already prepared. Sign-in and network-loss trials were outside the closing run.

[Requirements, sources and qualification plan](MUSIC_RESEARCH.md)

## Second release · local acknowledgements and music

S11 provides the qualified Windows music executor (D150). The owner confirmed the interaction and host scope in D153. The owner approved the greeting pool in D155.

- Keep Vosk as the standard recognizer, GigaAM-v4 in the comparison path and Piper for speech output. Keep the current Windows laptop as the music target.
- For isolated «Джарвис», play one locally prepared Piper reply from the owner-approved pool. Randomize the choice and avoid consecutive repeats. Measure name-end-to-audible onset against a 1 s target. For an attached question, preserve the continuation and use the existing dialogue path with one answer and zero greeting.
- Route complete music commands locally after an attached wake or in the listening turn opened by an isolated wake. Recognize common aliases and polite variants. Quoted, negated, ambiguous and named-song requests must cause no playback action.
- Keep active playback or resume a paused item for «включи музыку» and «включи песню». Start My Wave when no item can be resumed. Explicit My Wave, resume, Liked and Next select separate actions. Verify that explicit My Wave replaces a different active selection.
- Start a local acknowledgement before dispatch and measure command-end-to-audible onset against a 1 s target. Verify the addressed playback separately and speak briefly if the result cannot be confirmed. Check the local routes with a fake provider before owner-consented audio verification. Keep remote transport deferred.

### Approved wake replies

1. «Опять работа?»
2. «Да, босс»
3. «Да, сэр»
4. «Слушаю, босс»
5. «Что нужно, босс?»
6. «На связи, босс»
7. «Слушаю, сэр»
8. «Что на этот раз, сэр?»

### Second-release acceptance

| Scenario | Required evidence |
| --- | --- |
| Isolated wake | One approved Piper reply, zero ChatGPT requests, and a listening turn after the reply. Offline verify selection from all eight phrases and no adjacent repeat. In a consented live run measure the end of «Джарвис» to first audible output against the 1 s target. |
| Attached question | Say «Джарвис, почему небо голубое?» continuously. Preserve the opening word of the question, make one dialogue request and play one answer without an isolated-wake reply. Verify routing offline before any authorized plan-only live request. |
| Attached and follow-up music | Exercise «Джарвис, включи музыку» and «Джарвис» followed by «включи музыку» after the reply. Each complete command starts one local acknowledgement before one targeted dispatch, with zero provider requests. Verify aliases such as «включи песню» and «включи, пожалуйста, музыку». Measure command-end to first audible acknowledgement against the 1 s target. Measure confirmed playback separately. |
| Playback behavior | On the same Windows laptop, verify generic keep, warm resume and cold My Wave. Verify explicit My Wave from another selection, explicit resume, Liked, Next and pause. Confirm pause changes only the target session and a repeated pause has no transport side effect. Confirm that a competing player keeps its state and that Next advances once. |
| Failure and negative cases | Verify zero playback dispatch for quoted, negated, ambiguous and named-song inputs. When the intended player or playback cannot be confirmed, provide a brief local failure reply without retries that could apply the command twice. |
| Voice behavior and delivery | Preserve Vosk default, the GigaAM comparison path, Piper, and existing voice tests. Verify offline first and hand live checks to the owner under D164. Any Codex-initiated device use requires D45 consent. Report target misses and unverified cases before the release verdict. |

### Second-release candidate limitations

- Explicit My Wave can resume the verified current My Wave queue or start it from cold. Switching from Liked or another current queue stays open. Report failure without invoking the generic Play/Pause control for that switch (D158).
- The normal launcher and real player passed the two-turn case. The owner heard music, with a 441.0 ms greeting, 811.5 ms acknowledgement and 1,698.6 ms executor confirmation after dispatch (D163). D165 confirms attached default routing and acknowledgement at 891.2 ms. That initial attached command returned unavailable. D187 later confirmed attached default playback in 5,129.1 ms with a 998.8 ms acknowledgement. The exact attached question remains open.

- D187 confirms owner-heard voice pause and two Paused results at 558.6 and 569.8 ms. Cold playback confirmation still exceeded the 20 s deadline in the elevated run. Liked passed in D186 and timed out in D187. Pause isolation with a competing player remains open.
D188 raises the Default, Wave and Liked request budget to 30 s. Cold startup and Liked require an owner-run confirmation with the new budget.

- D189 reproduced a standard-user client exit before Play. Elevated PowerShell is a temporary owner-run acceptance workaround. Standard-user cold startup still fails.

**D190 verdict.** Accepted for personal use with exceptions. Retain the acceptance matrix and its open cases. See D190 for the final session evidence.

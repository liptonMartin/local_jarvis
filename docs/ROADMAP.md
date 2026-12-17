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

## Proposed release workflow

Keep the accepted personal-use build on `main` and mark its exact commit with a version tag. Use a `codex/` feature branch for each change and review it through a PR targeting `main`. Verify the release checklist and offline suite before merging. Use owner-consented laptop tests for changes that affect microphone, playback or player control. See [acceptance status and measurements](ACCEPTANCE.md).

## Next release

1. Test the installed Yandex Music client in paused, playing, closed and signed-out states. Check whether Windows media sessions can reliably target it while a browser is playing. Prefer a supported application-specific control path. Record actual evidence before choosing.
2. Add one narrow intent for “Джарвис, включи музыку” with explicit action and result types. Handle it locally if unambiguous. Never execute model-produced shell strings.
3. Resume only the intended player. Do nothing if already playing. Verify playback state before announcing success. If the player cannot be identified or controlled, explain why. Avoid global play/pause that might affect another app.
4. Check competing media sessions, repeated requests, missing application, network loss and accidental activations. Keep transcript privacy and existing voice tests intact.
5. Future design topics include pause, volume, launch, tray, startup, permissions and optional memory. No scope expansion during MVP acceptance.
6. Use the S10.3 speech comparison before choosing a replacement in S12. Agent or MCP routing in S13 waits for an accepted MVP and an owner request.

# Current handoff · 2026-12-18

**Release.** Second-release candidate in the existing `codex/yandex-music` worktree. The `v0.2.0` daily-use baseline is separate.

**Evidence.** Two-turn resume is live-verified (D163). Attached default routing and acknowledgement at 891.2 ms are verified, but attached playback is open (D165). On a closed client, the current adapter launches Yandex Music and the process exits after 181 ms with STATUS_BREAKPOINT. No window or session follows (D174). A current direct executor run also failed. The historical executor returned unavailable, while manual Start-Process with the same flags opened a window that the owner closed (D170–D172).

**Current checkpoint.** D175 prepares a window-only comparison of terminal versus filtered environment and inherited versus redirected streams. It reuses the adapter preflight and launch and reports status, elapsed time and any observed exit code. No UI playback control is invoked. CLI help and 11 focused executor tests passed offline, including mocked success and early process exit.

**Next.** Owner runs the four controls in a regular PowerShell, closing the client normally between successful cases. Cold playback, attached question, voice Liked and Next, and the explicit cross-queue Wave case remain open. Stay in Chat H, Codex Harness, 6.2 Sol at Medium if available. [Acceptance](ROADMAP.md#second-release-acceptance) · [Chat H](CHATS.md#chat-h--second-release-verification)

```text
Запустил проверки D175. Вот строки JSON для terminal console, filtered console, terminal piped и filtered piped: […]. Определи, какое условие связано с выходом 0x80000003, и продолжи исправление.
```
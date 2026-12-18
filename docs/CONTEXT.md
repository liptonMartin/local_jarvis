# Current handoff · 2026-12-18

**Release.** Second-release candidate in the existing `codex/yandex-music` worktree. The `v0.2.0` daily-use baseline is separate.

**Evidence.** Two-turn resume is live-verified (D163). Attached default routing and acknowledgement at 891.2 ms are verified, but attached playback is open (D165). On a closed client, the current adapter launches Yandex Music and the process exits after 181 ms with STATUS_BREAKPOINT. No window or session follows (D174). A current direct executor run also failed. The historical executor returned unavailable, while manual Start-Process with the same flags opened a window that the owner closed (D170–D172).

**Current checkpoint.** D178 confirmed the direct executor exit at 197 ms with 0x80000003. D179 found that the client main.log last changed at 11:54:40, during the successful manual run. Earlier control results confirmed first window observation only. The new tool compares a three-second stable window in the original control and the executor preflight, with no UI Automation or playback. CLI help and 11 focused tests passed.

**Next.** Owner runs the two filtered/piped window-only controls from the same terminal, closing the client fully in between. Compare initial window time, sustained window and exit code. Cold playback and second-release acceptance remain open. Stay in Chat H, Codex Harness, 6.2 Sol at Medium if available.

```text
Сделал две проверки D179 без Play. Вот JSON для probe и executor: […]. Сравни, появляется ли окно и держится ли оно три секунды. Продолжи диагностику по результату.
```
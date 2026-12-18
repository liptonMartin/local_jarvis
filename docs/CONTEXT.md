# Current handoff · 2026-12-18

**Release.** Second-release candidate in the existing `codex/yandex-music` worktree. The `v0.2.0` daily-use baseline is separate.

**Evidence.** Two-turn resume is live-verified (D163). Attached default routing and acknowledgement at 891.2 ms are verified, but attached playback is open (D165). On a closed client, the current adapter launches Yandex Music and the process exits after 181 ms with STATUS_BREAKPOINT. No window or session follows (D174). A current direct executor run also failed. The historical executor returned unavailable, while manual Start-Process with the same flags opened a window that the owner closed (D170–D172).

**Current checkpoint.** D183 reproduces 0x80000003 in Yandex Music.exe on direct native startup. Added module-relative address capture and verified it on a synthetic exception in KernelBase.dll. The exact exception instruction is pending an owner-run RVA capture.

**Next.** Owner runs the updated native probe once. Use the reported RVA to examine the installed image offline. Cold playback remains open. Stay in Chat H, Codex Harness, 6.2 Sol at Medium if available.

```text
Запустил нативную проверку D183. Вот JSON с полем rva: […]. Проверь инструкцию по этому смещению в установленном файле.
```
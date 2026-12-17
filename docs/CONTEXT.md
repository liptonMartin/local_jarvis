
# Current handoff · 2026-12-17

**Release.** The personal-use MVP `v0.2.0` at `f0e2bc8` remains the daily-use baseline on `main`. Its last release verification passed 139 offline tests. M5 voice exit during playback, S3 synthetic isolated recall and the 3.74 s greeting against a 1 s target remain the accepted exceptions. [Acceptance](ACCEPTANCE.md)

**S11 gate remains open (D123).** Tested the installed Yandex Music `5.132.0.r22696840` on the attached `codex/yandex-music` checkout. Windows PowerShell 5.1 opened the exact Shell entry and matched its GSMTC session to `ru.yandex.desktop.music`. The first closed-client trial returned true from addressable Play at 3.384 s, then the session disappeared without Playing or audible sound. The second cold trial stayed Closed with Play disabled through 15.154 s. The competing session retained its state in both trials. No microphone, inference or runtime implementation. [Trial details](MUSIC_RESEARCH.md#cold-launch-trials--2026-12-17)

**Next.** Stay in Chat H on Codex Harness, 6.2 Sol at Medium, if the owner wants to investigate further. The next empirical check is a known paused item as a warm control and then a normal exit and reopen. Cold playback and My Wave remain required. Get fresh consent before any sound. [Chat H prompt](CHATS.md#chat-h)

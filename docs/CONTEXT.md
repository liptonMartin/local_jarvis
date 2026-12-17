# Current handoff · 2026-12-17

**Release.** Daily-use `main` remains at the accepted personal MVP `v0.2.0` (`f0e2bc8`). Its last release verification passed 139 offline tests. M5 voice exit during playback, S3 synthetic isolated recall and the 3.74 s greeting against a 1 s target remain accepted exceptions. [Acceptance](ACCEPTANCE.md)

**S11 remains open (D123–D124).** On the attached `codex/yandex-music` checkout, the owner prepared a paused item in Yandex Music. Windows PowerShell 5.1 targeted `ru.yandex.desktop.music`: warm Play returned true in 13 ms, reached Playing by 105 ms and the owner heard the same item. Normal close removed the processes and session. Reopen exposed a transient eligible session. The immediate Play repeat reached Playing by 95 ms but the media metadata differed, the session disappeared and the owner heard silence. The other media session retained its status. No microphone, inference or runtime changes. [Evidence](MUSIC_RESEARCH.md#paused-track-control-and-reopen--2026-12-17)

**Next.** Continue Chat H on Codex Harness, 6.2 Sol at Medium, if there is a documented Yandex playback interface to qualify for cold resume and My Wave. Do not close S11 on the warm result alone. Obtain fresh consent for any audible check. [Chat H prompt](CHATS.md#chat-h)

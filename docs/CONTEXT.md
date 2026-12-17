# Current handoff · 2026-12-17

**Release.** Daily-use `main` and `v0.2.0` point to `f0e2bc8`. Its last release verification passed 139 offline tests. The accepted exceptions remain M5 voice exit during playback, S3 synthetic isolated recall and the 3.74 s greeting against a 1 s target. [Acceptance](ACCEPTANCE.md)

**S11 open (D124–D126).** Addressed Windows Play resumed a prepared item in an open client. After full close and reopen the target briefly reported Playing without audible playback. Current Yandex sources did not identify external Windows operations for cold resume and My Wave without a resumable item. The unqualified community `play-vibe` route was not invoked. [Follow-up evidence](MUSIC_RESEARCH.md#follow-up-on-current-windows-documentation--2026-12-17)

**Verified.** A read-only registry lookup and executable version read exited 0 and confirmed the D124 build, `5.132.0.r22696840`. `git diff --check` passed. No playback, microphone or runtime tests ran in this checkpoint.

**Next.** Continue Chat H on Codex Harness, 6.2 Sol at Medium effort, when an official page or written vendor confirmation identifies the Windows operations for the two remaining cases. Obtain fresh consent before live qualification. [Chat H prompt](CHATS.md#chat-h)

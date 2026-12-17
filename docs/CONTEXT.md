# Current handoff · 2026-12-17

**Release.** Daily-use `main` remains at the accepted personal MVP `v0.2.0` (`f0e2bc8`). Its last release verification passed 139 offline tests. M5 voice exit during playback, S3 synthetic isolated recall and the 3.74 s greeting against a 1 s target remain accepted exceptions. [Acceptance](ACCEPTANCE.md)

**S11 open (D124–D125).** Addressed Windows Play resumed the prepared item in an open client. After a full close and reopen it briefly reported Playing but the owner heard silence. Official Windows and Yandex sources did not identify a programmable path for both cold resume and My Wave without a resumable item. A direct registry read confirmed the `yandexmusic` URI scheme and a matching handler. The desktop `play-vibe` route was found in a community report and was not invoked. No new audio or runtime tests. [Evidence](MUSIC_RESEARCH.md#public-interface-review--2026-12-17)

**Verified.** Direct registry read exited 0. `git diff --check` passed for this documentation checkpoint. The checkout is attached on `codex/yandex-music`.

**Next.** Continue Chat H on Codex Harness, 6.2 Sol at Medium effort, when a documented desktop playback path is available. Qualify both scenarios with fresh consent before wiring the two phrases. [Chat H prompt](CHATS.md#chat-h)

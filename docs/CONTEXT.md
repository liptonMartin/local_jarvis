# Current handoff · 2026-12-17

**Release.** Daily-use `main` and the `v0.2.0` tag resolve to commit `f0e2bc8`. The baseline passed 139 offline tests. [Acceptance](ACCEPTANCE.md)

**S11 open (D128–D130).** D124 verified warm resume. D128 verified audible My Wave from full close on Realtek. Main-process IPC send was at 1.459 s and sustained GSMTC Playing began at 7.873 s. D129 replaces cold same-track resume with My Wave and requires explicit Liked playback. Corrected addressed Next accepted one command and showed different Playing metadata after 455 ms. The owner did not observe the audible transition. [Evidence](MUSIC_RESEARCH.md#cold-my-wave-updated-scope-and-addressed-next--2026-12-17)

**Verified.** The ASAR inspection and three consented Windows PowerShell 5.1 probes exited 0. Each probe reported one competing session with the same playback state after the test. The initial Next probe sent no command owing to the wrong capability property, corrected to `IsNextEnabled` in the repeat. No microphone or inference. No runtime changes.

**Next.** Stay in Chat H on Codex Harness, 6.2 Sol at Medium effort. Find a supported addressed operation to start the Liked playlist, qualify the installed My Wave URI for production use, and obtain fresh approval before confirming audible Next. [Chat H prompt](CHATS.md#chat-h)

```text
Продолжи S11 в worktree codex/yandex-music по D128–D130. «Включи музыку» продолжает паузу в открытом клиенте и запускает «Мою волну» из закрытого. «Включи избранное» запускает плейлист «Мне нравится» вместо текущей очереди. «Следующий» и «переключи» отправляют один адресный Next. Найди поддерживаемый запуск избранного и проверь переход Next на слух с новым согласием. Сохрани main для ежедневного запуска.
```

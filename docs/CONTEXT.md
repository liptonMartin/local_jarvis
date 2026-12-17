# Current handoff · 2026-12-17

**Release.** Daily-use `main` and the `v0.2.0` tag resolve to `f0e2bc8`. The release baseline passed 139 offline tests. [Acceptance](ACCEPTANCE.md)

**S11 open (D129–D133).** D124 verified warm resume of the same item. D128 verified audible cold My Wave on build 5.132.0.r22696840. D129 requires active playback to continue and the explicit Liked action to start that playlist in place of the current queue. D131 verifies one addressed Next and the owner heard the transition. [Evidence](MUSIC_RESEARCH.md#audible-next-and-liked-playlist-interface-review--2026-12-17)

**Verified.** The Windows PowerShell 5.1 probe (exact target, one `TrySkipNextAsync`) exited 0 with a different Playing item at 951 ms and one competing session retaining its state. Read-only ASAR inspection exited 0 and found playlist navigation and separate playback controls, with no addressed Liked playback route identified. No microphone, inference or runtime changes.

**Next.** Stay in Chat H on Codex Harness, 6.2 Sol at Medium effort. Find and qualify a supported operation to start Liked in the desktop client. Confirm the cold My Wave production interface, then wire the executor. Obtain fresh consent before any further sound or microphone test. [Chat H prompt](CHATS.md#chat-h)

```text
Продолжи S11 в worktree codex/yandex-music по docs/CONTEXT.md и D129–D133. Найди подтверждённый адресный способ запустить «Мне нравится» вместо текущей очереди в Windows-клиенте и квалифицируй интерфейс «Моей волны» для работы в Jarvis. Next уже подтверждён на слух. Согласуй условия перед любым новым тестом со звуком или микрофоном. Подключи исполнитель после квалификации. Сохрани main на f0e2bc8.
```

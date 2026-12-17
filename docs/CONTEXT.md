# Current handoff · 2026-12-17

**Release.** Daily-use `main` and the `v0.2.0` tag resolve to `f0e2bc8`. The release baseline passed 139 offline tests. [Acceptance](ACCEPTANCE.md)

**S11 open (D140–D144).** The separate broker and Windows voice routing are implemented in `codex/yandex-music`. The mirror of the checkout passed 148 offline tests. The packaged PowerShell `-Inspect` verified the exact handler and build and synthetic selection checks rejected foreign-only and ambiguous sessions. Consented Realtek trials verified cold My Wave, active keep, Next, warm Liked after a restart with both flags, and warm same-track resume. [Evidence](MUSIC_RESEARCH.md#executor-verification--2026-12-17)

**Next unchecked task.** Collection stayed unresponsive after the cold URI, including on a manual click. The owner observed a sign-in label alongside their accessible profile and handles any further profile checks. Resolve the post-cold navigation and complete the S11 exit. Continue here on Codex Harness, 6.2 Sol at Medium effort. Obtain fresh consent for sound or microphone use. [Chat H prompt](CHATS.md#chat-h)

```text
Продолжи S11 в привязанном worktree codex/yandex-music. Прочитай docs/CONTEXT.md и D140–D144. Исполнитель подключён. Проверь, почему после холодного URI «Моя волна» и Next работают, а «Коллекция» иногда перестаёт открываться. Проверку интерфейса профиля делает только владелец по запросу. Повтори переход «Моя волна → Мне нравится» только после нового согласия на звук. Холодный URI действует только для 5.132.0.r22696840. Сохрани main на f0e2bc8, остановись при остатке 7% лимита.
```

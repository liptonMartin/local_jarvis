# Current handoff · 2026-12-17

**Release.** Daily-use `main` and the `v0.2.0` tag resolve to `f0e2bc8`. The release baseline passed 139 offline tests. [Acceptance](ACCEPTANCE.md)

**S11 open (D140–D148).** The linked worktree contains the separate executor and Windows voice wiring. Cold URI playback, active keep, Next, warm Liked and same-track resume were verified in the recorded trials. The URI can leave Collection unresponsive. The My Wave button preserved navigation after a normal launch and was confirmed at 5.369 s in a prepared window, then timed out at 20.248 s through the cold broker. The delivered executor retains the exact-build URI. [Evidence](MUSIC_RESEARCH.md#my-wave-button-qualification--2026-12-17)

**Next unchecked task.** Resolve Liked navigation after cold My Wave or qualify a reliable replacement for URI startup. Profile observations are owner-operated. The packaged handler check and 148 offline tests passed. Open a new Chat H on Codex Harness, 6.2 Sol at Medium effort. D148 records the test scope supplied in the next prompt. [Chat H prompt](CHATS.md#chat-h)

```text
Продолжи S11 в существующем worktree codex/yandex-music. Начни с docs/CONTEXT.md и D145–D148. Сохрани main на f0e2bc8.

Цель одна. Доведи до успешного сквозного прогона на реальном Windows-клиенте через готовый исполнитель: полностью закрытая Яндекс Музыка → холодный запуск и подтверждённое воспроизведение «Моей волны» → из того же клиента запуск «Мне нравится» с подтверждённой сменой плейлиста → пауза. Закрой относящиеся к этому сценарию ветки исполнения и отметь S11 после прохождения его критериев. Next, остальные функции и новые этапы сейчас не трогай.

Я явно разрешаю запуск, штатное закрытие и перезапуск Яндекс Музыки, а также звук на Realtek для этого сценария. Тестируй самостоятельно и не запрашивай повторного согласия на эти проверки. Микрофон, TTS и ChatGPT для тестов не используй. Профиль и вход не открывай. Сначала проверяй диагностику без звука, а уже подтверждённые шаги отдельно не гоняй. Новый живой прогон делай только для оставшейся гипотезы или финальной проверки после исправления.

Основная модель — 6.2 Sol, Medium. Для небольших независимых задач используй лёгких подагентов на Low: 6.2 Sol для кода, 5.6 Luna для простого чтения и сверки, если доступна. Давай им только нужный контекст. Сквозной тест веди один раз из основного чата, чтобы подагенты не повторяли его и не тратили лимит. Зафиксируй результаты в docs и сделай локальный коммит. Если остаток лимита снизится до 7%, сохрани чекпойнт и остановись.
```

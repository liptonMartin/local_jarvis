# Codex chat guide

Use the project checkout named in the current handoff. Russian prompts are ready for the owner to paste.

**Live and offline checks (D164).** The owner runs all live tests, including real provider calls, voice with a real microphone or speakers, and player playback or control. Codex prepares the exact command, setup, phrases, expected behavior and approximate duration. Use the normal launcher with `-SessionLog` when available. The owner reports what happened in voice chat or text. Codex reads the relevant local session log, checks it against the report, investigates failures offline and records the evidence. For any Codex-initiated microphone or audible sound, announce device, phrases and duration and wait for an explicit yes (D45).

Codex runs offline checks independently. Use a focused smoke check and targeted regression tests for changed behavior and the main release scenarios. Run broader checks when the change spans shared components, a concrete risk warrants them or an applicable exit criterion requires them. Reuse verified evidence for unchanged behavior. Keep pending live criteria open until owner evidence arrives.

## Codex model and context policy

Use the lightest available Codex model and lowest effort that can reliably do the work. Use 6.2 Sol at Low for routine work when available and Medium for integration that needs it. Delegate small, independent tasks to cheaper Low-effort subagents only when doing so saves time or context. Give each just the relevant inputs and verify its result in the main session. Escalate model or effort for a specific blocker.

Read only the current handoff and relevant criteria. Keep related debugging in the current chat and open a new chat at a block boundary. Commit each verified step locally. Publishing requires an explicit request.

Jarvis uses its own official ChatGPT OAuth grant and the owner's included plan allowance (D87). Never reuse development-client credentials or paste a token into chat, documentation or fixtures.

## Chat A

**S0 · grant restored.** The OAuth code under `jarvis_plan` supplies the current ChatGPT provider (D87). The integrated CLI has its own text verification.

## Chat B

**S1 · completed.** Local Vosk + Piper qualification is recorded in [TASKS](TASKS.md) and [BENCHMARKS](BENCHMARKS.md). No re-run is needed. The GigaAM-v4 comparison is recorded under Chat G.

## Chat C

**S2 · completed.** The offline terminal skeleton is recorded in [TASKS](TASKS.md). No re-run is needed.

## Chat D

**S3–S5 · implementation complete; S3 exit still open.** S4 and S5 passed. S10.3 improved the owner's live path: isolated 3/3, continuous 5/5, negative phrases 4/4 twice, with no input gaps, using Vosk n-best alternatives, 500 ms wake finalization and a 1.1 s prefix verifier (D78). Synthetic Piper Denis isolated recall remains 0/3 (S9 protocol 0/20) and continuous synthetic questions are 13/20; the S3 replay-isolated/cross-speaker exit is still open. D88 records the offline GigaAM-v4 comparison and retains Vosk for wake.

## Chat E

**S6–S7.** S6 and S7 exits both passed with owner-confirmed live checks. S6.1–S6.2 and S7.1–S7.3 are implemented and offline-verified. S8 has also passed.

## Chat F

**S8 · completed.** S8 exit passed on 2026-12-15 with built-in Realtek speakers and the Intel mic array after owner consent (D64–D72). Recorded results and limitations: zero speaker-only echo triggers at 30/60/100% speaker volume; human overlap interruption at 60/100%; onset-to-playback-stop 250.9/267.4 ms; integrated M4 interrupted a story after two heard phrases and handled «мне нужно короче». Open limits: S3 wake recall (0/5 in one retry), live heard-context follow-up was misrecognized, a later barge produced EMPTY_UTTERANCE/reset, and moderate noise is not yet live-qualified. S9 has also passed. The temporary volume/diagnostic scripts are under ignored `.jarvis-local/tmp/`.

```text
По AGENTS.md и docs/CONTEXT.md выполни S8. Добейся перебивания голосом на встроенных динамиках без реакции Джарвиса на себя. Проверь отмену запоздалых ответов и контекст услышанной части. Измерь результат. Подготовь живую проверку по D164, я запущу её сам. Запиши решения и дай модель и промпт для продолжения.
```

The current live checks are tracked under Chat G.

## Chat G

**S9–S10 · personal-use release accepted.** S10.3 still has engineering follow-ups. Continue on 6.2 Sol at Medium effort if working on those checks. The [handoff](CONTEXT.md) and [acceptance record](ACCEPTANCE.md) preserve the known exceptions.

```text
Продолжи S10.3 по docs/CONTEXT.md и docs/ACCEPTANCE.md с D115. M4, M2 и Escape подтверждены. Офлайн разбери, почему после остановки звука по «Джарвис, отбой» M5 получила вопрос вместо выхода. Проверь точный выход и контрольные цитаты. Подготовь для меня живую проверку по D164. Сохрани «Джарвис», обе ветки сравнения и D95.
```

## Chat H

**S11 complete.** The final closed-client run through My Wave, Liked and pause passed on the qualified Windows build (D149–D150). The prompt below records the completed scope. Use Chat I for S12 when requested.

```text
Продолжи S11 в существующем worktree codex/yandex-music. Начни с docs/CONTEXT.md и D145–D148. Сохрани main на f0e2bc8.

Цель одна. Доведи до успешного сквозного прогона на реальном Windows-клиенте через готовый исполнитель: полностью закрытая Яндекс Музыка → холодный запуск и подтверждённое воспроизведение «Моей волны» → из того же клиента запуск «Мне нравится» с подтверждённой сменой плейлиста → пауза. Закрой относящиеся к этому сценарию ветки исполнения и отметь S11 после прохождения его критериев. Next, остальные функции и новые этапы сейчас не трогай.

Я явно разрешаю запуск, штатное закрытие и перезапуск Яндекс Музыки, а также звук на Realtek для этого сценария. Тестируй самостоятельно и не запрашивай повторного согласия на эти проверки. Микрофон, TTS и ChatGPT для тестов не используй. Профиль и вход не открывай. Сначала проверяй диагностику без звука, а уже подтверждённые шаги отдельно не гоняй. Новый живой прогон делай только для оставшейся гипотезы или финальной проверки после исправления.

Основная модель — 6.2 Sol, Medium. Для небольших независимых задач используй лёгких подагентов на Low: 6.2 Sol для кода, 5.6 Luna для простого чтения и сверки, если доступна. Давай им только нужный контекст. Сквозной тест веди один раз из основного чата, чтобы подагенты не повторяли его и не тратили лимит. Зафиксируй результаты в docs и сделай локальный коммит. Если остаток лимита снизится до 7%, сохрани чекпойнт и остановись.
```


### Chat H · second-release implementation

Continue in the same chat on Codex Harness, 6.2 Sol at Medium. The design and reply pool are approved in D153 and D155.

```text
Реализуй второй релиз в существующей рабочей копии codex/yandex-music по docs/CONTEXT.md и критериям в docs/ROADMAP.md. Начни с локальных реплик Piper и офлайн-проверок, затем подключи локальные команды к готовому исполнителю Яндекс Музыки. Сохрани «Джарвис», Vosk по умолчанию и сравнение с GigaAM. Согласуй устройство, фразы и длительность до любого теста с микрофоном или звуком.
```

## Chat H · second-release verification

Continue in the existing `codex/yandex-music` worktree from D163. Use 6.2 Sol at Low for the handoff and log review. Use Medium if runtime integration needs it.

```text
Продолжи приёмку второго релиза в существующем worktree codex/yandex-music с D163–D164. Начни с docs/CONTEXT.md и критериев в docs/ROADMAP.md. Проведи только нужные офлайн-проверки. Дай мне точную команду запуска с -SetupRoot, -ConfirmPlanOnly и -SessionLog, условия и ожидаемый результат для двух фраз: «Джарвис, включи музыку» и «Джарвис, почему небо голубое?». Запущу и скажу их сам. После моего голосового отчёта сверь локальный лог, зафиксируй подтверждённое и открытое, обнови чекпойнт и сделай локальный коммит.
```

## Chat I

**S12** Continue model qualification if evidence supports an improvement. The first CPU trial is recorded in S10.3.

```text
MVP принят. Начинай S12 по AGENTS.md, docs/TASKS.md и docs/ROADMAP.md. Проверь GigaAM-v4 на существующих фикстурах и замерах: wake, вопросы, ложные срабатывания, память, CPU и задержка против Vosk. Сначала офлайн, без живого микрофона. Не заменяй Vosk, пока не будет убедительных сравнений. Живую проверку проведу я по твоим инструкциям (D164). Обнови документацию и дай следующий промпт.
```

## Chat J

**S13** Start after S11 and with owner approval, to route local actions through an agent or MCP bridge.

```text
MVP принят. Начинай S13 по AGENTS.md, docs/TASKS.md и docs/ROADMAP.md. Оставь быстрые ответы на текущем провайдере ChatGPT по подписке, а локальные действия вроде музыки направляй через ограниченный вызов агента (например opencode run) или MCP-мост. Не давай инструменты обычному чату и не исполняй строки оболочки, придуманные моделью. Живую проверку проведу я по твоим инструкциям (D164). Проверь результат и обнови документацию.
```

## Resume or escalate

Raise effort for cross-component debugging when a specific blocker warrants it. Record the failing check and its evidence before changing a default.

```text
Прочитай AGENTS.md и docs/CONTEXT.md. Продолжи с первой незавершённой задачи текущего блока по сохранённым результатам. Воспроизведи описанный сбой, если он есть, исправь причину и проверь регрессию. Не повторяй успешные облачные тесты без необходимости. Подготовь живую проверку по D164, я запущу её сам. Обнови файлы и скажи, остаться в чате или открыть новый. Дай модель и готовый промпт.
```

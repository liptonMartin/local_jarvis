# Current handoff · 2026-12-17

**Stage.** MVP **HOLD**, S3 exit and S10.3 open. The current scope is the remaining M2, M4 and M5 checks. [Acceptance](ACCEPTANCE.md) · [Tasks](TASKS.md#s10--accept-or-hold-the-mvp).

- **Closed evidence.** Exact M1 sequence produced one greeting with zero pre-wake traffic. Device onset was 3.742 s, above the target. Live idle CPU/RSS 0.314%/402.7 MB and sampled active RSS peak 547.7 MB. M8 is owner-only under D98.
- **Clean S1 (D102).** All 22 pinned packages installed in `.jarvis-local/s10-s1-clean` using explicitly bootstrapped SRT build tools. `pip check`, `unittest discover -s tests -p 'test_[sv]*.py'` (112 tests), and `compileall` passed. Interrupted build scratch directories remain untracked.
- **Targeted offline diagnosis (D104).** M2 exact synthetic wake/continuation 5/5 across rates/noise and 12/12 with preceding noise. M5 was 3/5 from idle and 1/5 in an active session, with 10/10 negative controls staying questions. Rescaled synthetic interruption fired 4/4 and gave 3/4 exits. Verified 18 `test_voice*.py` tests, 10 `test_s10.py` tests and `compileall -q tools/latency_live.py tests/test_s10.py`.
- **Live checkpoint (D105–D106).** Exact M2 reached the request guard and stopped locally at setup. The corrected retry had signal, zero drops and no wake. M4 retained exact heard history at two metres (452.3 ms to stop), with no shorter reply. The last M4 window had no wake. M5 standalone exit passed. Escape reset between phrases, with no key event in the longer-phrase retry. Voice stopped playback in 379.3 ms and decoded a question, then a separate utterance exited. The retry did not barge. No inference requests were sent. [Measurements](BENCHMARKS.md#targeted-live-attempts).
- **Constraints.** Keep «Джарвис», the active Vosk path, the experimental A/B arms and deferred keyboard task D95. Keep S11 closed. Ask for explicit audio consent before opening a device. Limit fresh paid-plan checks to unverified outcomes.

**Next.** Continue in Codex Harness on 6.2 Sol at Medium effort. Use Low-effort subagents for bounded independent work and commit each coherent, verified step locally (D108–D109). Remaining live evidence is full M2 playback, the two-metre M4 reply and both same-utterance voice exit and direct speaker stop by Escape in M5. Wait for explicit audio consent and the paid-credit confirmation before any M2 request. [Chat G prompt](CHATS.md#chat-g).

```text
Продолжи S10.3 по docs/CONTEXT.md и docs/ACCEPTANCE.md с D107. Чистая установка S1 и отдельное «Джарвис, отбой» подтверждены. Проверь только полный ответ M2, продолжение M4 с двух метров и открытые пункты M5 во время звучащей фразы. Сначала офлайн сузь причину пропуска M2 и ошибки первой команды после перебивания. Перед микрофоном или звуком согласуй условия. Для M2 используй максимум один запрос по подписке после подтверждения платных кредитов и нулевого баланса. Сохрани «Джарвис», обе ветки сравнения и отдельную задачу D95.
```

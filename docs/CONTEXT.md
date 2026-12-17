# Current handoff · 2026-12-17

**Stage.** MVP **HOLD**, S3 and S10.3 exits open. The remaining live check in the current scope is M5 voice exit during playback. [Acceptance](ACCEPTANCE.md) · [Tasks](TASKS.md#s10--accept-or-hold-the-mvp).

- **Closed evidence.** D113 confirms one complete M2 answer with no greeting, one exact request, three phrase drains and 142 reported plan tokens. The owner heard Escape stop an active phrase and the loop reset. M5 standalone exit, the clean S1 install (D102) and owner-only M8 (D98) also passed. [Live measurements](BENCHMARKS.md#four-consented-windows--2026-12-17).
- **Cued live results (D115).** M4 passed at two metres with moderate music, 331.1 ms to stop, one exact retained phrase and a drained, owner-confirmed short reply. The decoder dropped «Стоп» and retained «давай короче». In M5 the owner said the exit command during sound and heard playback stop, measured at 502.2 ms. The first endpoint was a question and the voice-exit reset was absent. Verified both sanitized logs for order and shutdown. No inference was sent. [Live measurements](BENCHMARKS.md#cued-m4-and-m5-windows--2026-12-17).
- **Cue ready (D114).** The local harness prints the command at the target playback start. In-memory Piper render measured 9.85 s for the target phrase, in one buffer. The full offline suite passed 139 tests, and `compileall -q tools/latency_live.py tests/test_s10.py` passed.
- **Verified.** All four sanitized logs passed request-count, drain, stop/reset and shutdown checks. In the split environment, `.venv-s1\Scripts\python.exe -X utf8 -m unittest discover -s tests` passed all 138 offline tests with `PYTHONPATH=src;.;.venv/Lib/site-packages`. `compileall -q src tests tools` passed. [Offline diagnosis](BENCHMARKS.md#residual-offline-diagnosis).
- **Constraints.** Keep «Джарвис», production Vosk, both comparison arms and D95. The exact M1 greeting onset was 3741.8 ms, above target. The current follow-up uses local fixtures. Wait for explicit owner consent before opening audio and keep S11 closed.
- **Release review (D116, proposed).** Baseline `927a62a` passed all 139 offline tests, `compileall -q src tests tools jarvis_plan` and `pip check`. The local `main` was ten commits ahead of its cached remote-tracking ref. The owner wants a stable `main` and feature-branch PRs. Acceptance with the two known M5/S3 limitations requires an explicit decision. [Usage and latency](ACCEPTANCE.md#daily-use-latency-snapshot) · [Release workflow](ROADMAP.md#proposed-release-workflow)

**Next.** Continue here on 6.2 Sol at Medium effort. Diagnose the remaining M5 classification offline before obtaining consent for any local retest. [Chat G prompt](CHATS.md#chat-g).

```text
Продолжи S10.3 по docs/CONTEXT.md и docs/ACCEPTANCE.md с D115. M4, M2 и Escape подтверждены. Офлайн разбери, почему после остановки звука по «Джарвис, отбой» M5 получила вопрос вместо выхода. Проверь точный выход и контрольные цитаты. Согласуй звук и микрофон перед следующим локальным окном. Сохрани «Джарвис», обе ветки сравнения и D95.
```

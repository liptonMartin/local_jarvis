# Current handoff · 2026-12-17

**Release.** The owner accepted the personal-use MVP `v0.2.0` on local `main` (D116–D117). Use feature-branch PRs for changes. [Acceptance](ACCEPTANCE.md) · [Delivery order](ROADMAP.md)

- **Daily use.** Jarvis uses the existing Windows Vosk/Piper path and its own ChatGPT OAuth grant. M2 played a complete answer after one request (142 reported tokens). The reply started 4.51 s after question finalization. M4 passed at two metres with moderate music. Standalone voice exit, idle reset and Escape during playback passed.
- **Accepted exceptions.** M5 voice interruption stopped sound but classified the exit as a question. S3 synthetic isolated qualification is open. The exact M1 greeting took 3.74 s against a 1 s target. Keep S3 and S10.3 open for engineering follow-up. [Known limitations](ACCEPTANCE.md#open-limitations-and-next-work)
- **Verified.** From `.venv-s1` with `PYTHONPATH=src;.;.venv/Lib/site-packages`, `-m unittest discover -s tests` passed 139 tests, `compileall -q src tests tools jarvis_plan` passed and `pip check` found no broken requirements. The fake terminal smoke test shut down with `devices=none provider=fake`.
- **Daily launch (D118).** `tools/start_jarvis.ps1 -ConfirmPlanOnly -SessionLog` is the opt-in logging entry point. Two offline fake runs produced distinct UTF-8 text logs under `.jarvis-local/dialogue/` and a regular run produced none. [Launch instructions](../README.md#daily-voice-launch-with-a-local-log)
- **Constraints.** Keep «Джарвис», both comparison arms and D95. Music is a separate release. Obtain explicit owner consent before any test that opens the microphone or plays audible sound.

**Next.** S11 is the next feature stage when requested. Open Chat H with 6.2 Sol at Medium effort. Create the feature branch on GitHub when requested and keep the release on `main`. [Chat H prompt](CHATS.md#chat-h)

```text
Личный MVP v0.2.0 принят. Начинай S11 по docs/CONTEXT.md и docs/ROADMAP.md. Создай ветку codex/yandex-music на GitHub от стабильного main. Проверь адресное управление Яндекс Музыкой и реализуй «Джарвис, включи музыку». Проверь, что другие плееры продолжают работать как прежде. Перед звуком или микрофоном согласуй условия. После проверки подготовь PR в main.
```

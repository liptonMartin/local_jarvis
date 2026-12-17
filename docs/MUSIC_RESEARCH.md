# S11 music routing feasibility · 2026-12-17

## Owner requirements

- The first release runs Jarvis and a separate local action executor on the Windows laptop. A phone or microphone endpoint is a later release. Codex is an optional executor.
- After the wake word, recognize the complete explicit phrases «включи музыку» and «запусти музыку». An explicit local command is sufficient authorization. On success the music is the feedback. Speak an error when the executor cannot verify playback.
- Target the signed-in desktop client. Keep playback if already playing, resume a paused item, otherwise start My Wave. Opening a closed client and starting playback is a release requirement. Use documented playback interfaces. The owner declined UI button automation for this feature.
- An awake, unlocked interactive Windows session is sufficient. If the device is unavailable or the player requires sign-in, do not schedule delayed playback. Retain the cold-start requirement if the feasibility check blocks release.

## Proposed design

Jarvis maps the two phrases to a single typed action, such as `music.play`. Its contract contains an action, a request ID and a bounded deadline. The separately runnable executor owns the installed player identity, startup and state checks. Start with a standard-user child process over stdio and a fixed request schema. Keep normal dialogue on the existing Jarvis OAuth route. The two music phrases require no inference and can use the local action path regardless of ChatGPT connectivity. Streaming music still depends on Yandex and the network unless the client can use applicable offline content.

The executor accepts one action with no arbitrary shell, URLs, file paths or player arguments. It must be able to return playing, already playing, unavailable or unconfirmed. Use one in-flight operation and process duplicate requests without restarting playback. On expiry stop issuing new actions, return promptly and allow for a playback action already accepted by Windows to take effect. The wake word is an activation signal. Nearby speech and recorded speech can simulate it, so keep the action narrow and test full utterance matching against negation, quotations and unrelated requests.

## Windows player gate

1. Enumerate existing Windows GSMTC sessions. Identify the Yandex session by its observed source app ID with the signed-in client and a competing player. Check the target playback status and Play capability. A unique target can receive `TryPlayAsync`. Verify that the same target reports Playing after the action. Reject ambiguous sessions and leave other players alone. [GetSessions](https://learn.microsoft.com/en-us/uwp/api/windows.media.control.globalsystemmediatransportcontrolssessionmanager.getsessions) · [SourceAppUserModelId](https://learn.microsoft.com/en-us/uwp/api/windows.media.control.globalsystemmediatransportcontrolssession.sourceappusermodelid) · [TryPlayAsync](https://learn.microsoft.com/en-us/uwp/api/windows.media.control.globalsystemmediatransportcontrolssession.tryplayasync) · [GetPlaybackInfo](https://learn.microsoft.com/en-us/uwp/api/windows.media.control.globalsystemmediatransportcontrolssession.getplaybackinfo)
2. Start the installed desktop client through its verified Windows application entry. Observe which session appears after a cold launch, both with a resumable item and without one. Try addressable Play only when the intended session is unique and supports it. Windows application activation launches a program. Whether the specific program exposes a playable session after launch needs device evidence. [Installed app IDs](https://learn.microsoft.com/en-us/windows/configuration/find-the-application-user-model-id-of-an-installed-app) · [Yandex desktop client](https://music.yandex.ru/download/)
3. Yandex describes starting My Wave from its playback button. The official sources reviewed did not expose a desktop command or API to start it directly. If Windows Play and further documented Yandex interfaces cannot satisfy that case, keep S11 open. UI Automation is a Windows accessibility API and the owner excluded it from this playback path. Ordinary Chrome tabs also share a browser media controller, while installed desktop PWAs may have separate controls. Neither browser mode is qualified on this machine. [Yandex accessible playback guide](https://inclusion.yandex.ru/tutorials/music-web/) · [Windows UI Automation](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-uiautomationoverview) · [Chromium media control design](https://chromium.googlesource.com/chromium/src.git/+/refs/heads/main/content/browser/media/system_media_controls/)
4. Measure end of utterance to recognition, executor receipt, player readiness and audible start for warm and cold cases. An initial experience target is about 1–2 s after speech for a warm session. Cold launch and streaming can take several seconds more. These are planning estimates and no S11 playback timings have been measured. Also check repeated requests, competing media, sign-out, missing application, unavailable session and network loss.

## Codex and access from a phone

| Approach | Fit and trade-off |
| --- | --- |
| Dedicated executor and local intent routing | First choice for a single action. Small permission surface, no extra inference step, keeps player policy outside Jarvis. |
| Codex app-server with one bounded tool | A later option for free-form tasks. OpenAI documents stdio and app-server inference with the app's own Sign in with ChatGPT token. There is extra model latency, plan quota use, and permission handling. The dynamic-tool interface is experimental. The local tool still needs a proven player path. |
| `codex exec` or Codex Remote | Exec is a noninteractive job runner. Remote pairs the ChatGPT mobile app with an awake, online host and provides interactive task control. The reviewed docs do not describe a third-party Jarvis endpoint for dispatching into a paired desktop chat. Neither solves cold playback by itself. |
| Private link from a phone to the executor | A later transport for the same typed action. Authorize the specific phone and destination, expire and deduplicate requests, retain an unavailable result for an offline laptop, and expose no public shell or generic agent. ChatGPT can classify text if needed. Jarvis or its authenticated transport owns action delivery. |

Sources: [Codex app-server and Jarvis OAuth pattern](https://developers.openai.com/siwc/token-sharing-open-source/codex-app-server) · [Codex app-server protocol](https://learn.chatgpt.com/docs/app-server) · [Codex exec](https://learn.chatgpt.com/docs/non-interactive-mode) · [Codex Remote](https://learn.chatgpt.com/docs/remote-connections) · [Private network authorization example](https://tailscale.com/docs/features/access-control/grants)

For any future inference with Codex, verify plan eligibility and the existing credits-off and zero balance preflight. Use only Jarvis's own OAuth grant. The local playback executor receives neither ChatGPT credentials nor dialogue.

## Evidence and next check

- The local `v0.2.0` tag and clean daily-use `main` were at `f0e2bc8`. A linked checkout on `codex/yandex-music` was created from that tag and attached to the current chat.
- `Get-StartApps` returned one entry named Яндекс Музыка. Windows PowerShell 5.1 resolved the WinRT manager. Inside the sandbox its request returned `0x80070005`. The approved silent rerun outside the sandbox enumerated one available session and zero exact matches to the Start menu app ID. The observed counts alone say nothing about the session identity in a known paused Yandex client.
- No app was launched and no audio, microphone, sign-in or inference was used. No S11 implementation or playback test was run. The next check is a controlled player feasibility run. Obtain separate explicit owner consent before sound or microphone use.


## Cold-launch trials · 2026-12-17

**Setup.** The installed client reported file version `5.132.0.r22696840`. `Get-StartApps` and the Windows Shell Applications folder both resolved exactly one `ru.yandex.desktop.music` entry. The owner authorized two cold playback attempts on the Windows default WASAPI output, Realtek speakers. No microphone or inference was used.

**Method.** Run the Windows PowerShell 5.1 probe outside the sandbox after its earlier access-denied result. Resolve the exact Shell entry, use [FolderItem.InvokeVerb](https://learn.microsoft.com/en-us/windows/win32/shell/folderitem-invokeverb) to open it, enumerate `GlobalSystemMediaTransportControlsSessionManager.GetSessions()`, and match `SourceAppUserModelId` to the exact app ID. Send at most one `TryPlayAsync()` to a unique eligible session. Confirm playback independently via `GetPlaybackInfo()`.

| Trial | Observed |
| --- | --- |
| Immediate addressed Play | Started from zero target processes and sessions. The target session appeared paused and playable at 3.362 s. `TryPlayAsync()` returned true at 3.384 s. Playback never reached observed Playing within 17.097 s, and the target session was then absent. The owner confirmed the app opened without audible playback. |
| Stable-ready check | A guard detected the app still running from the first trial and exited before reopening or issuing Play. The repeat successfully closed the app via its own window, verified zero target processes, and reopened it. The target session appeared at 3.221 s in Closed with Play disabled. No eligible state appeared by 15.154 s. The probe did not send Play. |

In both trials the one competing session retained its starting playback state. Cold launch identifies the intended player, while the measured Play path failed to start and verify audio. The trials did not independently establish the restored queue contents, qualify warm resume on a deliberately paused known item, or demonstrate My Wave from a known empty state. Keep the release gate open. No runtime implementation was added.

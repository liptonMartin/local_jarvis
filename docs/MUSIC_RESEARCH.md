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

## Paused-track control and reopen · 2026-12-17

The owner prepared a playing item and paused it in the signed-in desktop app. Consent covered Realtek speaker output and the bounded trials. A Windows PowerShell 5.1 probe outside the sandbox used the same Shell entry and exact `ru.yandex.desktop.music` GSMTC match as D123. Item identity was compared in memory using title, artist and album. Only equality was reported. No track names, account information or audio were recorded. No microphone or inference was used.

| Trial | Observed |
| --- | --- |
| Warm Play on the prepared pause | `Paused` and Play enabled at entry. `TryPlayAsync` returned true in 13 ms. Windows reported Playing by 105 ms and the item metadata matched. Addressed Pause returned true and restored Paused. The owner heard the same item. |
| Close and reopen after the warm control | A normal window close removed all target processes and the GSMTC session. On reopen the exact session reported Paused with Play enabled at 2.820 s and was absent at 2.930 s. The probe's 900 ms readiness guard prevented issuing Play. No later eligible session appeared within 15.029 s. The owner heard no audio. |
| Repeat cold launch with immediate Play | The owner prepared a paused item again and explicitly approved another test. The normal close again removed all target processes and the session. Play was sent at the first eligible exact match, 2.906 s after launch. It returned true in 14 ms and Windows reported Playing 95 ms after the request. Observed media metadata differed from the prepared item. The target session disappeared before the scheduled addressable pause. The owner heard no audio. |

The single other media session retained its playback state in both runs. The 105 ms warm measurement is from play request to Windows playback status. Audible onset was not instrumented. Warm resume is verified. The cold attempt demonstrates that an accepted command and a brief Playing status alone cannot certify playback on this client. Neither audible cold resume nor My Wave playback from empty context was established.

## Public interface review · 2026-12-17

| Interface | Finding |
| --- | --- |
| Windows application activation and GSMTC | Windows can launch the known application and request Play on one available media session. The documented session methods expose transport controls and session properties, with no method to select a Yandex station or restore the client's previous queue. D124 verified warm Play and observed silence after full close and reopen. Queue synchronization described by Yandex does not specify a programmable command to start audible playback after reopen. [Windows session methods](https://learn.microsoft.com/en-us/uwp/api/windows.media.control.globalsystemmediatransportcontrolssession#methods) · [Yandex player and queue](https://yandex.ru/support/music/ru/listening-and-settings/player-functions) |
| URI activation | A targeted, read-only registry query confirmed `HKEY_CLASSES_ROOT\yandexmusic` has a `URL Protocol` value and an open command matching Yandex Music. Windows documents delivery of registered URIs. A community report describes a desktop `play-vibe` route. No Yandex documentation was found specifying that route's Windows playback behavior, including an empty queue, or a URI for resuming the same saved item and position. The registration check did not invoke a URI. [Windows URI activation](https://learn.microsoft.com/en-us/windows/apps/develop/launch/launch-default-app) · [Community desktop report](https://4pda.to/forum/index.php?showtopic=1090220&st=960) |
| Yandex playback guidance and Windows media keys | Yandex documents the My Wave button and keyboard interactions in the player. The generic Windows Play command has no station selector and can propagate to the shell if the target window does not handle it. These sources provide no addressed playback contract for both scenarios. [Yandex accessible playback guide](https://inclusion.yandex.ru/tutorials/music-web/) · [Windows app command](https://learn.microsoft.com/en-us/windows/win32/inputdev/wm-appcommand) |

The public source review did not identify a documented programmable path for both scenarios on the installed desktop client. The only local check read the registry. It returned `url_protocol=True` and `handler_matches_yandex_music=True`. The player was not opened and no sound or microphone test was run. The next qualification requires a documented Windows operation for restoring the paused item and a documented operation for starting My Wave with no resumable item. Verify audible playback in both cases after explicit consent.

## Follow-up on current Windows documentation · 2026-12-17

A read-only PowerShell check resolved the `yandexmusic\shell\open\command` registry entry and read the registered executable's `VersionInfo.FileVersion`. It returned `5.132.0.r22696840`, the same build as D123–D124. The sandbox's `LOCALAPPDATA` did not resolve to the installation, so the successful check used the registered command and did not execute it.

- The current desktop product page lists My Wave and automatic client updates. Player Help describes queue synchronization and keyboard controls. The reviewed pages did not specify an external command to resume the same track at its saved position after a full exit. [Desktop app](https://music.yandex.ru/download/) · [Player Help](https://yandex.ru/support/music/ru/listening-and-settings/player-functions)
- Yandex announces desktop support for text-driven recommendations and My Wave for Two. Neither announcement specifies a Windows activation contract for the owner's default My Wave with no resumable item. The community `play-vibe` lead remains unqualified under D125. [Recommendations announcement](https://yandex.ru/company/news/04-06-2026-01) · [My Wave for Two announcement](https://yandex.ru/company/news/22-07-2026-03)

No documented candidate for the two required Windows scenarios was located. This follow-up made no playback attempt. Reopen the live qualification when a relevant official page or a written vendor confirmation identifies the operation, supported Windows version and expected behavior. Obtain fresh consent for the sound device, scenarios and duration before attempting playback.

## Installed deep-link handler and first My Wave trial · 2026-12-17

The owner supplied a local implementation handoff. A read-only check resolved the installed executable and inspected its ASAR archive using the existing Python environment. The build was `5.132.0.r22696840`. The check confirmed the startup and second-instance dispatch markers, the renderer route `/play-vibe`, the seed query keys, and the `user:onyourwave` identifier in the renderer. The playback module splits the seeds, uses a toggle, checks user eligibility and temporarily suppresses applying Ynison state. This corroborates the local implementation lead. External API support, the renderer accepting the requested action during live startup, and repeat behavior remain unverified. [Community desktop example](https://4pda.to/forum/index.php?showtopic=1090220&st=960)

**Consented trial.** The owner confirmed Realtek output and no resumable item. The first guards stopped before dispatch because the client was visible only in the unsandboxed interactive session and the default host was PowerShell 7. Explicit Windows PowerShell 5.1 resolved the exact app ID via GSMTC. It closed the existing inactive client normally, verified zero matching processes and no target session, and passed `yandexmusic://play-vibe?seeds=user:onyourwave` to Windows once. The target session reported Paused at 1,797 ms. There was no observed Playing before normal close at approximately 4.4 s. The owner heard silence. All target processes exited and the competing session retained its playback state. The short window bounds this result. The probe did not observe whether the renderer applied the deep link or why playback stayed paused. No microphone, inference, account access or media capture was used.

**Ynison.** The reviewed third-party library describes reading the account queue, finding participating devices, and resuming an existing session. Its example does not establish that a closed desktop instance can join on demand, that the instance can be selected without affecting others, or that resuming will keep the item and position. There is no approved separate Ynison authentication path for Jarvis. No library was installed and no Ynison request was made. [Ynison example](https://github.com/jrfrigat/YandexMusic#control-playback-in-real-time-ynison)

Cold resume still has the D124 outcome. Keep both acceptance checks open. Before another audible attempt, identify evidence that can distinguish renderer handling and playback delay, or obtain a supported operation from the vendor. Use fresh consent for a later test.

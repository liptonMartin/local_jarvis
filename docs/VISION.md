# Vision

The owner wants a hands-free personal assistant on an ordinary Windows laptop, designed, built and maintained by Codex from the owner’s requirements. Success starts with a natural Russian exchange that begins with “Джарвис” and works while other applications are open. The owner should be able to start it from a terminal and change settings without editing Python.

## Priorities

1. Protect the owner's budget and privacy. Keep audio local, minimize the text sent and use only the owner's included ChatGPT plan allowance for text.
2. Respond promptly without requiring a discrete GPU. Measure the complete experience from the user's last sound to the first audible reply.
3. Let the owner speak naturally, interrupt and end a conversation. Anyone nearby can activate it. A wake word provides no proof of identity.
4. Keep personality, speech components and the response provider replaceable. Introduce integrations when their first user-facing feature is due.

## After the MVP

First make “Джарвис, включи музыку” start or resume Yandex Music on this laptop. Then consider volume, app launch, tray and autostart, reminders and timers, optional memory, web queries, screen awareness, file operations and delegated tasks. Each future capability needs its own access boundaries, failure behavior and acceptance tests. Persistent memory and actions require a fresh design decision. See [roadmap](ROADMAP.md).

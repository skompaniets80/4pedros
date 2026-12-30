# Release notes / История версий

All builds target **7 Days to Die V3.5.0 Stable (b16)**, with EAC disabled. These are experimental test builds, not production-ready releases.

## 0.1.4 — 2026-12-30

- Enables 360° Blood Moon spawning in single-player, player-hosted multiplayer and dedicated-server worlds.
- Registers the Harmony hook at mod load, then checks world authority for each spawn attempt. Remote multiplayer clients never change the spawn direction, even after switching between local and remote sessions.
- Preserves the four-sector cycle, vanilla spawn limits and position validation, and existing damage tracing.
- Test locally with EAC disabled: start a new single-player test world, use F1 → `cm` and U to obtain equipment, then move time forward to shortly before the next Blood Moon (e.g. `settime 7 21 45` with the default fresh-world schedule).
- Verify the installation message and successful sector messages in the world host's log. Registration alone does not establish that the spawn mechanics are active. Actual in-game distribution still requires testing; use a disposable test world when changing the clock.

## 0.1.3 — 2026-12-28

- Blood Moon spawn attempts now rotate through four cardinal directions (N, S, E, W), independently for each Blood Moon party.
- Vanilla spawn limits, radius, wave composition and position validation are unchanged; failed attempts still advance the direction cycle.
- The Blood Moon Harmony patch is dedicated-server-only; install the same package on the server and clients.
- Retains the read-only damage tracing and Harmony diagnostics from 0.1.2.
- Testing: source checks and sector-cycle tests passed. Actual spawn distribution must be verified in a Blood Moon on the target game version; obstacles and vanilla spawn limits can prevent enemies from appearing in every sector.

## 0.1.2 — 2026-12-28

- Adds read-only zombie damage tracing on the server and client via four Harmony hooks: DamageEntity, damageEntityLocal, ProcessDamageResponse and ProcessDamageResponseLocal.
- Records method, entity ID, health and attack details; trace output is capped at 1,000 calls per process.
- Does not alter damage or health.
- Verified on the Linux dedicated server and macOS client in a melee encounter; see the architecture documentation for findings.

## 0.1.1 — 2026-12-26

- Adds a Harmony postfix to GameManager.Update() and logs the first invocation to verify runtime patching.
- No gameplay rules are changed.
- Loading and postfix execution were verified on Linux server and macOS client.

## 0.1.0 — 2026-12-22

- Initial C# mod-loading smoke test targeting .NET Framework 4.8 and the game's bundled Harmony.
- Supplies ModInfo.xml and a minimal IModApi implementation; no gameplay changes.
- Loaded successfully on the Linux dedicated server and macOS client.

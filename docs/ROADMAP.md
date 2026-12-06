# Roadmap and open questions

What is planned, what is parked, and what a capture from the community could settle. Shipped
work is in the [CHANGELOG](../CHANGELOG.md); the protocol-level open questions with their
evidence are in [PROTOCOL.md §11](PROTOCOL.md#11-open-questions). Work targeted at a specific
release is tracked on the repository's
[milestones](https://github.com/sjmotew/NarwalIntegration/milestones).

## Where this integration ends

**v1.1.0 is the last feature release.** The integration is complete when everything the
supported models expose over the local socket is available in Home Assistant and works
without a Narwal cloud account. After v1.1.0 the core is in maintenance: bug reports, newly
supported models and Home Assistant deprecations, nothing else. **Local-only is the gate**:
a feature that needs a Narwal cloud login does not go in the core, however useful.

| Release | Scope |
|---|---|
| **v1.0.13** | In progress. Floor switches made in the app, room names and areas in `narwal.clean_rooms`, map-card attributes, raw topic commands, consumable-alert fixes ([milestone](https://github.com/sjmotew/NarwalIntegration/milestone/2)) |
| **v1.0.14** | The cleaning mode stays visible during a clean ([#198](https://github.com/sjmotew/NarwalIntegration/issues/198)), an error sensor from the robot's fault reports ([#166](https://github.com/sjmotew/NarwalIntegration/issues/166)), dock-task stop results ([#173](https://github.com/sjmotew/NarwalIntegration/issues/173)), a last-clean time sensor ([#32](https://github.com/sjmotew/NarwalIntegration/issues/32)), Z10 Ultra dock state ([#185](https://github.com/sjmotew/NarwalIntegration/issues/185)) |
| **v1.1.0** | Feature freeze. The Home Assistant 2027.8 deprecations, which raise the minimum Home Assistant version to 2026.8 ([#192](https://github.com/sjmotew/NarwalIntegration/issues/192)); switching floors from Home Assistant ([#43](https://github.com/sjmotew/NarwalIntegration/issues/43)); repair issues for breaking changes; separate vacuum and mop passes if the change stays small ([#167](https://github.com/sjmotew/NarwalIntegration/issues/167)) |

Questions that need a capture from an owner carry the
[`needs-capture`](https://github.com/sjmotew/NarwalIntegration/labels/needs-capture) label and sit
on no milestone until the capture arrives.

## On hold

Researched and probed, parked pending further reverse engineering.

| Feature | Status | Blocker |
|---|---|---|
| **Camera snapshots** | Client method works: refused while docked, about 2.4 frames/s of ~170 KB AES-CBC frames while the robot is off the dock (measured 2026-11-14, [PROTOCOL.md](PROTOCOL.md#developer)) | Image data is **AES-encrypted** with a per-device key from the Narwal cloud ([Discussion #163](https://github.com/sjmotew/NarwalIntegration/discussions/163), @marczukmichal). Needs a cloud login, so it belongs in the companion project below |
| **Camera LED control** | Partial response from robot | Correct payload format unconfirmed; needs idle-state testing |
| **Vision obstacle overlay** | Built, tested, removed | Robot broadcasts raw AI candidates (3 to 6× more than the app shows), not confirmed detections. Unusable for a map overlay |
| **Patrol / cruise mode** | Topics identified in APK | Not yet probed. Local, so it can still land in the core if a probe shows it works |
| **Live video** | App uses an Agora session with cloud-issued tokens | Cloud-dependent by design; a community add-on exists ([Discussion #163](https://github.com/sjmotew/NarwalIntegration/discussions/163), code at marczukmichal/narwal-freo20-ha). Companion project |

## Companion project: the robot as a security patrol

The most interesting thing this robot can do in a smart home is not cleaning: an alarm or a
motion sensor fires, the robot drives to that area, takes pictures, sounds an alarm, and
returns to the dock. That goes beyond the core's local-only scope, so it is planned as a
**separate project** that builds on this integration rather than a branch of it.

**Why separate.** The camera pieces need a Narwal cloud login (the snapshot key, the Agora
video session), which the core does not accept. The use case also has its own audience,
release pace and risk profile: a security feature has to fail loudly, a vacuum feature can
fail quietly. A long-lived branch here would drift from master. A separate repository can
depend on the core's services and entities and ship on its own schedule.

**How it fits together.**

| Layer | Where | Status |
|---|---|---|
| Send the robot to a room | Core: `narwal.clean_rooms` (rooms, names or areas) | Works today |
| Send it to a point, or patrol | Core, if the patrol topics probe out locally | Topics identified, unprobed |
| Sound | Core: `locate` plays the find-me chime; arbitrary audio unexplored | Chime works today |
| Return to dock | Core | Works today |
| Still images | Companion: decrypt the local `take_picture` frames with the cloud-issued key | Frame format matches; key needs a cloud login |
| Live video | Companion: Agora session | Community add-on exists |
| Trigger and orchestration | Companion: Home Assistant automations or a blueprint (alarm or motion sensor in an area → dispatch → capture → notify → return) | Not started |

**First step without any cloud code:** a Home Assistant blueprint that dispatches the robot to the
area where a motion sensor or alarm fired and plays the chime, using only the core's services.
The cloud camera pieces come after, in the companion's own repository. Collaboration happens
in [Discussions](https://github.com/sjmotew/NarwalIntegration/discussions) under Ideas
until that repository exists.

The core's contribution is to keep the local building blocks stable: room dispatch,
the chime, docking and the robot's position in the map attributes.

## Open protocol questions, help wanted

Each is answerable with a capture rather than an argument. [PROTOCOL.md §12](PROTOCOL.md#12-contributing-captures)
explains how to take one.

- **What is `CleanParam` tag 8?** The Narwal app sends `8 = 2`; we never send it and cleaning works without it. The best current candidate is the app's two-value coverage-precision toggle ([#25](https://github.com/sjmotew/NarwalIntegration/issues/25)).
- **The complete `WorkingStatus` enum.** Values have been discovered one bug report at a time; `17` turned out to be the custom per-room clean and `2` is an active clean on Flow 2 v01.09.10. Anyone holding an APK `BuilderInfo` decode can end that ([#46](https://github.com/sjmotew/NarwalIntegration/issues/46)).
- **Does the Freo X Ultra speak the local protocol?** The compatibility table says no, per [#4](https://github.com/sjmotew/NarwalIntegration/issues/4). A product key and `nmap -p 9002` from an owner settles it either way.
- **Does a Flow 2 ever report its clean-water tank?** Nothing changes in `base_status` while docked and idle. One owner saw the sensor report a problem for a moment as a clean started with the tank removed; a diagnostics download taken at that moment would show what changed ([#77](https://github.com/sjmotew/NarwalIntegration/issues/77), earlier captures on [#128](https://github.com/sjmotew/NarwalIntegration/issues/128)).

Answered since the list began: the fifth suction tier exists and is reachable on the Flow 2 but not from the AX26 app ([#70](https://github.com/sjmotew/NarwalIntegration/issues/70)); see PROTOCOL.md §11 for the detail.

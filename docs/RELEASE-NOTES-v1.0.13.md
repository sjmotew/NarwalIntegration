# v1.0.13 — Pick rooms by name, follow your floors, and stop trusting a quiet robot

On top of [v1.0.12](RELEASE-NOTES-v1.0.12.md). **No breaking changes**, but the minimum Home Assistant version rises to **2026.3.0**: HACS will not offer this release to an older instance. Thirteen pull requests from eight contributors, plus fixes of our own.

1,619 tests, up from 1,202.

## Who should upgrade

| Your robot | What changes for you |
|---|---|
| Freo Z10 Ultra (CX4) | A command after the robot goes quiet now wakes it first. A docked robot that still reads `idle` is **not yet fixed** for every status: it is tracked in [#185](https://github.com/sjmotew/NarwalIntegration/issues/185) for v1.0.14. |
| Freo Z Ultra (CX7) | Dock drying no longer locks the controls. Which drying task is running is still not identified ([#171](https://github.com/sjmotew/NarwalIntegration/issues/171)). |
| Flow, Flow 2 | Maintenance and replacement sensors stop flapping; the feature list is no longer blank in diagnostics. |
| Several floors | The active floor is followed automatically, and switching floors no longer overwrites the area mapping. |
| All models | Pick rooms by name, by area, or all at once; long trail passes stay on the map; debug logs no longer carry your account UUID. |

---

## A docked Z10 Ultra no longer reads `idle`

[#213](https://github.com/sjmotew/NarwalIntegration/pull/213), closing the two halves of [#185](https://github.com/sjmotew/NarwalIntegration/issues/185) ([@irekkl-maker](https://github.com/irekkl-maker), [@Passenger80](https://github.com/Passenger80)).

On a Freo Z10 Ultra (fw v01.07.01.02), Home Assistant could show a robot sitting on its dock as `idle` and refuse every clean with *cannot be started right now* until the Narwal app was opened. The status carries three dock fields. Field 11 = 1, which means off dock on other firmware, overruled field 3.3 and field 47, which both said docked. Field 11 = 1 now counts as off dock only when 3.3 and 47 in the **same** message do not both report the dock. Stored values from an earlier message cannot outvote a fresh departure.

Separately, after the robot went quiet the integration kept treating it as awake until the next keepalive tick, so a command in that gap skipped the wake burst. Stale broadcasts now count as asleep straight away.

The field 11 reading on that model is inferred from the reported diagnostics; confirmation is requested on the issue.

## Pick rooms by name, by area, or all of them

[#178](https://github.com/sjmotew/NarwalIntegration/pull/178) from [@turmacar](https://github.com/turmacar).

`narwal.clean_rooms` takes exact room names as well as ids, an `areas` field that uses the vacuum entity's area mapping, and an `all_rooms` checkbox. Use one of the three. Unmapped areas are skipped with a warning.

## More than one floor

[#182](https://github.com/sjmotew/NarwalIntegration/pull/182) and [#162](https://github.com/sjmotew/NarwalIntegration/pull/162) from [@Bezkeroon](https://github.com/Bezkeroon); [#189](https://github.com/sjmotew/NarwalIntegration/pull/189).

A floor switched in the Narwal app is now followed within five to six minutes while the robot is on no task. The camera, the room entities and `clean_rooms` follow it, and the robot is never woken to check. Switching floors also no longer raises the *segments changed* repair, whose confirmation used to overwrite the area mapping with the other floor's rooms. A new `narwal/active_map` websocket command answers immediately for cards that cannot wait for the poll.

## For map cards

- [#161](https://github.com/sjmotew/NarwalIntegration/pull/161), [#191](https://github.com/sjmotew/NarwalIntegration/pull/191), [@Bezkeroon](https://github.com/Bezkeroon): **`narwal/trajectory`** returns the whole trail of the current clean, up to 10,000 points, with a signature for cheap polling.
- [#184](https://github.com/sjmotew/NarwalIntegration/pull/184), [#197](https://github.com/sjmotew/NarwalIntegration/pull/197), [@martin-st-81](https://github.com/martin-st-81): **a `rooms` camera attribute** with each room's bounding box, label position and boundary outline, for room selection in cards such as the Xiaomi Vacuum Map Card.
- [#204](https://github.com/sjmotew/NarwalIntegration/pull/204), [@martimurti](https://github.com/martimurti): **long straight passes stay on the trail.** A distance limit left over from the sampled-position trail dropped them.

## Raw commands

[#156](https://github.com/sjmotew/NarwalIntegration/pull/156) from [@d1ggs](https://github.com/d1ggs).

`vacuum.send_command` writes a raw topic and `narwal.get_topic_response` reads one, for settings that have no entity. See [SEND-COMMAND.md](SEND-COMMAND.md).

---

## Smaller fixes

- [#201](https://github.com/sjmotew/NarwalIntegration/pull/201): **the maintenance and replacement sensors stop flapping.** An answer without alert lists no longer clears the alert, and a two-item maintenance list that was decoded as a nested message is read correctly. Whether the lists match the app on every model is still open ([#199](https://github.com/sjmotew/NarwalIntegration/issues/199)).
- [#203](https://github.com/sjmotew/NarwalIntegration/pull/203): **debug logs no longer contain the account UUID** the robot is bound to.
- [#172](https://github.com/sjmotew/NarwalIntegration/pull/172): **dock drying on a CX7 that sends no drying timers no longer locks the controls** ([#171](https://github.com/sjmotew/NarwalIntegration/issues/171)). Which drying task is running is still not identified; [#190](https://github.com/sjmotew/NarwalIntegration/pull/190) moves to v1.0.14 pending a hardware test.
- [#181](https://github.com/sjmotew/NarwalIntegration/pull/181): **the feature list in diagnostics is no longer blank** on firmware that packs it ([#180](https://github.com/sjmotew/NarwalIntegration/issues/180)).
- [#169](https://github.com/sjmotew/NarwalIntegration/pull/169), [@wawtor](https://github.com/wawtor): **the first broadcast subscription goes out at once** on a host that booted only minutes earlier.

## Translations

Japanese ([#175](https://github.com/sjmotew/NarwalIntegration/pull/175), [#200](https://github.com/sjmotew/NarwalIntegration/pull/200), [@rogervokma-stack](https://github.com/rogervokma-stack)) and Spanish ([#176](https://github.com/sjmotew/NarwalIntegration/pull/176), [@PedroFlores199](https://github.com/PedroFlores199)).

## Next

v1.0.14 is on its [milestone](https://github.com/sjmotew/NarwalIntegration/milestone/3). It covers faults that arrive as a pause reason or in field 1 ([#212](https://github.com/sjmotew/NarwalIntegration/issues/212), [#166](https://github.com/sjmotew/NarwalIntegration/issues/166)), the CX7 empty-tank signal ([#211](https://github.com/sjmotew/NarwalIntegration/issues/211)), and HA-started cleans on a CX7 that flip to `docked` ([#125](https://github.com/sjmotew/NarwalIntegration/issues/125)). v1.1.0 is the last feature release; see [ROADMAP.md](ROADMAP.md).

## Thanks

[@Bezkeroon](https://github.com/Bezkeroon) for the trajectory and floor work; [@turmacar](https://github.com/turmacar), [@martin-st-81](https://github.com/martin-st-81), [@d1ggs](https://github.com/d1ggs), [@martimurti](https://github.com/martimurti), [@wawtor](https://github.com/wawtor), [@rogervokma-stack](https://github.com/rogervokma-stack) and [@PedroFlores199](https://github.com/PedroFlores199) for their pull requests; and [@Passenger80](https://github.com/Passenger80), [@irekkl-maker](https://github.com/irekkl-maker), [@csaccani](https://github.com/csaccani), [@mjsarfatti](https://github.com/mjsarfatti) and [@pdb0102](https://github.com/pdb0102) for the reports and logs behind the fixes.

1,619 tests, CI green on the release commit, deployed to a live Home Assistant instance and verified on hardware before tagging.

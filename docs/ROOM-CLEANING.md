# Room cleaning setup

Required before `vacuum.clean_area` works. Needs Home Assistant 2026.3 or newer.

Home Assistant's room cleaning targets **HA areas**, not the robot's own rooms, so there is a
one-time mapping step. Without it the service fails with
*"Area mapping is not configured for vacuum.&lt;entity&gt;"*.

1. Create a Home Assistant **area** for each room you want to clean (Settings → Areas & Zones), if you don't already have one.
2. Open the **mapping editor** and match each robot segment to its area (see below).
3. `vacuum.clean_area` can then target those areas, and the robot cleans the matching rooms.

## Where the mapping editor lives

It hangs off the **entity**, not the integration. There is **no such option on the integration
page or the device page**; that is the most common place people look and it is not there.

Any of these three routes opens the same editor:

| Route | Where |
|---|---|
| **Entity settings** (most reliable) | Settings → Devices & Services → **Entities** tab → search your vacuum → open it → **cog icon** → *Map vacuum segments to areas* |
| **First-run prompt** | Open the vacuum → **Clean areas** → **Configure** (only shown while no mapping exists, and only to admins) |
| **Header action** | Open the vacuum → **Clean areas** → header action (use this one once a mapping already exists) |

Home Assistant shows the option when the entity's domain is `vacuum` and it advertises the
`CLEAN_AREA` feature. This integration sets that flag, so if the row is missing:

- **Hard-refresh the browser** (<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>R</kbd>). The frontend caches aggressively.
- **Check the entity is not `unavailable`.** The row is gated on a live state object, so it will not render while the robot is unreachable.
- Confirm you are on **Home Assistant 2026.3+**, when area mapping was introduced.

Room names come from the robot's map. Rooms you named in the Narwal app keep those names, and
the rest use the shared room-type table corrected in
[#48](https://github.com/sjmotew/NarwalIntegration/pull/48). **Name your rooms in the Narwal
app before mapping**: the mapping keys on segment *id*, so renaming later is safe, but naming
first means your HA areas, the robot's map and the vacuum entity's current-room attribute all
read the same words.

`cleaning_area_id` accepts an **ordered list**, so you can clean several rooms in one job and
the robot follows the order you picked.

> **Remapping resets this.** A fresh full-house map in the Narwal app renumbers segments, which
> invalidates the mapping. The integration detects the change and raises a Home Assistant
> repair issue so you know to redo it.

## More than one floor

The integration holds one map, the robot's *active* one. It is fetched at startup and by a
clean start from Home Assistant (unless the rooms asked for are already known), and a floor
switched in the Narwal app is found by the status poll: while the robot is on no task, the poll
asks it for its active map every five to six minutes. When the answer is another map,

- the camera, the room entities and the rooms that `narwal.clean_rooms` and `vacuum.clean_area`
  resolve against follow it, also on a robot that sends the same creation time for every floor;
- the trail and the last robot position of the previous floor leave the camera, which then
  shows no trail until the next clean, also after switching back. The stored trail of the last
  clean is not touched; as before, it is shown again after a Home Assistant start on the floor
  it was recorded on.

The robot is not asked while a task runs (cleaning, paused, returning, remapping), since the map
is fixed for the duration of a task: a floor switched right before a clean that was started in
the app is picked up when that clean has ended. Such a clean is drawn and saved on the map that
was held when it began, so its trail can carry the wrong floor. That is why a floor switch only
ever takes a trail off the camera and never brings one back.

The poll never wakes the robot for this; a docked robot answers `get_map` the way it answers
the status poll. A model that does not broadcast, such as the Freo Z Ultra, is not asked by the
poll at all: its status does not say reliably whether a clean is running, so the question
could reach it in the middle of one. For such a model nothing changes: its map is fetched at
startup and by clean starts from Home Assistant, as before.

The robot is asked under the lock a clean start takes, held while it is asked (at most 15 s,
which includes the wait for a command that is already on its way) and for the swap. A
`vacuum.start` that arrives meanwhile waits for it, as it would for another start.
So does `narwal.set_pending_profiles`, which is then checked against the map as it is: on the
same floor it is applied, after a floor switch it is rejected as a whole, like any update whose
map changed.

The area mapping belongs to one floor, so a floor switch alone raises no *segments changed*
repair. The integration remembers the ids of the maps that have shown the mapped rooms. When the
rooms differ under another id, it reads the robot's saved-map list: if the mapped map is still
there, this is another floor and the mapping is left alone; if it is gone, as after a remap, the
repair is raised. Rooms edited on the mapped map raise it as before. If the list cannot be read,
nothing is raised and it is asked again later. The repair is also raised when no map has matched
the mapping yet, for instance on the first start after an update made while the robot is on
another floor: do not confirm it there.

Showing the saved maps, switching floors from Home Assistant and an area mapping per floor are
not there yet ([#43](https://github.com/sjmotew/NarwalIntegration/issues/43)).

## Per-room profiles and the dashboard

v1.0.8 added per-room cleaning profiles: six selects and a switch **per room**, 168 entities
on a 24-room map, which is right for automations and wrong for a dashboard. Room profile
controls are disabled by default; selection switches stay enabled but hidden so a saved
selection can never become an unreachable state.

Enable the room profile entities you actually use, then run
[`tools/gen_dashboard.py`](../tools/gen_dashboard.py) against your Home Assistant entity
registry. It emits a **room-picker section**: one dropdown, and only the chosen room's controls
on screen, plus a Whole-house panel for the defaults, Start / Clear-selection buttons, a
`script` that cleans exactly one room with its own profile, and a Dock-tasks section. Paste the
YAML into any sections-view dashboard. Needs the `state-switch` card from the Marketplace (HACS).

## `narwal.clean_rooms`

Start a room clean with stable service keys such as `vacuum_and_mop`, `wet`,
`meticulous`, and `super_powerful`. `rooms` accepts robot room IDs, exact room names
(as shown on the map and on the room switches) or `"all"`, which is reserved: select a
room actually named "All" by ID. In the UI, `areas` is a
reorderable area picker and `all_rooms` (labelled "All rooms") a single checkbox that
cleans every room. Use only one of `rooms`, `areas` and `all_rooms`; the action rejects
a call that mixes them, since the editor can't grey the others out. Areas use the mapping
in the vacuum entity's settings (the one `vacuum.clean_area` uses), and the action fails
with a pointer to it when none is configured. An area missing from that mapping is
skipped with a log warning; if none of the areas are mapped the action fails. The mapping
is per map, so redo it for each floor.
`passes` is a number from 1 to 3. This service sends a clean command; it does not
use the saved per-room profiles. Use `vacuum.start` to apply those profiles and
the saved room selection.

## Reset next-clean profiles

`narwal.set_pending_profiles` updates one docked robot's pending whole-floor
profile, supplied room profiles and optional final room selection together.
It sends no robot commands: it does not wake the robot, fetch a map or start a
clean. A scheduled reset therefore cannot interleave a series of select calls
with a starting clean or accidentally change live suction/water settings.
Room switches and selects do not need to be enabled or present.

```yaml
action: narwal.set_pending_profiles
target:
  entity_id: vacuum.narwal_flow_vacuum
data:
  global_profile:
    mode: vacuum_and_mop
    suction: standard
    water: normal
    mop_strength: normal
    passes: 1
    route: meticulous
  room_profiles:
    "4":
      mode: vacuum
      suction: strong
      passes: 2
      route: standard
    Kitchen:
      mode: mop
      water: wet
      mop_strength: high
      passes: 1
      route: meticulous
  selected_rooms: []
```

Use your vacuum entity and current-map room IDs or exact, case-sensitive display
names (including spaces). Numeric strings mean IDs. Unknown rooms, ambiguous
names, or two keys naming the same room reject the whole request. Use IDs if names
are duplicated; the example assumes `Kitchen` is a different room from ID 4.

- `global_profile` and `room_profiles` are required. Each supplied profile must
  contain `mode`, integer `passes` (1, 2 or 3), and `route`.
- `mode`: `vacuum`, `mop`, `vacuum_then_mop`, `vacuum_and_mop`.
- Vacuum modes require `suction`: `ai`, `quiet`, `standard`, `strong`,
  `super_powerful`, or `ultra_powerful` (where supported by the model).
  The `clean_rooms` compatibility keys `normal`, `super`, `ultra`, and `max`
  have the same meanings here. Mop-only profiles must omit suction.
- Mop modes require `water` (`dry`, `normal`, `wet`) and `mop_strength`
  (`normal`, `high`). Vacuum-only profiles must omit both.
- `route`: `standard` or `meticulous`. Display labels such as `Wet`, `High`,
  `Vacuum and mop`, and string passes such as `"2"` are not accepted.
- Omitted rooms retain their stored profiles and overrides; `room_profiles: {}`
  retains all of them. Fields that already inherit whole-floor defaults continue
  to inherit them. Mode-inapplicable settings retain their stored values.
- Omit `selected_rooms` to preserve the selection. `selected_rooms: []` clears
  it, so the next `vacuum.start` uses the whole floor. A nonempty list replaces
  the selection and may include rooms omitted from `room_profiles`.
- Room order and other maps' profiles/selections are preserved. Selection order
  does not change the saved room cleaning order.

The profile stores and a positively identified current map must already be loaded.
The robot must report idle dock presence; active, paused, returning, unknown or
error states reject the request. All profiles are validated before any change.
The service takes the same lock as clean starts, then rechecks state, map identity,
room IDs and names, including omitted rooms. A changed map rejects the entire
update. Updating local defaults preserves any existing telemetry failure; it does
not make unavailable telemetry fresh.

Atomicity is in memory. Persistence is scheduled through the existing stores and
entity restoration; this is not a crash-atomic disk transaction.

## Example: scheduled multi-room clean with settings

Clean settings are read **at the moment the job is dispatched**, so an automation sets the
entities first and calls `vacuum.clean_area` last. Requested on
[#83](https://github.com/sjmotew/NarwalIntegration/issues/83).

```yaml
alias: Narwal — weekday morning clean
description: Kitchen then hallway, vacuum + mop, two passes
triggers:
  - trigger: time
    at: "09:30:00"
conditions:
  - condition: time
    weekday: [mon, tue, wed, thu, fri]
  # Don't start if the robot is already busy or has a fault
  - condition: state
    entity_id: vacuum.narwal_flow_vacuum
    state: docked
actions:
  # 1. Settings first — these are read when the job is dispatched
  - action: select.select_option
    target:
      entity_id: select.narwal_flow_clean_mode
    data:
      option: Vacuum and mop

  - action: select.select_option
    target:
      entity_id: select.narwal_flow_mopping_humidity
    data:
      option: Slightly wet

  - action: select.select_option
    target:
      entity_id: select.narwal_flow_mop_strength
    data:
      option: High

  - action: number.set_value
    target:
      entity_id: number.narwal_flow_cleaning_passes
    data:
      value: 2

  - action: vacuum.set_fan_speed
    target:
      entity_id: vacuum.narwal_flow_vacuum
    data:
      fan_speed: Strong

  # 2. Then dispatch the rooms, in the order you want them cleaned
  - action: vacuum.clean_area
    target:
      entity_id: vacuum.narwal_flow_vacuum
    data:
      cleaning_area_id:
        - kitchen
        - hallway
mode: single
```

Notes:

- **Substitute your own entity ids.** They are derived from your device name, so yours will
  differ; check Settings → Devices & Services → Entities.
- `cleaning_area_id` takes **HA area ids**, not robot room names, and the segment-to-area
  mapping above must exist first.
- The clean-settings entities apply to the *next* job. Changing them mid-clean does not alter
  the job in progress.
- `select.select_option` takes the **displayed** option (`Vacuum and mop`), not the underlying
  key (`vacuum_and_mop`).
- Fan speed is a separate call because it lives on the vacuum entity rather than in the
  clean-settings block.
- Omit the settings steps you don't care about; whatever you leave alone keeps its current
  value.

## Experimental Freo Mind (Flow 2)

For a single room in vacuum-then-mop mode, `narwal.clean_rooms` can request the
native Freo Mind mode using `freo_mind: true`. This is opt-in; existing calls
are unchanged. Only the captured nominal settings are supported:
`suction: standard`, `water: normal`, `mop_strength: normal`, `passes: 1`,
and `route: standard`. These can be omitted; other values are rejected.
For Freo Mind the route defaults to standard rather than the previous route.

```yaml
action: narwal.clean_rooms
target:
  entity_id: vacuum.narwal_flow_2_vacuum
data:
  rooms: [4]  # replace with your room ID
  mode: vacuum_then_mop
  freo_mind: true
  route: standard
```

Confirmed on Flow 2 firmware `v01.10.31.07` by comparing read-only
`clean/current_clean_task/get` responses after app-started standard and Freo
Mind cleans. The only task differences were `CleanParam.enableSmartMode`
(tag 9) = 1 and `TaskOption.enableSmartMode` (tag 1) = 1. Xento identified
these official field names in app 2.13.90; `GetFeatureList_Response` field 19
(`supportCustomizeSmartCleanParam`) advertises this capability. Sending these through `clean/start_clean` was accepted,
and the active task read back identically to the app-started Freo Mind task.
The robot was observed cleaning. Adaptive water usage and extra passes have not
been measured separately. Other modes, multiple rooms, other models, and other
firmware versions have not been validated; the HA service rejects unsupported
model/mode/room-count/parameter combinations. The local start guards remain in effect.

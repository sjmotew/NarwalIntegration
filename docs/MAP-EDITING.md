# Carpets and forbidden zones

The robot keeps carpets and forbidden zones in its map and applies them on every clean. Home
Assistant can read both and change them, so a script can make a change for one clean and undo
it afterwards. The protocol is in [PROTOCOL.md §8.1–8.2](PROTOCOL.md#81-map-editing-mapoperation).

| What | Where |
|---|---|
| How the robot treats carpets, all of them | **Carpet handling** select (cross without cleaning, clean, ignore, avoid) |
| One carpet's own option | `narwal.set_carpet_option` |
| Add or replace a forbidden zone | `narwal.set_forbidden_zone` (returns `zone_id`) |
| Remove a forbidden zone | `narwal.delete_forbidden_zone` |
| Carpets and zones on the map | `carpets` and `forbidden_zones` attributes of the map camera |

Map edits are refused while the robot is on a task, as in the app.

Behaviour checked on a Flow 2 (firmware v01.10.31.07):

- `set_forbidden_zone` with a `zone_id` replaces that zone's rectangle and blocks. The robot
  would add a new zone for an id it does not hold, so the action refuses such an id.
- `avoid` is accepted for every carpet, also one in front of the dock and for all carpets in one
  call. The robot does not check the dock exit. With an avoided carpet across the exit it leaves
  the dock, finds no way out, reports the clean as finished (`normal_end`, no error) and docks
  again. Keep the area in front of the dock free of avoided carpets and forbidden zones.
- The map camera's `carpets` and `forbidden_zones` attributes follow an edit after the next map
  refresh, up to about a minute later. The action result is final at once.

## Where carpets and zones are

The map camera lists them by id, in the same map grid coordinates as `rooms` (see
[MAP-CARD.md](MAP-CARD.md)):

```yaml
carpets:
  4: {x0: 63, y0: 48, x1: 90, y1: 87, outline: [[63, 48], ...], option: 2, user_drawn: false}
forbidden_zones:
  2: {x0: 31, y0: 91, x1: 36, y1: 105, outline: [...], blocks: 3}
```

The robot finds carpets itself and keeps their ids, so a template can read a carpet's box
instead of a hard-coded rectangle: `state_attr('camera.<robot>_map', 'carpets')[4]`.

`narwal.set_forbidden_zone` and `narwal.clean_zone` take **world** grid cells. They are the map
grid plus the map origin. The origin is in the integration's diagnostics (`map.origin_x`,
`map.origin_y`).

## Skip carpets for one clean

```yaml
sequence:
  - variables:
      before: "{{ states('select.<robot>_carpet_handling') }}"
  - action: select.select_option
    target: {entity_id: select.<robot>_carpet_handling}
    data: {option: avoid}
  - action: vacuum.start
    target: {entity_id: vacuum.<robot>}
  - wait_for_trigger:
      - trigger: state
        entity_id: vacuum.<robot>
        to: docked
        for: {minutes: 1}
    timeout: {hours: 4}
  - action: select.select_option
    target: {entity_id: select.<robot>_carpet_handling}
    data: {option: "{{ before }}"}
```

The select is the robot-wide setting. To leave one carpet out and keep the others, set that
carpet alone with `narwal.set_carpet_option` (option `cross`: the robot lifts the mop and
crosses it without cleaning) and set its previous option back afterwards. The app's map editor
sends the same edit.

## A forbidden zone for one clean

```yaml
sequence:
  - action: narwal.set_forbidden_zone
    target: {entity_id: vacuum.<robot>}
    data:
      zone: [-7, -47, 29, -6]   # world cells: under the dining table
      blocks: vacuum_and_mop
    response_variable: added
  - action: vacuum.start
    target: {entity_id: vacuum.<robot>}
  - wait_for_trigger:
      - trigger: state
        entity_id: vacuum.<robot>
        to: docked
        for: {minutes: 1}
    timeout: {hours: 4}
  - action: narwal.delete_forbidden_zone
    target: {entity_id: vacuum.<robot>}
    data:
      zone_id: "{{ added['vacuum.<robot>'].zone_id }}"
```

If the script stops early, the zone stays in the map until it is deleted, here or in the app.

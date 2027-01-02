# Narwal Local WebSocket Protocol

Reverse-engineered notes on the local control protocol used by Narwal robot vacuums, as
implemented by this integration. Published so that other projects don't have to rediscover
it, and so that contributors have somewhere to send corrections.

**Status: partial and empirical.** Everything here was derived from live traffic against
real hardware and from decompiling the official Android app. Field names taken from the
app's compiled `BuilderInfo` are marked as such; everything else is inference from observed
bytes and should be treated as a working hypothesis. Several claims in this document's
history have been *reversed* after contradicting evidence — see
[Corrections](#corrections-things-this-project-got-wrong) at the end, which exists to make
that visible rather than quietly rewriting history.

Corrections and new captures are welcome. See [Contributing captures](#contributing-captures).

---

## 1. Transport

| Property | Value |
|---|---|
| Endpoint | `ws://<robot_ip>:9002` |
| Server | WebSocket++ 0.8.2 |
| Framing | Binary WebSocket frames |
| Authentication | **None** |
| Encryption | None — payloads are cleartext protobuf |
| Concurrency | **One connection per source IP** |

Two consequences worth stating plainly:

**There is no authentication.** Anything on the same network segment can command the robot —
start a clean, return it to the dock, reboot it, or read the floor plan of the house. That is
the robot's design, not this integration's. Treat port 9002 the way you'd treat any other
unauthenticated LAN device and segment your network accordingly.

**The robot accepts one connection per IP.** A second connection from the same address is
refused with `connection with same ip, close old one`. In practice this means you must disable
the Home Assistant config entry before running a diagnostic script from the same host.

The robot also disconnects on a malformed frame — specifically on a mismatched header byte
(see below) — and refuses reconnection for roughly 10 seconds afterwards.

### Not all models speak this protocol

Three transports exist across the product line, and which one a robot uses is a property of
the hardware, not a setting:

| Transport | Port | Models observed | Local control? |
|---|---|---|---|
| WebSocket | 9002 | Flow (AX12), Flow 2, Freo Z10 Pro/Turbo (AX26), Freo X10 Pro (AX15), Freo Z10 Ultra (CX4), Freo Z Ultra (hardware CX7, cloud identity J5) | Yes — this document |
| ZeroMQ (ZMTP 2.0) | 6789 | Freo X Ultra (AX18/AX19) | No — cloud-mediated |

`nmap -p 9002 <robot_ip>` is the fastest triage. Most supported models broadcast when awake,
but the CX7 is an exception: it only responds to topics containing product key `hEA7OEshlx`
and its real cloud-assigned device ID. See the README's compatibility table for the current
per-model state.

This identity is verified for one global CX7/J5 on firmware `v01.13.11.02`. Earlier reports in
issue #5 associated CX7 with `BYWBPqSxeC` and firmware `1.12.10.02`; that key did not answer
addressed probes on the verified robot, and remains an unresolved regional or platform variant.

---

## 2. Frame format

Every frame — in both directions — is a small binary header followed by a protobuf payload.

```
Byte 0     0x01                  Frame type constant
Byte 1     len(topic) + 2        Header length byte — MUST match or the robot disconnects
Byte 2     0x22 or 0x2a          0x22 = field 4 (request / broadcast)
                                 0x2a = field 5 (command response)
Byte 3     len(topic)            Topic length, uint8
Bytes 4..  topic                 UTF-8, no trailing NUL
Remainder  payload               Protobuf, may be empty
```

### The header byte

```python
header_byte = len(topic.encode("utf-8")) + 2
```

This is the total length of the protobuf field-4 TLV that wraps the topic: one tag byte, one
length byte, and the topic itself. Getting it wrong is the single most common way to have the
robot hang up on you, and it fails *silently* — the connection simply drops.

```python
def build_frame(topic: str, payload: bytes = b"") -> bytes:
    topic_bytes = topic.encode("utf-8")
    return bytes([0x01, len(topic_bytes) + 2, 0x22, len(topic_bytes)]) + topic_bytes + payload
```

### Response frames

Command responses come back as field 5 (`0x2a`) with an **empty topic**, so the header byte
is `2` and there is no topic to parse. The payload carries the result directly:

```
01 02 2a 00 08 01
│  │  │  │  └──┴── protobuf: field 1 = 1  (SUCCESS)
│  │  │  └──────── topic length = 0
│  │  └─────────── field 5 → this is a response
│  └────────────── header byte = 0 + 2
└───────────────── frame type
```

Because the topic is empty, responses are **not self-identifying**. You cannot tell which
command a response belongs to from the frame itself. Serialize your commands, or you will
mis-attribute results — this integration holds a lock across send-and-await for that reason.

Serializing is not enough on its own. A response can arrive *after* its command has timed
out (1.3 s late in #108), and the keepalive sends commands of its own that are answered too.
The client therefore records every request that is owed a response, in send order, and hands
each response to the oldest one still waiting. A timed-out command keeps its place for a
further 10 s so its late answer is discarded rather than returned to the next caller.

The robot also closes any socket **60 s after the last command it received** (close 1000
`Idle timeout`; websocket pings do not count). `status/app_status_heartbeat` resets that timer, is
never answered, and does not wake a docked robot, which is why the client sends it on every
keepalive tick (#113; measured on the X10 Pro and the Flow).

Not every command is answered. Measured on a Freo X10 Pro (`v01.03.10.03`, awake) and, with
identical results, on a Flow (AX12, `v01.08.03.07`, docked and idle; latencies 3-5 ms):

| Command | Responses | Latency |
|---|---|---|
| `status/app_status_heartbeat` | **none** | — |
| `common/active_robot_publish` (either form) | 1 | 4–9 ms |
| `common/notify_app_event` | 1 | 45 ms |
| `status/get_device_base_status` | 1 | 5 ms |

A five-command wake burst drew exactly four responses on both models. A heartbeat must not hold a place in
the order, or it would swallow the next real answer.

---

## 3. Topics

Topics are MQTT-style paths, and the same names are used on the cloud MQTT transport and the
local WebSocket transport. That equivalence is one of the more useful facts in this document:
anything the app does over the cloud is, in principle, expressible locally on a WebSocket
model. It was established by [@northwestsupra](https://github.com/northwestsupra)'s combined
capture (§9).

Full form:

```
/<product_key>/<device_id>/<category>/<message_type>
```

```
/QoEsI5qYXO/71c53f01c14f49088338863e147bb53c/clean/start_clean
 └─ product key                              └─ short topic
    (model)   └─ device id (32 hex chars)
```

The product key identifies the model (`QoEsI5qYXO` = AX12 Narwal Flow); the device ID is
per-robot. Both are returned by `common/get_device_info`, but there's a bootstrap problem —
you need the device ID to build a topic, and you need a topic to ask for the device ID. This
integration resolves it by cycling known product-key prefixes during the wake burst and
reading the device ID out of the first broadcast topic the robot emits. The CX7 never
broadcasts and ignores incorrectly addressed requests, so its cloud-assigned device ID must
be supplied before connecting.

### Result codes

Command responses carry a result code in field 1:

| Code | Name | Meaning |
|---|---|---|
| 1 | `SUCCESS` | Accepted |
| 2 | `NOT_APPLICABLE` | Cannot do this now — wrong state, or unsupported on this firmware |
| 3 | `CONFLICT` | Already doing it (e.g. recall while recalling) |
| 4 | *(unconfirmed)* | Reported as "not ready" on some newer firmware; not yet reproduced |

**`SUCCESS` means "frame accepted", not "did what you meant".** This distinction cost this
project roughly two months (§10). Query commands return data in field 1 rather than a code,
so treat a non-integer field 1 as a successful data response.

---

## 4. Sleep, wake, and keepalive

Most robots sleep aggressively. While awake they broadcast status every ~1.5 s; while asleep
they send nothing and ignore most commands — including map requests, which is the usual reason
rooms fail to appear in a fresh install. The CX7 never broadcasts and instead relies on
addressed polling, including `status/get_device_base_status`. Clients must treat successful
field5 responses as reachability for such models rather than waiting for a broadcast, renewing
broadcast subscriptions, or reconnecting when broadcasts do not arrive.

Working model:

- **Awake** — broadcasts every ~1.5 s. No broadcast for 15 s means it has gone back to sleep.
- **Wake burst** — `common/notify_app_event` ("app opened"), then
  `common/active_robot_publish` with a topic-subscription payload. Sent as a burst because
  neither is reliable alone.
- **Keepalive** — repeat every ~15 s to hold it awake; `status/app_status_heartbeat` and
  `developer/ping` also exist for this.
- **Subscription** — `common/active_robot_publish` carries a duration (this integration uses
  600 s) after which broadcasts stop even if the socket is still open.
  During a clean, a Flow on v01.09.06.07 broadcasts for only ~30 s (29.1-30.5 s measured)
  after each `active_robot_publish`, whatever the duration; heartbeat, `set_fan_level` and
  `get_device_base_status` do not restart broadcasts, but a re-subscribe does, including one
  sent inside a live window. The integration therefore renews every 20 s while a clean is
  active and leaves a docked robot alone
  ([#148](https://github.com/sjmotew/NarwalIntegration/issues/148),
  [#90](https://github.com/sjmotew/NarwalIntegration/issues/90)).

A live socket is therefore *not* evidence of a live data stream. Track broadcast age
separately from connection state.

---

## 5. Commands

Confirmed working on AX12 unless noted. Most take an **empty payload** — the topic is the
command.

### Common

| Topic | Effect |
|---|---|
| `common/yell` | Robot announces itself ("Robot is here") — used for `locate` |
| `common/get_device_info` | `{1: product_key, 2: device_id, 3: firmware}` |
| `common/get_feature_list` | 84 feature flags |
| `common/reboot` | Reboot |
| `common/shutdown` | Power off |

### Task control

| Topic | Effect |
|---|---|
| `task/pause` | Pause the current job |
| `task/resume` | Resume |
| `task/force_end` | Force stop |
| `task/cancel` | Cancel |

### Dock / supply

| Topic | Effect |
|---|---|
| `supply/recall` | Return to dock |
| `supply/wash_mop` | Wash mop pads |
| `supply/dry_mop` | Dry mop pads |
| `supply/dust_gathering` | Empty dust bin into the station |

### Cleaning

| Topic | Effect |
|---|---|
| `clean/start_clean` | **The real clean command.** Takes a `CleanTask` payload (§6) |
| `clean/plan/start` | Runs the plan **stored on the robot by the app**. Ignores your payload (§10) |
| `clean/easy_clean/start` | Quick clean |
| `clean/set_fan_level` | Suction — only applies while cleaning |
| `clean/set_mop_humidity` | Water level |
| `clean/current_clean_task/get` | Read back the task currently loaded — the key diagnostic tool (§11) |

### Map

| Topic | Response |
|---|---|
| `map/get_map` | ~80 KB, full map (§8) |
| `map/get_all_reduced_maps` | ~169 KB, every saved map |
| `map/get_editable_map` | Editor representation |

### Developer

| Topic | Effect |
|---|---|
| `developer/take_picture` | Single camera frame. **Refused (code 2) while docked; accepted while the robot is off the dock.** Measured on a Flow (fw v01.09.07.06) mid-clean, 2026-11-14: 30/30 accepted, 0.40 s mean round trip (0.35 to 0.65 s), about 2.4 frames/s sequential, 150 to 203 KB per frame. Every frame differs, the size is always a multiple of 16 and the entropy is 7.999 bits/byte: AES-CBC with a per-frame IV, almost certainly the first 16 bytes. The key is per device and held by the Narwal cloud ([#157](https://github.com/sjmotew/NarwalIntegration/issues/157)); no local topic returns it. A second WebSocket client from another IP can poll this while Home Assistant holds its own connection |
| `developer/get_robot_debug_image` | Cleartext carpet/planning debug PNGs |
| `developer/led_control` | Toggle the robot's LED |
| `developer/ping` | Ping/pong |

---

## 6. The clean command

`clean/start_clean` takes a `CleanTask`:

```
CleanTask {
  1: map_id                     // from get_map field 2.1 — NOT always 1
  2: [ CleanItem {              // repeated, one per zone
       1: ZoneOption { 1: type, 2: zone_id }   // type 1 = room, 2 = free rectangle, 3 = whole house (no zone_id, order 0)
       2: CleanParam { ... }                   // mode, fan, water, mop strength, passes
       3: order                                // execution order, 1-based
     } ]
  3: TaskOption { 1: 0, 5: 0 }  // app sends {1: 0, 5: 0}; {1: 1, 5: 0} with Freo Mind on (CX7, Discussion #164)
  5: task_type
  8: [ room_id ]                // excludedRoomIds, packed; only with a whole-house item
}
```

Notes that cost real debugging time:

- **`map_id` must be the robot's actual map id**, read from `get_map`. Hardcoding `1` happens
  to work on single-map households and is destructive elsewhere — a mismatched id has been
  observed to abort the job after ~1 s and clear the map selection in the Narwal app.
- **`clean/start_clean` works from the dock.** Sending it from an undocked STANDBY state has
  produced refusals on some firmware.
- **`ZoneOption` field 4 is not required.** It was reported as required on firmware
  v01.08.03.07; a capture of the app's own task on v01.09.05.01 shows the app omitting it.
  See [Corrections](#corrections-things-this-project-got-wrong).
- **`TaskOption` is not always empty.** Earlier captures showed it empty; on a CX7
  (v01.13.11.02, app 2.11.90, [Discussion #164](https://github.com/sjmotew/NarwalIntegration/discussions/164))
  the app sends `1a 04 08 00 28 00` (`{1: 0, 5: 0}`) and `{1: 1, 5: 0}` with "Freo Mind" on,
  with `CleanParam` tag 9 moving in step (`48 00` → `48 01`); the robot's own task readback then
  carries `1a 02 08 01`. Sending it empty still works.
- **A whole-house start from the app** uses `ZoneOption {1: 3}` with no zone id and order 0,
  and the robot's task readback lists every room (same capture).
- **Rooms can be left out of a whole-house task** with `CleanTask` field 8, a packed list of
  room ids next to a single `ZoneOption {1: 3}` item without order. The app's generated code
  names it `excludedRoomIds` (read by @Xento,
  [#257](https://github.com/sjmotew/NarwalIntegration/issues/257)).
  - Flow (v01.10.31.15), sent from Home Assistant with rooms 1 and 4 of 6 excluded: the
    readback lists the other four as room items with an order (3, 5, 2, 6), and keeps field 8.
    The task carried no order, so the robot planned it. The clean was stopped after the readback.
  - Flow, one complete vacuum-and-mop run with Freo Mind, rooms 2, 4 and 5 excluded: the
    readback and the clean report both list rooms 3, 6 and 1 in that order, and none of the 1,069
    trail points lies in an excluded room, although their doors were open.
  - Flow, the same rooms without Freo Mind, stopped right after the readback: same plan (3, 6, 1)
    and field 8 kept, with the sent settings unchanged in every room.
  - Flow 2 (v01.10.31.07), one run sent from a script, vacuum then mop with Freo Mind, rooms 3
    and 4 of 4 excluded: accepted, only rooms 1 and 2 were cleaned, room 2 first.
  - The app has not been seen to use the field. On the Flow it is absent from the readback of a
    room selection, a whole-house start, and whole-house starts with a drawn no-go zone. Rooms
    blocked by such a zone are left out of the plan without field 8. Excluding a whole room in
    the app has not been tested.
- **The pass count with Freo Mind varies.** In that Flow 2 run each room got 2 vacuum and 2 mop
  passes when 1 was sent. On the Flow, in vacuum-and-mop, 1 stayed 1, also in the complete run.
  Whether the model or the mode makes the difference is open.
- **The number of mop washes varies too.** The complete Flow run above washed the mop once before
  the first room and once after each of the three rooms. An earlier full clean of six rooms on the
  same robot had fewer washes than rooms.
- **Breaks of several minutes during a clean.** The Flow 2 run made no progress for about 6
  minutes after the vacuum phase and about 5 minutes between the two mopped rooms. These stalls
  are unexplained: the position was not logged. On the Flow, breaks of about 3.5 minutes were mop
  washes including the drive (three cases), which is a likely cause but not shown for the Flow 2.

### Verified against the app's own bytes

The strongest evidence available for this schema is a diff of our builder against a task
captured from the official app with matching settings, on the same firmware:

```
ours : 0a1c080112140a0408011003120a0804100418012003380318011a002804
app  : 0a1e080112160a0408011003120c08041004180120033803400218011a002804
                                                    ^^^^  CleanParam tag 8 = 2
```

Structurally identical. One field differs: `CleanParam` tag 8 = 2, which the app sends and we
never do. **Tag 8 is the coverage-precision setting** — 1 = *Standard*, 2 = *Meticulous* —
settled by a controlled capture pair on AX26 in which only that toggle moved and only the
byte `40 01` → `40 02` changed ([#70](https://github.com/sjmotew/NarwalIntegration/issues/70),
[#25](https://github.com/sjmotew/NarwalIntegration/issues/25)). The captured app task was
simply set to *Meticulous*.

---

## 7. Status broadcasts

### `status/robot_base_status` — primary state

Field names from the decompiled `BuilderInfo`; values live-validated where noted.

| Field | Meaning |
|---|---|
| 1 | `errorCode` (repeated; empty when healthy) |
| 2 | Battery %, **float32** |
| 3 | Nested task status — see below |
| 13 | Bound account UUID (string) |
| 20 | Dust box state (enum) |
| 21 | Dust bag state (enum) — *absent on AX12 v01.08.03.07* |
| 23 | Clean-water tank state (enum) |
| 24 | Sewage tank state (enum) |
| 25 | Device status code list |
| 26 | Active fan level |
| 29 | Active mop humidity |
| 35 | Station bag health %, float32 — *absent on AX12 v01.08.03.07* |
| 36 | Station bag health reset time (Unix seconds) — **unverified** |
| 38 | **Disputed** — `100` on every observation. Read as battery *design capacity* in one place and as curing-agent consumption % in another; see §11 |
| 39 | Station bag state (enum) — read `1` on a Flow 2 whose bag was reported full; see below |
| 41 | Detergent remaining % (`heavyDetergentRemainPercent`) — **not the level on a Flow 2**: `100` with the bottle empty; see below |
| 47 | Charging status (enum) |
| 48 | Running tasks, on a Flow and a Flow 2; see below |

Fields 20/21/35/36/38/39/41 are the consumables group — see [Consumables and station wear](#consumables-and-station-wear).

Field 3 sub-fields:

| Sub-field | Meaning |
|---|---|
| 3.1 | RobotTaskStatus.task (app task type, not necessarily the physical state) |
| 3.2 | `1` = paused (overlays the cleaning state) |
| 3.7 | `1` = returning to dock |
| 3.10 | Recall phase (1 = driving home, 2 = parking; 1 also observed seated) |
| 3.12 | Dock activity (2, 6 observed) |
| 3.18 | `4` = dust-bag drying on a Flow 2 (§11); `1` on CX7, where it is one of only two sub-fields present |

**Field 48 is a task list.** `48.1` is one entry, or a list. The number of an entry's
sub-field names the task: `5` clean, `10` dust-bag drying, `14` dust-cabinet disinfection,
`15` mop drying. `1: 1` marks a paused task, with a reason code in `2.1`. Reason `1` was a
pause from the user on a Flow (fw v01.09.06.07). A Flow 2 held dust-bag drying paused with
reason `3`, the app showing "Dust bag drying paused"
([#128](https://github.com/sjmotew/NarwalIntegration/issues/128)); what `3` means is unknown.
This project first read that paused entry as a detergent alert, which was wrong.

**A fault can ride in here instead of field 1** ([#212](https://github.com/sjmotew/NarwalIntegration/issues/212),
Freo 20, fw v01.10.21.06). A Freo 20 stuck mid-clean kept field 1 empty and paused the clean
task with `48.1[].2 = {1: 2, 2: 36765745, 3: "机器人被抱起悬空"}`: reason `2`, identity code
`0x02310031` (same `0x0231xxxx` family as the field 1 fault in #166), and a debug text that
reads roughly "robot lifted, wheels off the floor". The integration reads a paused entry
(`1: 1`) with a non-zero `2.2` and a reason other than `1` or `3` as a fault and turns the Error
sensor on, with `source: pause_reason`. Other reasons are not mapped yet; captures from low
battery or an empty tank pause would complete the table.

**Tank, bag and detergent readings on a Flow 2**
([#128](https://github.com/sjmotew/NarwalIntegration/issues/128), fw v01.09.09.05 to
v01.10.31.07). Fields 39 and 41 read `1` and `100` with the dock bag reported full and the
detergent bottle empty. Fields 23, 24, 39 and 41 did not move in downloads taken during
washing, drying and charging. Field 24 does report the sewage tank: `2` = full or removed.
No bag-full or detergent reading is known on the local connection. With the clean-water tank
removed, field 23 stayed `1` while docked and idle; one owner saw the clean-water sensor
report a problem for a moment as a clean started, which no download has captured.

**On the CX7 this message is close to useless as a state signal.** Field 3 is exactly
`{1: 19, 18: 1}` — none of 3.2, 3.7, 3.10 or 3.12 exist — and it did not change across 40 s
of polling while the robot physically drove back to its dock. It reported
`19` (TASK_COMPLETED) while driving and `2` (DOCKED_V2) moments after a clean was accepted,
and `is_docked` read `true` throughout, including while the robot was away from the dock.

It does eventually settle (the same robot later read `1` / STANDBY), so this is a lag rather
than a frozen field — which is worse to diagnose, because capabilities derived from it appear
and disappear. Clients should not gate commands on this message for non-broadcasting models;
send the command and let the robot refuse. Everything the predicates were blocking —
`clean/start_clean` with a room-and-mode CleanTask, `supply/recall`, `task/force_end` —
was accepted by the robot with `SUCCESS` in the same state.

**Task versus activity.** The app (2.13.90) calls field 3 `RobotTaskStatus`.
Diagnostics decode `app_task_labels` from the last raw base packet, not from
the integration's empirical `state.working_status`. A sleeping robot can
return cached data. Neither the task alone nor a single stale phase proves
that the robot is moving. See §11 for the CX7 observations.

| 3.1 | App task | Phase field | Integration interpretation |
|---|---|---|---|
| 1 | IDLE | 3.3 | STANDBY; use contact evidence for docking |
| 2 | SWEEP | 3.4 | DOCKED_V2 by default; ROOM_CLEAN (3) and confirmed off-dock REGION_CLEAN (4) become CLEANING_V2 (#124, #115) |
| 3 | MOP | 3.5 | CLEANING_V2; not every normalised 3 is a mop task |
| 4 | SWEEP_THEN_MOP | 3.7 | CLEANING; Flow 2: 9 room mopping, 2 return to wash, 4 auto wash |
| 5 | SWEEP_AND_MOP | 3.6 | CLEANING_ALT; not a fault code |
| 7 | BUILD_MAP | 3.9 | REMAPPING |
| 10 | RECALL | 3.10 | DOCKED legacy code; returning for 1 or 2 with independent off-dock evidence |
| 14 | WASH_AND_DRY_MOP | 3.12 | CHARGED legacy code; 4 = mop drying on Flow 2, not proof of full charge |
| 17 | COMPOSITE_CLEAN | 3.17 | CUSTOM_CLEANING |
| 19 | DUST_GATHERING | 3.18 | TASK_COMPLETED legacy code; 4 = station bag drying, 5 = sterilisation in the app |

The two additional cases (region sweep and standalone recall) require field
11 = 1 or 47 = 2 **in that packet**, without contrary contact or station
activity. This preserves the older seated 10/1 and charging 2/1 captures.
See [Discussion #164](https://github.com/sjmotew/NarwalIntegration/discussions/164)
and [#142](https://github.com/sjmotew/NarwalIntegration/issues/142).
3.18 values 2/3 are AUTO_RECALL/SELF_CHECK in the app; the empirical wash
mapping is unchanged pending matching device traces.

Values 2, 17 and 19 were each discovered when someone's log flooded with an unmapped value.
**No error value has ever been observed** — a robot fault cannot currently be represented.
If you can capture one (pick the robot up mid-clean), that's a genuinely useful contribution.

### `status/working_status` — metrics, not state

Names from the decompiled proto. This message reports *progress*, and reading state from it
is a mistake this project has made in both directions:

| Field | Meaning |
|---|---|
| 1 | `workingProgress`, float32 (0..1) |
| 2 | `coveredArea`, float32 — m² cleaned this session |
| 3 | `timeConsuming` — session elapsed seconds |
| 4 | `remainedTime` — seconds |
| 6 | `cleaningZoneId` — the room currently being cleaned |
| 8..17 | Station drying/sterilization/dust-bag timers. The cumulative counters (9/11/13/15/17) stay constant while idle — field 13 is `totalDryStationBagTime` (18000 = 5 h), once misread as cleaning area because 18000/10000 resembled a plausible 1.8 m² |

### `map/display_map` — live position

Sent every ~1.5 s while cleaning. Field 2 is a moving window rather than the
complete route: a live Freo X Ultra capture repeatedly carried 30 points, with
the next observed window sharing four points with the previous one. Consumers
must join exact overlapping coordinates if they want to retain the whole route.

| Field | Meaning |
|---|---|
| 1.1.1 / 1.1.2 | Robot X / Y — float32, **decimetres** |
| 1.2 | Heading — float32 radians, [-π, π] |
| 2 | Rolling trajectory window `{1: x_bytes, 2: y_bytes}` |
| 5 | Dock reference position (constant) |
| 7 | Cleaned-area overlay: `{1: width, 2: height, 3: zlib grid}` — *not* the house map |
| 10 | Timestamp, **milliseconds** since epoch |
| 12 | Active room list |

A `display_map` with position `(0.00, 0.00)` and `ts=0` means the robot has lost map context —
it is the signature of a job about to abort, not a robot at the origin.

### Other broadcasts

| Topic | Content |
|---|---|
| `upgrade/upgrade_status` | 2 status, 3 progress, 4 stage, 7 current firmware, 8 target firmware |
| `status/download_status` | OTA download state |
| `status/time_line_status` | Session timeline |
| `report/clean_report` | End-of-session summary: 3 elapsed, 6 start, 7 end, 12 detail, 33 end-reason string (localized) |
| `developer/planning_debug_info` | Bumper/cliff/mop-collision sensor debug |

A robot mid-OTA refuses commands it would normally accept. If `upgrade_status` and
`download_status` are chattering, `NOT_APPLICABLE` may mean "busy updating" rather than
anything about your payload.

### Consumables and station wear

Two sources, and they answer different questions.

**`consumable/get_consumable_info`** (queried, never broadcast) returns which parts want
attention — not how worn they are:

```
{1: ConsumableInfoPayload{
     1: maintainItems[],   // clean / check these
     2: replaceItems[]     // replace these
}}
```

Both lists are **packed repeated varints**. That matters more than it sounds: a decoder that
treats a repeated field as "an int, or a list of ints" gets neither — blackboxprotobuf hands
back a `str` whose code points are the values. A live capture from an AX12:

```
{'1': {'1': '\x04\x06\x08\n', '2': '\x03\x14'}}
   maintainItems = [4, 6, 8, 10]   wash ribs, universal wheel, side distance sensor, anti-winding brush
   replaceItems  = [3, 20]         side brush, station bag
```

An empty payload means nothing needs attention. **Do not confuse "parsed to nothing" with
"nothing to report"** — this project shipped exactly that bug, silently reporting healthy
consumables on a robot asking for six parts (§10).

`ConsumableMaintainItem`: 1 dust box, 2 dust filter, 4 wash ribs, 6 universal wheel,
7 cliff sensor, 8 side distance sensor, 9 water-tank sponge, 10 anti-winding brush,
11 smart-module sponge, 20 dust container.

`ConsumableReplaceItem`: 1 dust filter, 2 mop, 3 side brush, 4 clear-water filter,
5 roller brush, 6 detergent, 7 smart-module filter, 8 dust bag, 20 station bag,
21 silver ions, 22 curing agent, 23 heavy detergent, 24 inner dust box.

**Per-consumable remaining life % is believed cloud-only** — no local topic has produced it.
That claim is inherited rather than tested, and is listed in §11.

**`status/robot_base_status`** carries the numeric/station side: fields 20, 21, 23, 24, 35,
36, 38, 39, 41. Which of them a robot sends varies by model and firmware, and absence is
normal rather than an error — an AX12 on v01.08.03.07 omits 21 and 35 entirely, so a client
that assumes a dust-bag health score exists will render a permanently empty gauge. Report
absent fields as unknown; do not substitute zero.

---

## 8. Map data

`map/get_map` returns the full map under field 2.

| Field | Meaning |
|---|---|
| 2.1 | **Map id** — the value `CleanTask.map_id` needs |
| 2.3 | Resolution |
| 2.4 / 2.5 | Grid width / height |
| 2.6 | Coordinate transform: `6.1` = origin_y, `6.3` = origin_x. The app names it `border`: `{1: min y, 2: max y, 3: min x, 4: max x}` in world cells, so `6.2 - 6.1 + 1` is the height and `6.4 - 6.3 + 1` the width |
| 2.8 | **Dock position** `{1: {1: x, 2: y}, 2: heading}` — decimetres |
| 2.11 | Door segments — room pair + two endpoints, 23 observed |
| 2.12 | **Rooms** — see below |
| 2.13 | Historical trajectory `{1: x, 2: y}` |
| 2.17 | Entire map, gzip-compressed (~20 KB) |
| 2.2 | `mapVersion` — sent back in `map/operation` (§8.1) |
| 2.9 | **Forbidden zones** (`ForbiddenArea`, see §8.1) |
| 2.26 | **Carpets** (`Carpet`, see §8.2). Earlier read as room polygons; the app 2.13.90 schema and a Flow 2 map both show carpets |
| 2.32 | Furniture/annotations — type 14 doors, 2 furniture, 28 obstacles. Map-editor placed, **not** live detection |
| 2.33 | `editVersion` — bumped by map edits, sent back in `map/operation`. Earlier read as map area; diagnostics still label it `area` |
| 2.34 | Creation timestamp |
| 2.50 | Virtual walls (`VirtualWallData`) |
| 2.51 | No-carpet areas (`NoCarpetArea`) |

Use field 2.8 for the dock, not field 48 — field 48 is position history and is unreliable
for this.

### Rooms (field 2.12)

| Sub-field | Meaning |
|---|---|
| 1 | `room_id` — the value `ZoneOption.zone_id` takes |
| 2 | `RoomType` enum (0–15) |
| 3 | User-assigned name (UTF-8, empty if never named) |
| 4 | Category — 1 = room, 2 = utility/small space |
| 8 | Instance index, 1-based ("Bathroom 2") |

When field 3 is empty, the app derives the name from the `RoomType` enum. That mapping is
**model-independent** — the app's `MapEnginei18nConfiger.roomTypei18nKey(int)` takes only the
enum, no product key — and resolves through one shared `en-US.json`:

| 0 Room | 1 Master bedroom | 2 Secondary bedroom | 3 Living room |
|---|---|---|---|
| **4** Kitchen | **5** Bathroom | **6** Toilet | **7** Balcony |
| **8** Dining room | **9** Closet | **10** Corridor | **11** Study |
| **12** Kids' room | **13** Entertainment room | **14** Storage room | **15** Others |

### Coordinate transform

```
pixel = (value_dm * 10) / (resolution / 10) - origin
```

`display_map` reports decimetres; `get_map`'s dock field is decimetres; some other map fields
are centimetres. Mixing them silently puts the robot in the wrong room on a rendered map.

### 8.1 Map editing: `map/operation`

Read from the Android app 2.13.90 (`com.narwal.pita_global`, Flutter AOT, Dart 3.9.2). The
field numbers come from the protobuf `BuilderInfo` calls in the compiled Dart code
(`tools/dart_pb_schema.py` turns a [blutter](https://github.com/worawit/blutter) dump into the
list below). Checked on a Flow 2 (`iSuVlI1If2`, fw `v01.10.31.07`), docked, over the local
socket: `map/get_map`, `map/get_editable_map` and `config/get` decode as listed, and a forbidden
zone was added and deleted again with the requests below.

`map/operation` carries a list of edits for one map:

```
MapOperation.Request {
  1: mapId            // map field 2.1
  2: mapVersion       // map field 2.2
  3: editVersion      // map field 2.33
  4: [ MapOperationPayload ]   // repeated
  5: enableShowManualAddCarpet (bool)
  6: enableFloorPlanData (bool)
  7: mapRequestFormat  // 0 compressed grid, 1 contour
}
MapOperation.Response {
  1: result            // 1 success, 2 refused
  2: map               // the whole map after the edit (StaticMapPayload, as in get_map)
  3: editVersion       // current edit version, also when refused
  4: errorCode         // 1 UNMATCHED_EDIT_VERSION, 9 INVALID_ADD_FORBIDDEN_REGION, 14 OUT_OF_MAP_BORDER, ...
  5: unifiedErrorCode
}
```

**Take the edit version from `map/get_editable_map`, not from `get_map`.** The robot checks
field 3 against its own counter. On the Flow 2, `get_map` field 2.33 said 110 while the robot
expected 122, and the first request was refused with `{1: 2, 3: 122, 4: 1}`. The app reads it
the same way: `map/get_editable_map` with `{1: mapId}` answers `{1: 1, 2: map, 3: editVersion,
4: {1: maxRoomNums}}`. It answers `08 02` (refused) to an empty body. Each accepted edit raises
the version by one (122 → 123 → 124 here).

Example, adding forbidden zone 3 (vacuum and mop) as a rectangle from world (-7, -47) to
(29, -6) on map 1, map version 188, edit version 122:

```
08 01 10 bc 01 18 7a 22 3a 22 38 08 01 12 34
  0a 0a 0d 0000e0c0 15 0000c0c0     (-7, -6)
  0a 0a 0d 0000e841 15 0000c0c0     (29, -6)
  0a 0a 0d 0000e841 15 00003cc2     (29, -47)
  0a 0a 0d 0000e0c0 15 00003cc2     (-7, -47)
  10 03 18 03                       type 3, id 3
```

The reply was `{1: 1, 3: 123}` with the zone in map field 2.9. Deleting it is
`... 22 08 22 06 08 02 12 02 18 03` (operation 2, `ForbiddenArea {3: 3}`) with edit version 123.

`MapOperationPayload` is a oneof:

| Field | Operation |
|---|---|
| 1 | `RoomSegOperation` — split a room: 1 start point, 2 end point, 3 left room id, 4 right room id |
| 2 | `RoomMergeOperation` — 1 room id, 2 room id, 3 new room id |
| 3 | `RoomInfoOperation` — 1 `RoomInfo` (rename, type) |
| 4 | **`ForbiddenAreaOperation`** — 1 operation, 2 `ForbiddenArea` |
| 5 | `MapRotateOperation` — 1 angle |
| 6 | **`CarpetOperation`** (§8.2) |
| 7 | `SetMapNameOperation` — 1 name |
| 8 | `SetFurnitureOperation` — 1 operation, 2 furniture |
| 9 | `FloorPlanOperation` |
| 10 | `PetHeatAreaOperation` |
| 11 | `ThresholdOperation` |
| 12 | `SlopeOperation` |
| 13 | **`VirtualWallOperation`** — 1 operation (1 modify, 2 delete, 3 add), 2 `VirtualWallData {1: id, 2: start Point, 3: end Point}` |
| 14 | `NoCarpetAreaOperation` — 1 operation (1 add, 2 modify, 3 delete), 2 `NoCarpetArea {1: id, 2: [Grid]}` |

**Forbidden zones** (map field 2.9, `ForbiddenAreaOperation.operation`: 1 `SET`, 2 `DELETE`):

```
ForbiddenArea {
  1: [ Point {1: x, 2: y} ]   // float32 on the wire, world grid cells (same units as clean_zone)
  2: type      // 1 vacuum only, 2 mop only, 3 vacuum and mop
  3: id
  4: roomId
  5: mode      // 0 region, 1 whole room
}
```

The Flow 2 above holds one: `{1: [(-11,-34), (-6,-34), (-6,-48), (-11,-48)], 2: 3, 3: 2}`, a
vacuum-and-mop zone of 5 × 14 cells. World cells convert to the grid the camera uses with
`grid = world - origin` (field 2.6.3 / 2.6.1).

### 8.2 Carpets

Map field 2.26 is a list of carpets:

```
Carpet {
  1: id
  2: [ Grid {1: x, 2: y} ]   // int, world grid cells, outline
  3: center (Grid)
  4: carpetCleanOption      // per carpet, see below
  5: source                 // 0 ultrasonic, 1 set by user, 2 vision
  6: carpetModifyPolygon
  7: material               // 1 short pile, 2 long pile
  8: color
  9: isFullRoomCarpet
  10: enableDeepClean
  11: sideBrushCleanEnabled
}
```

`CarpetCleanOption`, with the app's own labels (`carpet_option_action_*` in its translations):

| Value | Name | App label | App explanation |
|---|---|---|---|
| 1 | `ACROSS` | "Cross the carpet without cleaning" | lifts the mop pads and crosses carpets instead of cleaning them |
| 2 | `PRESSURE` | "Clean" | |
| 3 | `IGNORE` | "Ignore it" | follows the current cleaning mode, as if there were no carpet |
| 4 | `AVOID` | "Avoid" | avoids carpets; suggested above 7 mm pile. Not allowed for a carpet in front of the dock exit |

The Flow 2 has two: id 4, 28 × 40 cells, option 2, source not set (detected), and id 2, a
runner, option 2, source 1 (drawn by the user). Id 4 matches the dense back-and-forth pattern the
robot drives on that carpet during a clean.

`CarpetOperation` (`MapOperationPayload` field 6):

| Field | Meaning |
|---|---|
| 1 | carpet id |
| 2 | `CarpetCleanOption` |
| 3 | operation: 0 set clean option, 1 add, 2 set (reshape), 3 delete |
| 4 | outline `[Grid]` |
| 5 | modified outline `[Grid]` |
| 6 | whole room |
| 7 | deep clean |
| 8 | side brush |
| 12 | room id |

**The global carpet setting lives in the config, not the map.** `config/set`
(`SetConfig.Request`) takes it as a single field, the same way `speechControlEnabled` is set in
[SEND-COMMAND.md](SEND-COMMAND.md). `config/get` answers with `GetConfig.Response.Config` under
field 2, and **the two messages are numbered differently**. Both columns below are read from
the app schema:

| Setting | `config/set` | `config/get` (2.x) | Values |
|---|---|---|---|
| `cleanCarpetEnabled` | 9 | 8 | bool |
| `carpetCleanOption` — robot-wide carpet behaviour | 15 | 15 | `CarpetCleanOption` |
| `carpetCleanCustomEnabled` — each carpet's own option wins | 16 | 16 | bool |
| `addCarpetCleanOption` — option for newly detected carpets | 17 | 17 | `CarpetCleanOption` |
| `carpetCleanPriorityOption` | 45 | 46 | 1 default, 2 carpets first |
| `carpetDeepCleanOption` | 46 | 47 | 1 off, 2 on |
| `carpetOptionAdapatStrategy` (sic) | 50 | 52 | 1 off, 2 smart |
| `carpetCleanSidebrushOption` | 51 | 53 | 1 off (`..._DISBALED` in the app), 2 on |
| `addCarpetDeepCleanOption` | 52 | 54 | 1 off, 2 on |

In `config/get`, 45 is `buildDateTime` (a string) and 51 is `stationLightCtrlType`. Neither is a
carpet field. The Flow 2 above answers `8: 1, 15: 2, 17: 2, 46: 2, 47: 2`: carpet cleaning on,
clean carpets, the same for new carpets, carpets first, deep clean on. 16 is absent there, so
per-carpet mode is off.

"Skip carpets for this clean" ([#193](https://github.com/sjmotew/NarwalIntegration/issues/193))
can be done in two ways:

- **One carpet:** `CarpetOperation {1: id, 2: option}` through `map/operation`, the app map
  editor's per-carpet setting (see below). Read the carpet's current option from map field
  2.26.4 first and set it back afterwards. This leaves the other carpets and the config
  alone.
- **All carpets:** `config/set` `78 04` (field 15 = `AVOID`) before the start and the previous
  value afterwards. Read `config/get` field 16 first. The field-15 route assumes 16 is off,
  as on the Flow 2 above. If 16 is set, each carpet's own option is expected to win; that case
  has not been tested. Then set the carpets one by one, or save 16, clear it with `config/set`
  field 16 and restore it afterwards.

On the Flow 2, `78 04` was answered `08 01`. Afterwards `config/get` showed three changes; the
robot had adjusted two related fields itself (`config/get` numbering):
- 15: 2 → 4
- 17 (option for new carpets): 2 → 4
- 8 (carpet cleaning on; `config/set` field 9): 1 → unset

`78 02` brought back the original reply byte for byte, including 8 and 17. Per carpet it is a
`CarpetOperation {1: id, 2: 4}` through `map/operation` (operation 0 is the default and is
left out). On the Flow 2, `... 22 06 32 04 08 04 10 04` set carpet 4 to `AVOID` (map field
2.26.4 read 4 in the reply), `10 01` to `ACROSS`, and `10 02` back. The app's map editor sets
carpets one by one this way. The robot-wide `config/set` field 15 is a separate setting, so a
single carpet can be crossed for one clean without touching the others.

---

## 9. Topic reference

Combined MQTT + WebSocket topic list contributed by
[@northwestsupra](https://github.com/northwestsupra) (issues #4, #5), merged from two
independent capture efforts. Direction is C→R (client to robot) or R→C.

Not all of these have been exercised locally. Rows this integration uses are marked ✓; the
rest are known-to-exist and unexplored — good starting points for anyone probing.

To probe a topic from Home Assistant without a second connection, use `vacuum.send_command`
(writes) or `narwal.get_topic_response` (reads); see [SEND-COMMAND.md](SEND-COMMAND.md).

| # | Path | Dir | Category | Used |
|---|---|---|---|---|
| 01 | `/common/yell` | C→R | Common | ✓ |
| 02 | `/common/yell/response` | R→C | Common | ✓ |
| 03 | `/common/reboot` | C→R | Common | ✓ |
| 04 | `/common/shutdown` | C→R | Common | ✓ |
| 05 | `/common/get_device_info` | C→R | Common | ✓ |
| 06 | `/common/get_device_info/response` | R→C | Common | ✓ |
| 07 | `/common/get_feature_list` | C→R | Common | ✓ |
| 08 | `/common/active_robot_publish` | C→R | Wake | ✓ |
| 09 | `/common/active_robot_publish/response` | R→C | Wake | ✓ |
| 10 | `/common/notify_app_event` | C→R | Wake | ✓ |
| 11 | `/task/pause` | C→R | Task | ✓ |
| 12 | `/task/pause/response` | R→C | Task | ✓ |
| 13 | `/task/resume` | C→R | Task | ✓ |
| 14 | `/task/resume/response` | R→C | Task | ✓ |
| 15 | `/task/force_end` | C→R | Task | ✓ |
| 16 | `/task/force_end/response` | R→C | Task | ✓ |
| 17 | `/task/cancel` | C→R | Task | ✓ |
| 18 | `/task/cancel/response` | R→C | Task | ✓ |
| 19 | `/supply/recall` | C→R | Dock | ✓ |
| 20 | `/supply/recall/response` | R→C | Dock | ✓ |
| 21 | `/supply/wash_mop` | C→R | Dock | ✓ |
| 22 | `/supply/wash_mop/response` | R→C | Dock | ✓ |
| 23 | `/supply/dry_mop` | C→R | Dock | ✓ |
| 24 | `/supply/dry_mop/response` | R→C | Dock | ✓ |
| 25 | `/supply/dust_gathering` | C→R | Dock | ✓ |
| 26 | `/supply/dust_gathering/response` | R→C | Dock | ✓ |
| 27 | `/clean/start_clean` | C→R | Cleaning | ✓ |
| 28 | `/clean/start_clean/response` | R→C | Cleaning | ✓ |
| 29 | `/clean/plan/start` | C→R | Cleaning | ✓ |
| 30 | `/clean/plan/start/response` | R→C | Cleaning | ✓ |
| 31 | `/clean/easy_clean/start` | C→R | Cleaning | ✓ |
| 32 | `/clean/easy_clean/start/response` | R→C | Cleaning | ✓ |
| 33 | `/clean/set_fan_level` | C→R | Cleaning | ✓ |
| 34 | `/clean/set_fan_level/response` | R→C | Cleaning | ✓ |
| 35 | `/clean/set_mop_humidity` | C→R | Cleaning | ✓ |
| 36 | `/clean/set_mop_humidity/response` | R→C | Cleaning | ✓ |
| 37 | `/clean/current_clean_task/get` | C→R | Cleaning | ✓ |
| 38 | `/clean/current_clean_task/get/response` | R→C | Cleaning | ✓ |
| 39 | `/config/get` | C→R | Config | |
| 40 | `/config/get/response` | R→C | Config | |
| 41 | `/config/set` | C→R | Config | |
| 42 | `/config/set/response` | R→C | Config | |
| 43 | `/config/volume/set` | C→R | Config | |
| 44 | `/config/volume/set/response` | R→C | Config | |
| 45 | `/consumable/get_consumable_info` | C→R | Consumable | |
| 46 | `/consumable/get_consumable_info/response` | R→C | Consumable | |
| 47 | `/consumable/reset_consumable_info` | C→R | Consumable | |
| 48 | `/consumable/reset_consumable_info/response` | R→C | Consumable | |
| 49 | `/schedule/clean_schedule/get` | C→R | Schedule | |
| 50 | `/schedule/clean_schedule/get/response` | R→C | Schedule | |
| 51 | `/map/get_map` | C→R | Map | ✓ |
| 52 | `/map/get_map/response` | R→C | Map | ✓ |
| 53 | `/map/get_all_reduced_maps` | C→R | Map | ✓ |
| 54 | `/map/get_all_reduced_maps/response` | R→C | Map | ✓ |
| 55 | `/map/get_editable_map` | C→R | Map | |
| 56 | `/map/get_editable_map/response` | R→C | Map | |
| 57 | `/map/display_map` | R→C | Map | ✓ |
| 58 | `/map/display_map/response` | R→C | Map | |
| 59 | `/status/working_status` | R→C | Status | ✓ |
| 60 | `/status/robot_base_status` | R→C | Status | ✓ |
| 61 | `/status/upgrade_status` | R→C | Status | |
| 62 | `/upgrade/upgrade_status` | R→C | Status | ✓ |
| 63 | `/status/download_status` | R→C | Status | ✓ |
| 64 | `/status/time_line_status` | R→C | Status | ✓ |
| 65 | `/status/app_status_heartbeat` | R→C | Status | ✓ |
| 67 | `/report/clean_report` | C→R | Report | |
| 68 | `/clean/report` | C→R | Report | |
| 69 | `/developer/ping` | C→R | Developer | ✓ |
| 70 | `/developer/take_picture` | C→R | Developer | ✓ |
| 71 | `/developer/take_picture/response` | R→C | Developer | ✓ |
| 72 | `/developer/led_control` | C→R | Developer | ✓ |
| 73 | `/developer/planning_debug_info` | R→C | Developer | |
| 74 | `/info/get_clean_time_line` | C→R | Status | |
| 75 | `/info/get_clean_time_line/response` | R→C | Status | |

Also observed but not in the table above: `/status/get_device_base_status` (C→R, full status
dump on demand) and `/developer/get_robot_debug_image` (C→R, cleartext carpet/planning PNGs).

### Answered locally, previously unexplored

Probed read-only against a CX7 on fw `v01.13.11.02`. All returned data. Sizes are the raw
response frame.

| Topic | Size | Content |
|---|---|---|
| `/developer/get_robot_info` | ~830 B | Labelled sections: device/product id, network (**including the Wi-Fi SSID and PSK in cleartext**, over the unauthenticated socket), per-component firmware, and a battery block: level, real level, health %, charge cycles, charge-time-remaining, current, voltage, temperature |
| `/common/upgrade/get_firmware_version` | ~350 B | Per-module firmware: robot mcu/ble/cpu, base-station mcu/ble/cpu, vision ai/cpu, plus sensor modules (`0220_SS_LD02`, `0220_SS_CH01`) |
| `/config/get` | ~175 B | Settings block. Field 2.1 = `70` (volume-shaped), 2.4.2/2.4.3 = `79200`/`28800` — a 22:00→08:00 do-not-disturb window in seconds — 2.3 = timezone, plus ~8 unmapped flags |
| `/region/get` | ~75 B | Timezone, UTC offset, country, city, and the robot's own wall clock |
| `/config/language/get_current_voice_info` | ~35 B | Language code, voice-pack version and pack id |
| `/info/get_clean_time_line` | ~330 B | Session timeline |
| `/consumable/get_consumable_info` | 6 B | Empty payload when nothing needs attention — the §10 trap, and a useful fixture for it |

### Silent on CX7

Requested and never answered, idle and mid-clean. Worth recording so nobody re-probes them
hoping to substitute for the missing broadcasts:

`status/working_status` · `map/display_map` · `status/point_navi_plan_traj` ·
`info/get_clean_progress_info` · `robot/status/get` · `robot/task/status/get` ·
`info/battery_info` · `schedule/clean_schedule/get` · `config/key_mapping/get` ·
`operate/conf/get` · `voice/get_voice_list` · all 27 `clean_system/*` topics

### Confirmed cloud-only

These exist as topics but do not serve data locally:

| Topic | Behaviour |
|---|---|
| `get_vision_image` | Returns `NOT_APPLICABLE` — object-detection images are cloud-processed |
| `get_dynamic_map` | Times out, no response |
| Shortcuts / scene presets | Cloud-managed via Alibaba Alink IoT REST, no local WS equivalent |

---

## 10. Corrections: things this project got wrong

Published deliberately. Every entry below was stated confidently, acted on, and later
contradicted by evidence — if you are building against this protocol, these are the traps.

### `clean/plan/start` is a plan-runner, not a clean command

From 2025 until July 2026 this project believed `clean/plan/start` was the room-clean command
and that `clean/start_clean` was wrong. It is the other way round. **`clean/plan/start`
discards your payload and runs the plan the Narwal app last saved on the robot** — and it
returns `SUCCESS` while doing so.

Four separate payload-schema "fixes" were shipped against that topic. Each one returned
`code=1` and changed nothing, because the bytes were never read. Users reported the wrong room
cleaning; we kept re-encoding the room list.

Three contributors independently reached the correct answer — [@jgus](https://github.com/jgus),
[@Sean-StarLabs](https://github.com/Sean-StarLabs) and [@sytchi](https://github.com/sytchi) —
on different hardware, before it was accepted.

**Lesson: when a command ACKs successfully but has no effect, verify the topic contract before
touching the payload.** A `SUCCESS` response is not evidence that the robot read your bytes.

### `ZoneOption` field 4 was never required

Reported as mandatory on firmware v01.08.03.07, and believed for three days, which delayed a
merge. A capture of the app's own clean task showed the app omitting field 4 entirely — and a
firmware that genuinely required it would break the official app. Treat "field X is required"
as a hypothesis until a capture of the app's traffic confirms it.

### The room-name table was wrong for everyone

A user reported that room labels differed on Flow 2. A per-model override map was added to fix
"the Flow 2 case". The real cause was that the shared `RoomType` table was misaligned from
index 5 for *every* model, and the override entrenched the error. Decompiling
`roomTypei18nKey(int)` showed it takes no model argument at all.

**Lesson: a device-specific symptom usually means the shared table is wrong for everyone.**

### Enum values discovered one bug report at a time

`WorkingStatus` values 2, 17 and 19 were each found when a user's log flooded with an unmapped
value — every discovery shipped after someone hit it. `ERROR` remains a placeholder. Ask
contributors holding an APK decode for the *complete* enum rather than mapping values
reactively.

### A parse failure that looked exactly like good news

`consumable/get_consumable_info` returns its `maintainItems` / `replaceItems` lists as packed
repeated varints, which blackboxprotobuf surfaces as a `str`. The parser accepted "an int, or a
list of ints", so `int('\x04\x06\x08\n')` raised, the exception was swallowed per-item, and both
lists came back empty. Empty means "nothing needs attention" — so a robot asking for six parts
was reported as perfectly healthy, for as long as the feature had existed.

Nothing looked broken from the outside, which is the point: the failure mode of a `try/except
continue` inside a decoder is a confident wrong answer. Two habits fall out of it —
**distinguish "parsed to nothing" from "reported nothing"**, and **check a decoder against a
device in a known-bad state**, since anything that returns empty looks correct on a healthy one.

---

## 11. Open questions

Concrete, and each one is answerable with a capture rather than an argument:

**How many suction levels exist — answered.** The app 2.7.92 proto carries five (`MUTE`,
`NORMAL`, `STRONG`, `DEEP`, `SUPER`, values 1–5). Its English resources label those values
Quiet, Standard, Strong, Super Powerful and Ultra Powerful. AX26 captures show its highest
available tier sending tag 2 = **4** (`DEEP`), with the tier below it sending 3 (`STRONG`), so
`SUPER` (5) is unreachable from that model's app UI
([#70](https://github.com/sjmotew/NarwalIntegration/issues/70)). A Flow 2 accepted a room-clean
payload containing tag 2 = **5** for every room and reported the same value from
`clean/current_clean_task` while cleaning, confirming that `SUPER` is a real device-supported
tier. The app's ordinary picker still presents values 1–4 and adds value 5 through a separate
optional `enableSuperLevel` path. The live `clean/set_fan_level` enum (`SweepFanLevel`) has no
`SUPER`; the app maps 5 down to `STRONG` there. The integration instead clamps a live level-5
request to `DEEP` (4), the highest tier that endpoint can represent, while retaining level 5
as the pending setting for the next task. Home Assistant select entities also advertise the
previous `Ultra` spelling beside `Ultra Powerful`: the select service validates options before
entity-level alias normalization, so keeping that option is required for existing automations.

**The error state — answered on one unit.** It is not a `WorkingStatus` value. On a Freo Z
Ultra (CX7, `hEA7OEshlx`, v01.13.11.02;
[Discussion #164](https://github.com/sjmotew/NarwalIntegration/discussions/164), @pdb0102,
captured on the cloud MQTT path, local repeat pending) a fault arrives in **`robot_base_status`
field 1** as a message `{1: code, 2: 2, 3: text}` — for example code `0x02310001`
(36765697), text "Robot Perception System Error!" — while field 3.1 keeps the job's value for a
few seconds and then goes to `{1: 1, 3: 2}`. Field 1 empties again within seconds. On
`status/time_line_status` the job closes with **1.5 = 7**, against `1` for a normal end and `9`
for a stop from the app. A second fault the same day (clean-water tank, `0x01010035`) arrived
the same way and was resumable with `task/resume`. The Error sensor now reads field 1 (#166)
and, from `status/time_line_status`, the closing entry (`1.2 == 6`): its `1.5` shows as the
sensor's `end_reason` attribute (`completed` / `fault` / `stopped_from_app`). Any non-closing
entry clears it. Cloud capture only; the fault itself has not been seen over port 9002.

**Pass count is two fields — answered.** `CleanParam` tag 5 is vacuum passes and tag 6 is
mop passes. Two app starts for the same room that differ only there show `28 02 30 01` against
`28 01 30 02`, and `clean/current_clean_task/get` echoes the split
([Discussion #164](https://github.com/sjmotew/NarwalIntegration/discussions/164), CX7
v01.13.11.02). The integration still exposes one control that sets both.

**Field 3 carries a different activity sub-field per work mode (one unit).** The same capture
shows 3.1 following the running job's mode and the activity sitting in a mode-specific
sub-field: vacuum only `{1: 2, 4: n}`, mop only `{1: 3, 5: n}`, vacuum and mop `{1: 5, 6: n}`,
vacuum then mop `{1: 4, 7: n}`. The 3.6 list in §7 and on
[#142](https://github.com/sjmotew/NarwalIntegration/issues/142) is therefore the vacuum-and-mop
column only, and the "2 while cleaning off the dock" (#124) and "5 while stuck" notes in §7
may be the same activity numbered differently per column. Matched to app screenshots for 3.7
(vacuum then mop): 14 self test, 13 leaving the dock, 7 vacuuming, 9 mopping, 2 returning to
wash the mop, 4 washing the mop, 6 returning to charge. For 3.4 (vacuum only), from event
order only: 8 self test, 12 auto-empty, 7 leaving the dock, 3 vacuuming, 4 working a drawn
zone, 6 driving home. Dock-side states seen: `{1: 14, 12: 4}` mop drying, `{1: 14, 12: 6}`
dust-cabinet disinfection, 3.18 = 4 dust-bag drying. **Field 11 = 3** read as "on the dock while
a job is in progress": 3 during every self test and for the whole of a mid-job recharge (10 % to
80 %), 2 when docked with no job, 1 off the dock. **Confirmed over the local socket on the
same unit** (second capture in the discussion, 2026-11-17): `status/get_device_base_status`
polled every 5 s through a vacuum-only job answered 48 of 48 times and showed the same field 3
and field 11 transitions the cloud saw, within seconds: `{1: 1, 3: 6}` on the dock, then
`{1: 2, 4: 8}` self test, `{1: 2, 4: 12}` auto-empty, `{1: 2, 4: 7}` leaving the dock,
`{1: 2, 4: 3}` vacuuming, `{1: 2, 4: 6}` driving home, `{1: 19, 18: 4}` and `{1: 14, 12: 6}` back
on the dock. Field 11 flipped 2 → 1 on leaving and back to 2 on docking. The fault block has
not yet been seen locally. Whether other models agree is the open question; a Flow capture of
the same four starts would settle it.

**Consumables — several, tracked together in
[#79](https://github.com/sjmotew/NarwalIntegration/issues/79).**

- *What is `base_status` field 38?* It reads `100` on every observation, and this project
  describes it as battery design capacity in one place and curing-agent consumption % in
  another. Both survive the data; one is wrong.
- *Is field 41 really detergent remaining?* The name `heavyDetergentRemainPercent` comes from
  the decompiled app. It has only ever been observed as `100`, and a Flow 2 with an empty
  bottle still reads `100` (§7), so not on that model. A capture from another model with a
  visibly low cartridge would settle the rest.
- *Are per-consumable life percentages truly cloud-only?* The app shows them; no local topic
  has produced them. The claim is inherited, not tested.
- *Which models send fields 21 and 35?* Absent on AX12 v01.08.03.07. One data point is not a
  rule, and clients currently render a permanently empty dust-bag gauge because of it.
- *Are the tank/box/bag enum thresholds right?* We treat `1` as OK and `>= 2` as attention by
  inference from enum ordering. [#77](https://github.com/sjmotew/NarwalIntegration/issues/77)
  suggests at least one model disagrees.

**`/info/get_clean_time_line` — probed (CX7).** It returns the **whole timeline of the last job
as a list**, the same entries with the same timestamps that `status/time_line_status` pushes one
by one over the cloud, including the closing entry with the end reason (`1.2 = 6`, `1.5 = 1`
for a normal end; see the fault paragraph above for `7`)
([Discussion #164](https://github.com/sjmotew/NarwalIntegration/discussions/164), second
capture). On a model that does not broadcast, polling it once after a job is a local way to
get the end reason.

**Unexplored topics.** `/schedule/clean_schedule/get`, `/config/get` and `/config/volume/set`
are known to exist and have never been probed locally.
`/consumable/get_consumable_info` **has** now been probed — see §7.

---

## 12. Contributing captures

The highest-value contribution is a capture of what the **official app** sends, because it
settles arguments that reasoning cannot. The method needs no packet capture and was worked out
by [@ken99999](https://github.com/ken99999):

1. **Disable the Home Assistant config entry.** The robot allows one connection per IP and will
   close yours otherwise.
2. Set the option you're testing **in the Narwal app** and start a clean from the app.
3. Call `clean/current_clean_task/get` from a local script and record the raw response.
4. Change exactly one setting, repeat, and diff.

Post **raw hex**, not your decoding. Field names in this protocol have been misread more than
once, including in this document's history — the bytes survive a bad interpretation, a summary
doesn't.

Also valuable:

- **`nmap -p 9002 <robot_ip>`** on any model not in the README's compatibility table
- **A robot fault captured live** — pick the robot up mid-clean and record `robot_base_status`
- **A complete enum decode** from the APK, rather than individual values

Corrections to this document are welcome as issues or PRs. If something here contradicts what
your hardware does, your hardware is right.

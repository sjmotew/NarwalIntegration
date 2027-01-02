"""Read saved plans, starting only the independently confirmed current one."""

from __future__ import annotations

from homeassistant.exceptions import HomeAssistantError

from .coordinator import can_start_cleaning
from .narwal_client.const import TOPIC_CMD_PLAN_START
from .narwal_client.models import _wire_fields


def parse_plans(raw: bytes) -> list[dict]:
    """GetCleanPlans and GetCurPlan share result (1) and plan (2)."""
    fields = _wire_fields(raw)
    if [v for k, w, v in fields if k == 1 and w == 0] != [1]:
        raise ValueError("plan query refused")
    plans = []
    seen = set()
    for k, w, v in fields:
        if k != 2:
            continue
        if w != 2 or not isinstance(v, bytes):
            raise ValueError("malformed plan")
        row = _wire_fields(v)
        numbers = {n: x for n, t, x in row if t == 0}
        pid = numbers.get(1)
        if not pid or pid > 0x7FFFFFFF or pid in seen:
            raise ValueError("missing or ambiguous plan ID")
        seen.add(pid)
        name = next((x for n, t, x in row if n == 5 and t == 2), b"")
        plans.append(
            {
                "plan_id": pid,
                "map_id": numbers.get(2),
                "name": name.decode("utf-8", "replace"),
                "mode": numbers.get(3),
                "passes": numbers.get(7),
            }
        )
    return plans


async def read_plans(client, topic="clean/plan/get"):
    reply = await client.send_command(topic, timeout=8)
    try:
        return parse_plans(reply.raw_payload)
    except ValueError as err:
        raise HomeAssistantError("Invalid or unsupported Narwal plan response") from err


async def start_confirmed_plan(coordinator, plan_id: int, map_id: int):
    """Caller holds dock_action_lock; do not interrupt dock work or switch floors."""
    client = coordinator.client
    async with client._robot_start_lock:
        if not await coordinator.async_refresh_action_status() or not can_start_cleaning(
            client.state
        ):
            raise HomeAssistantError("Robot is not idle and docked")
        held = client.state.map_data
        if not held or held.map_id != map_id:
            raise HomeAssistantError("Selected map is not active")
        plans = await read_plans(client)
        selected = next(
            (p for p in plans if p["plan_id"] == plan_id and p["map_id"] == map_id), None
        )
        if not selected:
            raise HomeAssistantError("Unknown plan on the selected map")
        active = await client.fetch_map()
        if (active.map_id, active.created_at) != (map_id, held.created_at):
            raise HomeAssistantError("Active map changed")
        # PROTOCOL §10: some robots ignore the payload and run the stored plan.
        current = await read_plans(client, "clean/cur_plan/get")
        if current != [selected]:
            raise HomeAssistantError("Select this plan in the Narwal app first")
        if (
            client.state.map_data is not held
            or client._start_blocked()
            or not can_start_cleaning(client.state)
            or client.state.active_dock_task_keys
        ):
            raise HomeAssistantError("Robot status changed")
        payload = client._encode_varint_field(1, plan_id) + client._encode_varint_field(2, map_id)
        response = await client.send_command(TOPIC_CMD_PLAN_START, payload=payload, timeout=8)
        if not response.success:
            raise HomeAssistantError("Plan start not confirmed; check robot before retrying")
        client.state.assume_robot_clean()
        coordinator.record_accepted_clean_start({})
        await coordinator.async_clear_map_display_cache()
        coordinator.async_set_updated_data(client.state)

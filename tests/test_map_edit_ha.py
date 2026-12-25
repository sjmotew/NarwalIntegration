"""Camera attributes and actions built on map editing."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

import tests.ha_stubs

tests.ha_stubs.install()

from custom_components.narwal import map_edit_services  # noqa: E402
from custom_components.narwal.camera import (  # noqa: E402
    _build_carpets_attribute,
    _build_forbidden_zones_attribute,
)
from custom_components.narwal.carpet_select import (  # noqa: E402
    CARPET_OPTIONS,
    NarwalCarpetHandlingSelect,
)
from narwal_client.map_edit import CarpetCleanOption  # noqa: E402
from narwal_client.models import CommandResponse, MapData  # noqa: E402
from tests.test_map_edit import FLOW2_MAP_PAYLOAD  # noqa: E402


def _map() -> MapData:
    return MapData.from_response({"2": FLOW2_MAP_PAYLOAD})


class TestCameraAttributes:
    def test_carpets_in_map_grid(self) -> None:
        carpets = _build_carpets_attribute(_map())
        # world x 21..48 / y -91..-52 minus origin (-42, -139)
        assert carpets[4]["x0"] == 63 and carpets[4]["x1"] == 90
        assert carpets[4]["y0"] == 48 and carpets[4]["y1"] == 87
        assert carpets[4]["option"] == 2
        assert carpets[2]["user_drawn"] is True

    def test_forbidden_zones_in_map_grid(self) -> None:
        zones = _build_forbidden_zones_attribute(_map())
        assert zones[2]["x0"] == 31 and zones[2]["x1"] == 36
        assert zones[2]["y0"] == 91 and zones[2]["y1"] == 105
        assert zones[2]["blocks"] == 3

    def test_no_map_features_no_attributes(self) -> None:
        assert _build_carpets_attribute(MapData()) == {}
        assert _build_forbidden_zones_attribute(MapData()) == {}


def _entity(map_data: MapData) -> MagicMock:
    entity = MagicMock()
    entity._ensure_awake = AsyncMock()
    coordinator = entity.coordinator
    coordinator.client.state.map_data = map_data
    coordinator.dock_action_lock = MagicMock()
    coordinator.dock_action_lock.__aenter__ = AsyncMock()
    coordinator.dock_action_lock.__aexit__ = AsyncMock(return_value=False)
    coordinator.async_clear_map_display_cache = AsyncMock()
    return entity


class TestActions:
    async def test_set_forbidden_zone_picks_the_next_id(self) -> None:
        entity = _entity(_map())
        sent: list[list[bytes]] = []

        async def edit_map(operations):
            sent.append(operations)
            payload = dict(FLOW2_MAP_PAYLOAD)
            payload["9"] = [FLOW2_MAP_PAYLOAD["9"], {**FLOW2_MAP_PAYLOAD["9"], "3": 3}]
            entity.coordinator.client.state.map_data = MapData.from_response({"2": payload})

        entity.coordinator.client.edit_map = edit_map
        result = await map_edit_services.async_set_forbidden_zone(
            entity, [-7, -47, 29, -6], "vacuum"
        )
        assert result == {"zone_id": 3}
        assert len(sent) == 1 and len(sent[0]) == 1

    async def test_set_forbidden_zone_reports_an_edit_the_map_lacks(self) -> None:
        entity = _entity(_map())
        entity.coordinator.client.edit_map = AsyncMock()
        with pytest.raises(Exception, match="holds no forbidden zone 3"):
            await map_edit_services.async_set_forbidden_zone(entity, [0, 0, 5, 5])

    async def test_replace_unknown_zone_is_refused(self) -> None:
        # The robot would add a zone under an unknown id instead of refusing it.
        entity = _entity(_map())
        entity.coordinator.client.edit_map = AsyncMock()
        with pytest.raises(Exception, match="no forbidden zone 99"):
            await map_edit_services.async_set_forbidden_zone(
                entity, [0, 0, 5, 5], zone_id=99
            )
        entity.coordinator.client.edit_map.assert_not_awaited()

    async def test_replace_keeps_the_given_id(self) -> None:
        entity = _entity(_map())
        entity.coordinator.client.edit_map = AsyncMock()
        result = await map_edit_services.async_set_forbidden_zone(
            entity, [0, 0, 5, 5], "mop", zone_id=2
        )
        assert result == {"zone_id": 2}
        entity.coordinator.client.edit_map.assert_awaited_once()

    async def test_delete_unknown_zone_is_refused(self) -> None:
        entity = _entity(_map())
        entity.coordinator.client.edit_map = AsyncMock()
        with pytest.raises(Exception, match="no forbidden zone 9"):
            await map_edit_services.async_delete_forbidden_zone(entity, 9)
        entity.coordinator.client.edit_map.assert_not_awaited()

    async def test_carpet_option_defaults_to_every_carpet(self) -> None:
        entity = _entity(_map())
        entity.coordinator.client.edit_map = AsyncMock()
        await map_edit_services.async_set_carpet_option(entity, "avoid")
        [operations] = entity.coordinator.client.edit_map.await_args.args
        assert len(operations) == 2

    async def test_unknown_carpet_is_refused(self) -> None:
        entity = _entity(_map())
        entity.coordinator.client.edit_map = AsyncMock()
        with pytest.raises(Exception, match="no carpet 5"):
            await map_edit_services.async_set_carpet_option(entity, "avoid", [5])


class TestCarpetSelect:
    def _select(self) -> NarwalCarpetHandlingSelect:
        coordinator = MagicMock()
        coordinator.config_entry.data = {"device_id": "abc"}
        select = NarwalCarpetHandlingSelect(coordinator)
        select.async_write_ha_state = MagicMock()
        return select

    def test_options(self) -> None:
        assert list(CARPET_OPTIONS) == ["cross", "clean", "ignore", "avoid"]
        assert CARPET_OPTIONS["avoid"] == CarpetCleanOption.AVOID == 4

    async def test_select_writes_and_reads_back(self) -> None:
        select = self._select()
        client = select.coordinator.client
        client.robot_awake = True
        client.set_carpet_clean_option = AsyncMock(return_value=CommandResponse(result_code=1))
        client.get_carpet_clean_option = AsyncMock(return_value=4)
        await select.async_select_option("avoid")
        assert client.set_carpet_clean_option.await_args.args[0] == 4
        assert select._attr_current_option == "avoid"

    async def test_startup_read_wakes_and_retries(self, monkeypatch) -> None:
        from custom_components.narwal import carpet_select

        monkeypatch.setattr(carpet_select, "READ_RETRY_DELAYS", (0.0, 0.0, 0.0))
        select = self._select()
        client = select.coordinator.client
        client.robot_awake = False
        client.wake = AsyncMock(return_value=True)
        client.get_carpet_clean_option = AsyncMock(side_effect=[TimeoutError(), 2])
        await select._async_read_option(wake=True)
        assert client.wake.await_count == 2
        assert select._attr_current_option == "clean"

    async def test_startup_read_gives_up_quietly(self, monkeypatch) -> None:
        from custom_components.narwal import carpet_select

        monkeypatch.setattr(carpet_select, "READ_RETRY_DELAYS", (0.0, 0.0))
        select = self._select()
        client = select.coordinator.client
        client.robot_awake = True
        client.get_carpet_clean_option = AsyncMock(side_effect=TimeoutError())
        await select._async_read_option(wake=True)
        assert client.get_carpet_clean_option.await_count == 2
        assert select._attr_current_option is None
        assert select._reading is False

    def test_coordinator_update_rereads_only_when_awake_and_due(self, monkeypatch) -> None:
        from custom_components.narwal import carpet_select

        select = self._select()
        select.hass = MagicMock()
        select.hass.async_create_task = MagicMock(side_effect=lambda coro: coro.close())
        monkeypatch.setattr(
            carpet_select.NarwalEntity, "_handle_coordinator_update", lambda self: None
        )
        client = select.coordinator.client
        client.robot_awake = False
        select._handle_coordinator_update()
        select.hass.async_create_task.assert_not_called()
        client.robot_awake = True
        select._handle_coordinator_update()
        assert select.hass.async_create_task.call_count == 1
        select._last_read = carpet_select.time.monotonic()
        select._handle_coordinator_update()
        assert select.hass.async_create_task.call_count == 1

    async def test_refusal_raises(self) -> None:
        select = self._select()
        client = select.coordinator.client
        client.robot_awake = True
        client.set_carpet_clean_option = AsyncMock(return_value=CommandResponse(result_code=2))
        with pytest.raises(Exception, match="refused"):
            await select.async_select_option("avoid")


def test_camera_redraws_after_a_map_edit() -> None:
    """A carpet or zone edit keeps the map placement but bumps the edit version."""
    import inspect

    from custom_components.narwal import camera

    source = inspect.getsource(camera)
    assert source.count('getattr(static_map, "edit_version", 0)') == 2

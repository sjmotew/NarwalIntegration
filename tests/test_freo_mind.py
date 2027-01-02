"""Regression tests for the app-captured Flow 2 Freo Mind payload."""

from __future__ import annotations

import blackboxprotobuf
import pytest

from narwal_client.client import NarwalClient, RoomCleanSettings
from narwal_client.const import (
    CleaningRoute,
    FanLevel,
    MopHumidity,
    MopStrengthLevel,
    WorkMode,
)


@pytest.mark.parametrize(
    "freo, expected",
    [
        (False, "1220080312180a0408011004120e080510021801200228013001400118011a002803"),
        (True, "12240803121a0a040801100412100805100218012002280130014001480118011a0208012803"),
    ],
)
def test_freo_capture(freo: bool, expected: str) -> None:
    client = NarwalClient("127.0.0.1")
    payload = client._build_start_clean_payload(
        [4],
        3,
        work_mode=WorkMode.VACUUM_THEN_MOP,
        route=CleaningRoute.STANDARD,
        freo_mind=freo,
    )
    actual, _ = blackboxprotobuf.decode_message(payload)
    captured, _ = blackboxprotobuf.decode_message(bytes.fromhex(expected))
    assert actual["1"] == captured["2"]


def test_freo_defaults_to_verified_standard_route() -> None:
    client = NarwalClient("127.0.0.1")
    settings = {"work_mode": WorkMode.VACUUM_THEN_MOP, "freo_mind": True}
    implicit = client._build_start_clean_payload([4], 3, **settings)
    explicit = client._build_start_clean_payload([4], 3, route=CleaningRoute.STANDARD, **settings)
    assert implicit == explicit


@pytest.mark.parametrize(
    "rooms, mode",
    [
        ([], WorkMode.VACUUM_THEN_MOP),
        ([4], WorkMode.VACUUM_AND_MOP),
        ([4, 5], WorkMode.VACUUM_THEN_MOP),
    ],
)
def test_freo_rejects_unverified_modes_and_room_counts(rooms, mode) -> None:
    client = NarwalClient("127.0.0.1")
    with pytest.raises(ValueError, match="one room in vacuum-then-mop mode"):
        client._build_start_clean_payload(rooms, 3, work_mode=mode, freo_mind=True)


@pytest.mark.parametrize(
    "override",
    [
        {"fan": FanLevel.STRONG},
        {"water": MopHumidity.WET},
        {"mop_strength": MopStrengthLevel.HIGH},
        {"passes": 2},
        {"route": CleaningRoute.METICULOUS},
    ],
)
@pytest.mark.parametrize("per_room", [False, True])
def test_freo_rejects_non_nominal_settings(override, per_room: bool) -> None:
    client = NarwalClient("127.0.0.1")
    settings = {"work_mode": WorkMode.VACUUM_THEN_MOP, **override}
    kwargs = {"room_settings": {4: RoomCleanSettings(**settings)}} if per_room else settings
    with pytest.raises(ValueError, match="nominal settings and standard route"):
        client._build_start_clean_payload([4], 3, freo_mind=True, **kwargs)
    # The same parameters remain valid for normal room cleaning.
    client._build_start_clean_payload([4], 3, freo_mind=False, **kwargs)

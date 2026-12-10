import blackboxprotobuf
import pytest
from narwal_client.client import NarwalClient
from narwal_client.const import WorkMode, CleaningRoute

@pytest.mark.parametrize('freo,expected',[(False,'1220080312180a0408011004120e080510021801200228013001400118011a002803'),(True,'12240803121a0a040801100412100805100218012002280130014001480118011a0208012803')])
def test_freo_capture(freo,expected):
    c=NarwalClient('127.0.0.1')
    payload=c._build_start_clean_payload([4],3,work_mode=WorkMode.VACUUM_THEN_MOP,route=CleaningRoute.STANDARD,freo_mind=freo)
    actual,_=blackboxprotobuf.decode_message(payload)
    captured,_=blackboxprotobuf.decode_message(bytes.fromhex(expected))
    assert actual['1']==captured['2']

def test_freo_rejects_unverified_modes_and_multiple_rooms():
    c=NarwalClient('127.0.0.1')
    with pytest.raises(ValueError):
        c._build_start_clean_payload([4],3,freo_mind=True)
    with pytest.raises(ValueError):
        c._build_start_clean_payload([4,5],3,work_mode=WorkMode.VACUUM_THEN_MOP,freo_mind=True)

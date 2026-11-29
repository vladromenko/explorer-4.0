"""Late packets cannot revive released input or acquire a fresh control epoch."""
import pytest
from explorer4.sim.input_epoch import InputEpoch


def packet(value,sequence=0):
    return {'input_epoch':value.value,'sequence':sequence,'snapshot_monotonic_ns':value.clock()}


def test_out_of_order_duplicates_and_old_release_epoch_cannot_be_replayed():
    value=InputEpoch(clock=lambda:1_000_000_000)
    first=packet(value);value.accept(first);value.accept(packet(value,2))
    for stale in (first,packet(value,1),packet(value,2)):
        with pytest.raises(ValueError,match='reordered'):value.accept(stale)
    value.reset()
    with pytest.raises(ValueError,match='ownership'):value.accept(first)
    assert value.accept(packet(value))['protocol']=='epoch_v1'


@pytest.mark.parametrize('snapshot',[1,1_000_000_001,None,True])
def test_stale_future_and_non_integer_native_snapshot_cannot_drive(snapshot):
    value=InputEpoch(clock=lambda:1_000_000_000)
    with pytest.raises(ValueError,match='fresh'):value.accept({**packet(value),'snapshot_monotonic_ns':snapshot})
    assert value.sequence==-1

"""A release is scoped to controls actually held, without changing native input expiry."""
import pytest
from explorer4.sim.control_schema import active_channels,released_target


@pytest.mark.parametrize('mask',[[True],[-1],[9],[0,0],'0',[0.1],None])
def test_invalid_active_mask_cannot_name_unavailable_or_ambiguous_channels(mask):
    with pytest.raises(ValueError):active_channels({'active_channels':mask,'target':[0.]*9})


def test_legacy_inputs_keep_their_existing_full_measured_release_semantics():
    class Env:
        def neutral_action(self):return [1.,2.,3.,4.,5.,6.]
    assert active_channels({'target':[0.]*6}) is None
    assert released_target(Env(),None)==[1.,2.,3.,4.,5.,6.]


def test_active_mask_records_base_and_arm_indices_without_reinterpreting_units():
    assert active_channels({'active_channels':[0,3,8],'target':[0.]*9})==[0,3,8]
    assert active_channels({'active_channels':[],'target':[0.]*9})==[]


@pytest.mark.parametrize('target',[None,'1,2,3',3,{}])
def test_active_mask_rejects_a_missing_or_non_vector_target_before_input_acceptance(target):
    with pytest.raises(ValueError):active_channels({'active_channels':[0],'target':target})

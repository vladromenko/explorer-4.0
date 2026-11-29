"""Technical automation cannot enter human data or the REAL source vocabulary."""
from types import SimpleNamespace
import time
import numpy as np
import pytest
from explorer4.sim.recording_intent import intent,validate
from explorer4.recording import EpisodeWriter


def test_agent_check_and_unknown_default_are_explicitly_not_human_or_training_data():
    agent=intent({'actor':'codex_agent','capture_class':'TECHNICAL'})
    assert agent['recording_actor']=='codex_agent' and agent['command_source']=='technical_agent'
    assert agent['training_eligible'] is False and agent['task_outcome']=='unknown'
    assert intent({})['recording_actor']=='unknown'
    with pytest.raises(ValueError):intent({'actor':'codex_agent','capture_class':'HUMAN_DEMONSTRATION'})
    with pytest.raises(ValueError):intent({'actor':'unknown','capture_class':'SCRIPTED_EXPERT'})


def test_teacher_actor_comes_from_the_actual_controller_and_class_cannot_be_forged():
    result=intent({'actor':'codex_agent'},'scripted_expert')
    assert result['recording_actor']=='scripted_controller' and result['recording_trigger_actor']=='codex_agent'
    assert result['capture_class']=='SCRIPTED_EXPERT'
    validate(result)
    with pytest.raises(ValueError):validate({**result,'recording_actor':'human_operator'})
    with pytest.raises(ValueError):validate({**result,'training_eligible':True})


def writer(domain):
    value=EpisodeWriter.__new__(EpisodeWriter)
    value.domain=domain;value.camera='wrist';value.category='demonstration';value.cfg={'channels':['joint']}
    value.disk_checked_at=time.monotonic();value.command_source=None;value.initial_state=None;value.last_observation=-1
    return value


def sample(source):
    return {'images':{'wrist':{'image':np.zeros((2,2,3),dtype=np.uint8)}},'command_source':source,
            'observation.state':[0.],'action':[0.],'observation_timestamp_ns':1,
            'action_send_start_ns':1,'action_send_end_ns':1,'action_available_ns':1}


@pytest.mark.parametrize('source',['technical_agent','unknown'])
def test_extended_sources_are_simulation_only_and_still_cannot_change_inside_a_segment(source):
    with pytest.raises(ValueError,match='Unknown command source'):writer('real')._checked_sample(sample(source))
    value=writer('sim');_,recorded=value._checked_sample(sample(source));assert recorded==source
    with pytest.raises(ValueError,match='Finish the segment'):value._checked_sample(sample('human'))


@pytest.mark.parametrize('source',['human','policy','safety'])
def test_original_real_source_vocabulary_and_sample_validation_remain_valid(source):
    _,recorded=writer('real')._checked_sample(sample(source));assert recorded==source

"""Nonphysical concurrency fences for an owned manual-to-record transition."""
import threading
from types import SimpleNamespace
import pytest
from explorer4.lab_ros_guard import release_control


def operator(extra_stop=False):
    state=SimpleNamespace(operation=threading.Lock(),lock=threading.RLock(),generation=7,owner='ours',lease='fixture',stops=0)
    def stop(reason):
        state.stops+=1;state.generation+=2 if extra_stop else 1;state.owner=None;state.lease=None
    state.stop=stop
    return state


def test_owned_release_does_not_stop_a_foreign_owner_or_refresh_stop():
    native=operator()
    with pytest.raises(PermissionError):release_control(native,'foreign',7)
    with pytest.raises(PermissionError):release_control(native,'ours',6)
    assert native.stops==0
    result=release_control(native,'ours',7)
    assert native.stops==1 and result['expected_next_generation']==8 and native.generation==8


def test_concurrent_stop_cannot_be_refreshed_away_by_handover():
    native=operator(extra_stop=True)
    result=release_control(native,'ours',7)
    assert result['expected_next_generation']==8 and native.generation==9

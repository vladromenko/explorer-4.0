"""Only a known exited adapter process can release its stale simulator reservation."""
from types import SimpleNamespace
from unittest.mock import Mock
import urllib.error
import pytest
from explorer4 import lab_simulation as module


@pytest.fixture
def owned(monkeypatch):
    reservation=Mock();monkeypatch.setattr(module,'_reservations',{'shared':reservation})
    service=SimpleNamespace(process=SimpleNamespace(poll=lambda:0),request=Mock(),shutdown=Mock(),start=Mock(return_value={'paused':True}))
    return service,reservation


def test_crashed_owned_process_releases_its_reservation_without_restarting_or_losing_raw_capture(owned):
    service,reservation=owned;service.request.side_effect=urllib.error.URLError(ConnectionRefusedError())
    result=module.close('shared',service,None)
    assert result['closed'] and result['capture_recovery_required'] and result['reason']=='owned_worker_exited'
    reservation.close.assert_called_once();assert 'shared' not in module._reservations
    service.start.assert_not_called();service.shutdown.assert_not_called()


def test_a_different_live_server_is_preserved_even_after_the_old_owned_process_exited(owned):
    service,reservation=owned;service.request.return_value={'owner':None,'recording':False,'finalizing':False}
    with pytest.raises(PermissionError,match='original owner'):module.close('shared',service,None)
    reservation.close.assert_called_once();service.shutdown.assert_not_called()


def test_timeout_of_a_live_owned_process_keeps_its_writer_and_reservation(owned):
    service,reservation=owned;service.process.poll=lambda:None;service.request.side_effect=urllib.error.URLError(TimeoutError())
    with pytest.raises(urllib.error.URLError):module.close('shared',service,None)
    reservation.close.assert_not_called();service.shutdown.assert_not_called()


def test_missing_foreign_service_does_not_create_a_false_closed_acknowledgement(owned,monkeypatch):
    service,reservation=owned;monkeypatch.setattr(module,'_reservations',{})
    service.request.side_effect=urllib.error.URLError(ConnectionRefusedError())
    with pytest.raises(urllib.error.URLError):module.close('shared',service,None)
    reservation.close.assert_not_called();service.shutdown.assert_not_called()

"""Inert native Session routing: never construct a robot or invoke a real handoff."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock
import httpx
import pytest
from explorer4 import session as implementation, tank, tank_handoff, trials


@pytest.mark.parametrize('kind',['manual','policy','replay'])
def test_factory_manual_keeps_stock_owner_and_other_modes_keep_handoff(monkeypatch,kind):
    control=SimpleNamespace(expired=lambda:False,last_stop_reason=None,stop=Mock(),
                            stop_event=SimpleNamespace(is_set=lambda:True))
    source=SimpleNamespace(start=Mock(side_effect=InterruptedError('End inert test before motion')),close=Mock(return_value=[]))
    constructor=Mock(return_value=source)
    invoke=Mock()
    monkeypatch.setattr(implementation,'TankSource',constructor)
    monkeypatch.setattr(implementation,'ResourceLease',lambda *_:nullcontext())
    monkeypatch.setattr(implementation.catalog,'event',Mock())
    monkeypatch.setattr(tank_handoff,'invoke',invoke)
    monkeypatch.setattr(trials,'require_physical',Mock())
    monkeypatch.setattr(trials,'ReplayActions',Mock(return_value=SimpleNamespace(reset=Mock())))
    session=implementation.Session(control)
    session.autonomous=kind=='policy'
    session.trial_plan={'kind':'replay'} if kind=='replay' else None
    session._run('tank_dock','inert-session','inert-scene')
    assert constructor.call_args.kwargs['mode']==kind
    source.start.assert_called_once()
    source.close.assert_called_once()
    if kind=='manual':
        invoke.assert_not_called()
    else:
        invoke.assert_called_once_with('enter')


@pytest.mark.parametrize('kind',['manual','policy','replay'])
def test_factory_rejection_cannot_trigger_manual_factory_shutdown(monkeypatch,kind):
    calls=[]
    def route(request):
        calls.append(request.url.path)
        if request.url.path=='/health':
            return httpx.Response(200,json={'monotonic_ns':1})
        return httpx.Response(409,json={'detail':'Factory control must release hardware'})
    client=httpx.Client(base_url='http://inert',transport=httpx.MockTransport(route))
    monkeypatch.setattr(tank,'client',lambda:client)
    invoke=Mock()
    monkeypatch.setattr(tank_handoff,'invoke',invoke)
    source=tank.TankSource(SimpleNamespace(),mode=kind)
    with pytest.raises(RuntimeError,match='Factory control'):
        source.start(explicit_user_start=True)
    if kind=='manual':
        invoke.assert_not_called()
        assert calls.count('/session')==1
    else:
        invoke.assert_called_once_with('enter')
        assert calls.count('/session')==2
    client.close()

"""Failed native ownership transfers reconcile without opening physical devices."""
import ast
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

from fastapi import HTTPException
import pytest

from agents.rosmaster import handoff as native


@pytest.fixture
def ownership(tmp_path, monkeypatch):
    handoff=native.Handoff(tmp_path)
    services={name:name=='rosmaster-bridge.service' for name in native.SERVICES}
    saved={'boot_id':handoff.boot,'active':dict(services)}
    handoff.path.write_text(json.dumps(saved))
    state={'services':services,'owners':{'111'},'calls':[],'fail':None}
    def checked(action,*names):
        state['calls'].append((action,*names))
        if state['fail']==(action,*names):raise RuntimeError('fixture native service failed')
        for name in names:
            services[name]=action=='start'
            if name=='rosmaster-bridge.service':state['owners']={'111'} if action=='start' else set()
    def process(args,**kwargs):
        assert args==['fuser','/dev/ttyUSB0']
        return SimpleNamespace(returncode=0 if state['owners'] else 1,stdout=' '.join(state['owners']))
    monkeypatch.setattr(native,'active',lambda name:services.get(name,False))
    monkeypatch.setattr(native,'checked',checked)
    monkeypatch.setattr(native,'unit',lambda *args:SimpleNamespace(returncode=0,stdout='111\n'))
    monkeypatch.setattr(native.subprocess,'run',process)
    return handoff,state,saved


def acquire_function(ownership, monkeypatch, constructor):
    handoff,state,saved=ownership
    monkeypatch.setitem(sys.modules,'handoff',SimpleNamespace(Handoff=lambda _:handoff))
    monkeypatch.setitem(sys.modules,'runtime',SimpleNamespace(Runtime=constructor))
    source=Path(native.__file__).with_name('agent.py')
    node=next(node for node in ast.parse(source.read_text()).body if isinstance(node,ast.FunctionDef) and node.name=='acquire')
    node.decorator_list=[]
    scope={'runtime':None,'lock':threading.RLock(),'ROOT':handoff.root,'HTTPException':HTTPException}
    exec(compile(ast.Module(body=[node],type_ignores=[]),str(source),'exec'),scope)
    return scope


def test_explicit_acquire_reconciles_pending_snapshot_before_new_owner(ownership,monkeypatch):
    handoff,state,saved=ownership
    candidate=SimpleNamespace(start=lambda:None,wait_ready=lambda:None)
    scope=acquire_function(ownership,monkeypatch,lambda _:candidate)
    assert scope['acquire']()=={'acquired':True,'armed':False}
    assert scope['runtime'] is candidate
    assert json.loads((handoff.root/'handoff-last-restored.json').read_text())==saved
    assert json.loads(handoff.path.read_text())==saved
    assert not state['owners']
    assert state['calls'][0]==('stop',native.CAMERA)


def test_constructor_failure_restores_native_snapshot(ownership,monkeypatch):
    handoff,state,saved=ownership
    handoff.path.unlink()  # Isolate a fresh constructor failure from pending-state recovery.
    def broken(_):raise ValueError('fixture configuration failure')
    scope=acquire_function(ownership,monkeypatch,broken)
    with pytest.raises(HTTPException,match='fixture configuration failure'):scope['acquire']()
    assert scope['runtime'] is None and not handoff.path.exists()
    assert {name:state['services'][name] for name in native.SERVICES}==saved['active']
    assert state['owners']=={'111'}


def test_foreign_serial_owner_preserves_pending_snapshot_and_services(ownership,monkeypatch):
    handoff,state,saved=ownership
    state['owners']={'111','222'}
    def forbidden(_):raise AssertionError('Cannot construct competing owner')
    scope=acquire_function(ownership,monkeypatch,forbidden)
    with pytest.raises(HTTPException,match='Serial занят другим'):scope['acquire']()
    assert json.loads(handoff.path.read_text())==saved
    assert state['calls']==[]


def test_failed_native_restore_keeps_snapshot_and_does_not_acquire(ownership,monkeypatch):
    handoff,state,saved=ownership
    state['fail']=('start','rosmaster-bridge.service')
    def forbidden(_):raise AssertionError('Cannot construct owner after failed recovery')
    scope=acquire_function(ownership,monkeypatch,forbidden)
    with pytest.raises(HTTPException,match='fixture native service failed'):scope['acquire']()
    assert json.loads(handoff.path.read_text())==saved


def test_native_restore_requires_verified_original_service_states(ownership,monkeypatch):
    handoff,state,saved=ownership
    monkeypatch.setattr(native,'active',lambda _:False)
    def forbidden(_):raise AssertionError('Cannot construct owner without verified restoration')
    scope=acquire_function(ownership,monkeypatch,forbidden)
    with pytest.raises(HTTPException,match='Не все прежние службы восстановлены'):scope['acquire']()
    assert json.loads(handoff.path.read_text())==saved


def test_other_boot_snapshot_is_untouched_by_recovery(ownership):
    handoff,state,saved=ownership
    saved['boot_id']='another-boot'
    handoff.path.write_text(json.dumps(saved))
    assert not handoff.recover_pending()['restored']
    assert json.loads(handoff.path.read_text())==saved and not state['calls']


def test_live_runtime_is_never_reconciled_or_replaced(ownership,monkeypatch):
    handoff,state,saved=ownership
    scope=acquire_function(ownership,monkeypatch,lambda _:None)
    scope['runtime']=SimpleNamespace(status=lambda:{'existing':'native owner'})
    assert scope['acquire']()=={'acquired':True,'status':{'existing':'native owner'}}
    assert not state['calls'] and json.loads(handoff.path.read_text())==saved

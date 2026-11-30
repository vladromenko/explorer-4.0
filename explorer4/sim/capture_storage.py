"""Verified interactive spools using the existing native start/finalization reserves."""
import json
import shutil
import subprocess
from explorer4.paths import DATA
from explorer4.data_safety import START_FREE,FINALIZE_RESERVE


def volume(path,expected,minimum):
    if not path.is_dir():raise ValueError('Simulation storage is absent; restore its configured volume')
    result=subprocess.check_output(['findmnt','--json','--target',str(path),'-o','TARGET,UUID,FSTYPE'],text=True)
    entry,=json.loads(result)['filesystems']
    if not expected or entry.get('uuid')!=expected:raise ValueError('Simulation destination volume identity changed')
    free=shutil.disk_usage(path).free
    if free<minimum:raise ValueError('Native simulation storage reserve reached; existing data is retained')
    return {'uuid':expected,'mountpoint':entry['target'],'filesystem':entry['fstype'],'free_bytes':free}


def prepare():
    config=DATA/'configs/simulation-storage.json'
    if not config.is_file():raise ValueError('Configure the approved native simulation spool before recording')
    policy=json.loads(config.read_text())
    if policy.get('schema')!='native.simulation.storage.v1':raise ValueError('Unsupported simulation storage configuration')
    spool_root=DATA/'checkpoints';output=DATA/'datasets/sim'
    source=volume(spool_root,policy['spool_uuid'],START_FREE)
    volume(output,policy['output_uuid'],FINALIZE_RESERVE)
    parent=spool_root/'sim-staging';parent.mkdir(exist_ok=True)
    volume(parent,policy['spool_uuid'],START_FREE)
    return parent,{'schema':'native.simulation.storage.v1','spool_uuid':source['uuid'],
                   'output_uuid':policy['output_uuid'],'start_reserve_bytes':START_FREE,'finalize_reserve_bytes':FINALIZE_RESERVE}


def capture(root,receipt):
    volume(root,receipt['spool_uuid'],FINALIZE_RESERVE)
    volume(DATA/'datasets/sim',receipt['output_uuid'],FINALIZE_RESERVE)


def finalization(meta):
    receipt=meta.get('storage_receipt')
    if receipt is not None:
        if receipt.get('schema')!='native.simulation.storage.v1':raise ValueError('Unknown simulation storage receipt')
        volume(DATA/'datasets/sim',receipt['output_uuid'],FINALIZE_RESERVE)

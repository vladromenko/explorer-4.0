"""Resume validation of an authoritative native save instead of creating another writer."""
import json
import re
from pathlib import Path
from explorer4 import catalog
from explorer4.paths import DATA
from explorer4.fleet_config import atomic_write


def candidates(meta):
    with catalog.connect() as db:
        return [dict(row) for row in db.execute(
            'SELECT * FROM episodes WHERE profile=? AND session=? AND scene=?',
            (meta['profile'],meta['session'],meta['scene']))]


def checked(row,meta):
    root=Path(row['dataset']).resolve()
    if not root.is_relative_to((DATA/'datasets/sim').resolve()):raise ValueError('Native save is outside simulation storage')
    if not re.fullmatch('[a-f0-9]{32}',row['id']):raise ValueError('Invalid native episode identity')
    expected=(meta['profile'],meta['session'],meta['scene'],meta['frames'])
    if tuple(row[key] for key in ('profile','session','scene','frames'))!=expected:
        raise ValueError('Native save does not match the retained capture')
    raw=json.loads((root/'provenance.json').read_text());hardware=raw['hardware']
    if raw.get('domain')!='sim' or hardware.get('lineage')!=meta['lineage'] or hardware.get('model')!=meta['model']:
        raise ValueError('Native save lineage/model does not match the retained capture')
    for key in ('capture_class','recording_actor','simulation_world_id','timeline_id'):
        if hardware.get(key)!=meta.get(key):raise ValueError('Native save provenance mismatch: '+key)
    return row['id']


def saved(root,meta):
    claims=[json.loads(path.read_text())['episode_id'] for path in
            (root/'native-saved.json',root/'imported.json') if path.is_file()]
    if len(set(claims))>1:raise ValueError('Conflicting saved native episode receipts; preserve for review')
    rows=candidates(meta)
    if len(rows)>1:raise ValueError('Multiple native saves match this capture; preserve for review')
    if not rows:
        if claims:raise ValueError('Saved native episode is absent from the authoritative catalog')
        return None
    ident=checked(rows[0],meta)
    if claims and claims[0]!=ident:raise ValueError('Saved native receipt disagrees with the catalog')
    atomic_write(root/'native-saved.json',{'episode_id':ident,'domain':'sim','authoritative_catalog':True})
    return ident

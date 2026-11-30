"""Read-only common-interface receipts for the existing finalized native episodes."""
import itertools
import json
import re
from fastapi import HTTPException
from .paths import DATA


def files(ident):
    if not re.fullmatch('[a-f0-9]{32}',ident):raise HTTPException(404)
    from .viewer import episode_files
    return episode_files(ident)


def receipt(ident):
    row,root=files(ident)
    provenance=json.loads((root/'provenance.json').read_text())
    path=DATA/'validation'/('episode-'+ident+'.json')
    validation=json.loads(path.read_text()) if path.is_file() else {'readback':'not_available'}
    return {'episode':row,'provenance':provenance,'validation':validation,'read_only':True,
            'video_path':'/api/episodes/'+ident+'/video'}


def samples(ident,offset=0,limit=120):
    if not 0<=offset or not 1<=limit<=240:raise HTTPException(422,'Invalid bounded playback window')
    row,root=files(ident)
    with (root/'research.jsonl').open() as stream:
        rows=[json.loads(line) for line in itertools.islice(stream,offset,offset+limit)]
    return {'episode_id':ident,'offset':offset,'total':row['frames'],'samples':rows,'read_only':True}


def install(app):
    from .sim.shared_receipts import install as install_shared
    install_shared(app)
    @app.get('/api/lab/episodes/{ident}')
    def episode(ident:str):return receipt(ident)

    @app.get('/api/lab/episodes/{ident}/samples')
    def window(ident:str,offset:int=0,limit:int=120):return samples(ident,offset,limit)

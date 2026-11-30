"""Runs in the existing LeRobot environment; simulation domain is mandatory."""
import json
import sys
import time
import fcntl
import itertools
from pathlib import Path
import cv2
from explorer4.paths import DATA
from explorer4.recording import EpisodeWriter
from explorer4.validation import validate


def ingest(root,review=None):
    root=Path(root).resolve()
    if not any(root.is_relative_to(parent.resolve()) for parent in (DATA/'staging/sim', DATA/'checkpoints/sim-staging')):
        raise ValueError('Not an Explorer simulation spool')
    with (root/'.native-import.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as error:raise ValueError('This capture already has a native importer') from error
        if (root/'group.json').is_file():
            from .recovery import group
            return group(root,review)
        return import_locked(root,review)


def import_locked(root,review):
    meta=json.loads((root/'manifest.json').read_text())
    if isinstance(review,dict) and review.get('recovery_schema'):
        from .recovery import metadata,capture
        meta=capture(root,metadata(root),review)
    if meta['domain']!='sim' or meta['frames']<1:
        raise ValueError('Empty or invalid simulation capture')
    if meta.get('capture_state')=='incomplete':raise ValueError('Interrupted capture retained; explicitly reconcile its boundary before native import')
    if meta.get('segment_role')=='fleet_correction':
        from explorer4.fleet_corrections import validate as validate_fleet
        if review is None:raise ValueError('Fleet correction requires explicit review')
        validate_fleet(root,review);meta.update(training_eligible=True,review=review)
    if meta.get('segment_role')=='bounded_correction':
        from explorer4.branch_corrections import validate_review
        validate_review(root,review or {})
        meta.update(training_eligible=True,review=review)
    if meta.get('segment_role')=='noise_demonstration':
        from explorer4.noise_demonstrations import validate_review
        validate_review(root,review or {});meta.update(training_eligible=True,review=review)
    elif meta.get('training_label') is not None:raise ValueError('Unexpected expert target override')
    from .recording_intent import validate as validate_intent
    validate_intent(meta)
    from .import_recovery import saved
    ident=saved(root,meta)
    if ident is None:ident=write_native(root,meta)
    result=validate(ident,domain='sim')
    from explorer4.fleet_config import atomic_write
    atomic_write(root/'imported.json',result)
    return result


def write_native(root,meta):
    from .capture_storage import finalization
    finalization(meta)
    writer=EpisodeWriter(meta['profile'],meta['session'],meta['scene'],
                         category='correction' if meta.get('segment_role') in {'bounded_correction','fleet_correction','noise_demonstration'} else 'demonstration',domain='sim',training_label=meta.get('training_label'),task=meta.get('task'))
    add_samples(root,meta,writer)
    finalization(meta)
    ident=writer.finish(meta['outcome'],meta)
    from explorer4.fleet_config import atomic_write
    atomic_write(root/'native-saved.json',{'episode_id':ident,'domain':'sim','authoritative_catalog':True})
    return ident


def add_samples(root,meta,writer):
    from .capture_storage import finalization
    from .recovery import window
    stop=window(meta)
    checked=0.
    with (root/'samples.jsonl').open() as stream:
        for line in itertools.islice(stream,stop):
            if time.monotonic()-checked>.5:
                finalization(meta);checked=time.monotonic()
            sample=json.loads(line);filename=(root/sample.pop('image_path')).resolve()
            if filename.parent!=root:raise ValueError('Invalid frame path')
            bgr=cv2.imread(str(filename))
            if bgr is None:raise ValueError('Missing simulator image')
            sample['images']={meta['camera']:{**sample.pop('camera'),'image':cv2.cvtColor(bgr,cv2.COLOR_BGR2RGB)}}
            writer.add(sample)


if __name__=='__main__':
    print(json.dumps(ingest(sys.argv[1])))

"""Continuity review of saved diagnostic observations; never a training/motion permit."""
import hashlib
import json
import time

GAP_REVIEW_NS=1_500_000_000  # Three nominal read-only hub poll periods, not camera FPS.
SCHEMA='explorer.sensor-quality.v1'


class Quality:
    def __init__(self):
        self.streams={};self.hashes={}

    def observe(self, topic, message, received_ns):
        if topic.rsplit('/',1)[-1] not in ('rgb','depth','scan','scan_rear'):return
        stamp=message.header.stamp.sec*10**9+message.header.stamp.nanosec
        row=self.streams.setdefault(topic,{'count':0,'frame_ids':set(),'source_regressions':0,'log_regressions':0,'source_duplicates':0,
            'first_source_ns':stamp,'first_log_ns':received_ns,
            'source_max_gap_ns':0,'log_max_gap_ns':0,'source_missing':0})
        if row['count']:
            source_delta=stamp-row['last_source_ns'];log_delta=received_ns-row['last_log_ns']
            row['source_regressions']+=int(source_delta<0);row['log_regressions']+=int(log_delta<0)
            row['source_duplicates']+=int(source_delta==0)
            row['source_max_gap_ns']=max(row['source_max_gap_ns'],source_delta)
            row['log_max_gap_ns']=max(row['log_max_gap_ns'],log_delta)
        row.update(count=row['count']+1,last_source_ns=stamp,last_log_ns=received_ns)
        row['frame_ids'].add(message.header.frame_id);row['source_missing']+=int(stamp<=0)
        if hasattr(message,'data'):self.hashes.setdefault(topic,set()).add(hashlib.sha256(bytes(message.data)).hexdigest())

    def summary(self):
        streams={};issues=[]
        for topic,row in self.streams.items():
            stream={**row,'frame_ids':sorted(row['frame_ids'])}
            if topic in self.hashes:stream['distinct_image_payloads']=len(self.hashes[topic])
            streams[topic]=stream
            gaps=max(row['source_max_gap_ns'],row['log_max_gap_ns'])
            if gaps>GAP_REVIEW_NS:issues.append({'code':'message_gap','topic':topic,'max_gap_s':round(gaps/1e9,3)})
            if row['source_regressions'] or row['log_regressions']:issues.append({'code':'timestamp_regression','topic':topic})
            if row['source_duplicates']:issues.append({'code':'duplicate_source_timestamp','topic':topic})
            if row['source_missing']:issues.append({'code':'source_clock_unavailable','topic':topic})
            if len(row['frame_ids'])!=1:issues.append({'code':'source_frame_changed','topic':topic})
            if row['count']<2:issues.append({'code':'insufficient_temporal_samples','topic':topic})
            if topic in self.hashes and row['count']>=2 and len(self.hashes[topic])==1:
                issues.append({'code':'constant_image_payload_needs_review','topic':topic})
        if not streams:issues.append({'code':'no_image_or_scan_observations'})
        return {'schema':SCHEMA,'status':'needs_review' if issues else 'accepted_technical',
            'scope':'Saved diagnostic image/planar scan continuity; absent streams need native freshness readback',
            'training_eligible':False,'gap_review_threshold_s':GAP_REVIEW_NS/1e9,'issues':issues,'streams':streams,
            'cause':'not_inferred','hardware_synchronized':False,'checked_at':time.time()}

    def save(self, folder):
        value=self.summary();temporary=folder/'quality.tmp'
        temporary.write_text(json.dumps(value,indent=2));temporary.replace(folder/'quality.json')
        return value


def stored(folder):
    try:
        path=folder/'quality.json'
        if path.stat().st_size>2*1024**2:raise ValueError('Oversized quality receipt')
        value=json.loads(path.read_text())
        if value['schema']!=SCHEMA:raise ValueError('Unknown quality receipt schema')
        return value
    except (OSError,ValueError,KeyError):
        return {'status':'not_checked','training_eligible':False,'issues':[],
            'reason':'No persisted continuity review for this historical capture; native save/readback is separate'}

"""One bounded latest packet; native rendering stays on the existing worker thread."""
import threading
import time
from . import sensor_snapshot,sensor_codec


def identity(worker):return worker.world_id,worker.timeline_id


class Cache:
    def __init__(self):
        self.lock=threading.Lock();self.until=0.;self.last_sample=0.;self.thread=None
        self.latest=None;self.error=None;self.busy=False;self.closed=False

    def request(self,worker):
        key=identity(worker)
        with self.lock:
            self.until=time.monotonic()+1.5
            ready=self.latest and self.latest['identity']==key and time.monotonic()-self.latest['sampled_at']<=1.
            return self.latest['payload'] if ready else None

    def sample(self,worker):
        now=time.monotonic();key=identity(worker)
        with self.lock:
            permitted=not self.closed and not self.busy and now<=self.until and now-self.last_sample>=.5
            if permitted:self.busy=True;self.last_sample=now
        if permitted:
            try:
                meta,arrays=sensor_snapshot.sample(worker)
                self.thread=threading.Thread(target=self.encode,args=(key,now,meta,arrays),daemon=True);self.thread.start()
            except Exception as error:
                with self.lock:self.busy=False;self.error=str(error)

    def encode(self,key,sampled_at,meta,arrays):
        try:
            payload=sensor_codec.encode(meta,arrays)
            with self.lock:
                if not self.closed:self.latest={'identity':key,'sampled_at':sampled_at,'payload':payload};self.error=None
        except Exception as error:
            with self.lock:self.error=str(error)
        finally:
            with self.lock:self.busy=False

    def close(self):
        with self.lock:self.closed=True;self.latest=None;self.until=0
        if self.thread:self.thread.join(timeout=2)


def request(worker):
    if not hasattr(worker,'observation_cache'):worker.observation_cache=Cache()
    return worker.observation_cache.request(worker)


def sample_requested(worker):
    cache=getattr(worker,'observation_cache',None)
    if cache and not (worker.state.get('requested_profile') or worker.state.get('requested_scene')):cache.sample(worker)


def close(worker):
    cache=getattr(worker,'observation_cache',None)
    if cache:cache.close()

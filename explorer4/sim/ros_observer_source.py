"""One bounded GET-only source for the explicitly selected native simulation context."""
import json
import threading
import time
import urllib.request
from .sensor_codec import decode

PORTS={'individual':8032,'shared':8038}


class Source:
    def __init__(self,kind,world,timeline):
        self.kind=kind;self.port=PORTS[kind];self.identity=(world,timeline)
        self.lock=threading.Lock();self.done=threading.Event();self.latest=None;self.error=None;self.thread=None

    def get(self,path):
        if path not in ('/observations/state','/observations/packet'):raise ValueError('Read-only source path is not allowed')
        with urllib.request.urlopen('http://127.0.0.1:'+str(self.port)+path,timeout=1) as response:return response.status,response.read()

    def validate(self,value,schema):
        if value.get('schema')!=schema or value.get('domain')!='SIM':raise ValueError('Native simulation observation adapter is unavailable')
        if (value.get('world_id'),value.get('timeline_id'))!=self.identity:raise ValueError('Native world or timeline changed; open a new observation session')
        if type(value.get('simulation_time_ns')) is not int or value['simulation_time_ns']<0:raise ValueError('Invalid native simulation clock')

    def state(self):
        status,raw=self.get('/observations/state');value=json.loads(raw)
        if status!=200:raise ValueError('Native simulation state is unavailable')
        self.validate(value,'explorer.sim-observation-state.v1');return value

    def run(self):
        while not self.done.is_set():
            try:
                status,raw=self.get('/observations/packet')
                if status==200:
                    value=decode(raw);self.validate(value['meta'],'explorer.sim-observation-packet.v1')
                    with self.lock:self.latest=value;self.error=None
                else:
                    value=json.loads(raw)
                    with self.lock:self.error=value.get('error') or 'Native observation cache is warming'
            except (OSError,ValueError,KeyError,TypeError) as error:
                with self.lock:self.error=str(error)
            self.done.wait(.5)

    def start(self):
        self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()

    def packet(self):
        with self.lock:
            value=self.latest
            if value and (time.monotonic_ns()-value['meta']['sampled_host_monotonic_ns'])/1e9<=1:return value
        return None

    def close(self):
        self.done.set()
        if self.thread:self.thread.join(timeout=2)

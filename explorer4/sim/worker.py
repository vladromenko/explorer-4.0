"""Isolated individual physics and original native recording, localhost API only."""
import argparse
import signal
import threading
import time
from http.server import ThreadingHTTPServer
from .fleet_worker import handler
from .individual_worker import IndividualWorker


def run(api_port=8032,viewer_port=8031):
    from .isolation import install
    install(api_port,viewer_port,'explorer4.sim.worker')
    worker=IndividualWorker(viewer_port)
    signal.signal(signal.SIGTERM,lambda *_:worker.alive.clear())
    server=ThreadingHTTPServer(('127.0.0.1',api_port),handler(worker))
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        while worker.alive.is_set() and worker.handle.is_running():
            started=time.monotonic();worker.tick(started)
            time.sleep(max(0.,1/worker.env.fps-(time.monotonic()-started)))
    finally:
        server.shutdown();worker.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--api-port',type=int,default=8032)
    parser.add_argument('--viewer-port',type=int,default=8031)
    arguments=parser.parse_args();run(arguments.api_port,arguments.viewer_port)

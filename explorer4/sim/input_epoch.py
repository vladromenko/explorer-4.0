"""Reject obsolete or reordered common-UI input; clocks come from native snapshots."""
import time
import uuid


class InputEpoch:
    def __init__(self,clock=time.monotonic_ns):
        self.clock=clock;self.reset()

    def reset(self):
        self.value=uuid.uuid4().hex;self.sequence=-1

    def accept(self,payload):
        sequence=payload.get('sequence');snapshot=payload.get('snapshot_monotonic_ns')
        if payload.get('input_epoch')!=self.value:
            raise ValueError('Obsolete input ownership; press a control again')
        if type(sequence) is not int or sequence<=self.sequence:
            raise ValueError('Obsolete or reordered simulation input')
        if type(snapshot) is not int or not 0<=self.clock()-snapshot<=750_000_000:
            raise ValueError('Simulation input requires a fresh native state')
        self.sequence=sequence
        return {'input_epoch':self.value,'sequence':sequence,'state_snapshot_monotonic_ns':snapshot,
                'accepted_monotonic_ns':self.clock(),'clock':'host_monotonic_ns','protocol':'epoch_v1'}

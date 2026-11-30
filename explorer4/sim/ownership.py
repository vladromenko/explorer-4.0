"""One interactive operator; expired sessions never acquire control implicitly."""
import time


def view_preparation(payload):
    if payload.get('view_only') is not True:return None
    value=payload.get('view_preparation_id')
    if not isinstance(value,str) or not 1<=len(value)<=200:raise ValueError('Invalid native view preparation request')
    return value


def require_claim(payload,epoch,preparation,owner=None):
    if 'expected_input_epoch' in payload and payload['expected_input_epoch']!=epoch:
        raise ValueError('Simulation stopped or changed while loading; press control again')
    if 'expected_view_id' in payload and payload['expected_view_id']!=preparation:
        raise ValueError('Simulation view preparation was cancelled; press control again')
    if 'expected_view_id' in payload and payload.get('operator')!=owner:
        raise ValueError('Simulation view preparation belongs to another page')


class OperatorLease:
    def __init__(self, timeout=2., clock=time.monotonic):
        self.timeout=timeout;self.clock=clock;self.owner=None;self.updated=0.

    def expire(self):
        expired=self.owner is not None and self.clock()-self.updated>self.timeout
        if expired:self.owner=None
        return expired

    def claim(self, token):
        self.expire()
        if not isinstance(token,str) or not 10<=len(token)<=100:
            raise ValueError('Недействительный сеанс страницы')
        if self.owner not in (None,token):
            raise ValueError('Сценой управляет другая страница. Нажмите STOP для передачи управления.')
        self.owner=token;self.updated=self.clock()

    def require(self, token):
        self.expire()
        if self.owner is None or token!=self.owner:
            raise ValueError('Управление остановлено. Нажмите «Двигать модель» или кнопку направления заново.')
        self.updated=self.clock()

    def release(self, token=None, *, force=False):
        if force or token==self.owner:self.owner=None

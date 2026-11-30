"""Respect existing compute reservations around Homebrain-started simulators."""
from contextlib import ExitStack
import urllib.error
from .resources import ResourceLease, ExistingTrainingLease

_reservations = {}


def execute(kind, service, command, arguments):
    if command == 'start':
        return start(kind, service)
    if command == 'close':
        return close(kind, service, arguments.get('operator'))
    return service.request(command, **arguments)


def start(kind, service):
    try:
        return service.request()
    except (OSError, RuntimeError) as error:
        if absent(error):release_exited(kind,service)
        reservation = ExitStack()
        try:
            reservation.enter_context(ResourceLease('compute'))
            reservation.enter_context(ExistingTrainingLease())
            result = service.start()
            _reservations[kind] = reservation
            return result
        except Exception:
            reservation.close()
            raise


def close(kind, service, owner):
    try:state = service.request()
    except OSError as error:
        if absent(error) and release_exited(kind,service):
            return {'closed':True,'domain':'simulation','reason':'owned_worker_exited','capture_recovery_required':True}
        raise
    if service.process is None or service.process.poll() is not None:
        release_exited(kind,service)
        raise PermissionError('The native server is not this adapter process; retain its original owner')
    if state.get('recording') or state.get('finalizing'):
        raise ValueError('Finish the native simulated writer before closing')
    if state.get('owner') not in (None, owner):
        raise PermissionError('Another operator owns this simulator')
    if kind not in _reservations or service.process is None:
        raise PermissionError('This adapter did not start the simulator; retain its original owner')
    service.shutdown()
    _reservations.pop(kind).close()
    return {'closed': True, 'domain': 'simulation'}


def absent(error):
    return isinstance(error,urllib.error.URLError) and isinstance(error.reason,ConnectionRefusedError)


def release_exited(kind,service):
    process=service.process
    if kind in _reservations and process is not None and process.poll() is not None:
        _reservations.pop(kind).close()
        return True
    return False

"""Versioned interactive behavior; original research environments stay unchanged."""
BOUNDED='bounded_task_v1'
PLAYGROUND='playground_v1'


def selected(value):
    if value not in {BOUNDED,PLAYGROUND}:raise ValueError('Unknown simulation interaction mode')
    return value

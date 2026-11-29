"""Persistent physical charging inhibit; reads never construct a native controller."""
import json
from pathlib import Path


def status(root):
    try:
        config=json.loads((Path(root)/'config/agent.json').read_text())
        value=config.get('motion_state') if isinstance(config,dict) else None
    except (OSError,ValueError,TypeError):value=None
    released=value=='released'
    return {'state':'released' if released else 'charging','motion_allowed':released,
            'reason':'Explicit start required' if released else 'Charging: physical motion inhibited; explicit release requires charging cables removed.',
            'requires_explicit_enable':True}


def require_motion(root):
    policy=status(root)
    if not policy['motion_allowed']:raise PermissionError(policy['reason'])

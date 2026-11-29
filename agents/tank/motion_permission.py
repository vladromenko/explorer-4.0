"""Native limits and persistent charging inhibit; legacy bench markers never grant motion."""
import json
from pathlib import Path
if __package__:
    from .limits import load, clip
else:
    from limits import load, clip

BENCH_V = .3     # default manual forward speed, m/s
BENCH_W = 1.0    # default manual yaw rate, rad/s


def bench_authorized(root):
    return False


def neutral_diagnostic_authorized(root):
    return False


def require_motion_permission(root):
    policy=charging_status(root)
    if not policy['motion_allowed']:raise PermissionError(policy['reason'])


def charging_status(root):
    try:
        config=json.loads((Path(root)/'config.json').read_text())
        value=config.get('motion_state') if isinstance(config,dict) else None
    except (OSError,ValueError,TypeError):value=None
    released=value=='released'
    return {'state':'released' if released else 'charging','motion_allowed':released,
            'reason':'Explicit start required' if released else 'Charging: physical motion inhibited; explicit release requires charging cables removed.',
            'requires_explicit_enable':True}


def limited_command(root, v, w, mode='manual', *, autonomous_goal=False, limits=None):
    current = load(root) if limits is None else limits
    v, w = clip(current, v, w, mode)
    if autonomous_goal and mode == 'manual':
        return clip(current, v, w, 'policy')
    return v, w

"""Compatibility facade: all hardware admission comes from fleet.json."""
from .paths import DATA
from . import fleet_config


def homebrain_only():
    try:return not any(r['enabled'] for r in fleet_config.load(DATA)['robots'].values())
    except ValueError:return True


def workflow_stage():
    # Stage labels are not another authorization layer.
    return None


def enabled():return homebrain_only()


def robot_exception(robot):return hardware_allowed(robot)


def hardware_allowed(robot=None):return fleet_config.robot_allowed(robot,DATA)[0]


def require_hardware_mode(robot=None):fleet_config.require_robot(robot,DATA)


def motion_allowed(robot):return fleet_config.motion_policy(robot,DATA)['motion_allowed']


def require_motion_mode(robot):fleet_config.require_motion(robot,DATA)


def request_guard(robot,on_inhibit=None):
    def guard(request):
        camera_only=robot=='tank' and request.url.path in ('/preview/start','/preview/stop')
        if request.method not in ('GET','HEAD') and request.url.path!='/stop' and not camera_only:
            try:require_motion_mode(robot)
            except PermissionError as exc:
                import httpx
                if on_inhibit is not None:on_inhibit()
                raise httpx.ConnectError(str(exc),request=request) from exc
    return guard

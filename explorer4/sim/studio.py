"""Initial framing through Studio's official plugin API; rendering stays upstream."""
from mujoco.studio import plugin,messages
import json
import mujoco


def room_framing(model):
    index=mujoco.mj_name2id(model,mujoco.mjtObj.mjOBJ_TEXT,'explorer_room_viewer')
    if index<0:return None
    start=int(model.text_adr[index]);end=start+int(model.text_size[index])
    from .room_placement import viewer
    try:
        return viewer(json.loads(model.text_data[start:end].rstrip(b'\0').decode()))
    except (ValueError,TypeError,KeyError,UnicodeError):
        return None


class TaskCamera(plugin.ViewerPlugin):
    @messages.handler
    def frame_task(self,event:messages.PostModelEvent):
        framing=room_framing(event.model)
        if framing is not None:
            self.viewer.camera.lookat[:]=framing['lookat']
            for name in ('distance','azimuth','elevation'):setattr(self.viewer.camera,name,framing[name])
            return
        fleet=event.model.nq>30
        mobile=event.model.nq==3
        self.viewer.camera.lookat[:]=[.45,0,.1] if fleet else [.5,0,.1] if mobile else [.15,0,.15]
        self.viewer.camera.distance=3.4 if fleet else 2.1 if mobile else .75
        self.viewer.camera.azimuth=135
        self.viewer.camera.elevation=-40 if fleet else -25

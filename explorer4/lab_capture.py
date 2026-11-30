"""Expose the existing bounded diagnostic reader without creating another writer."""
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field


class Simulation(BaseModel):
    model_config=ConfigDict(extra='forbid')
    kind:Literal['individual','shared']
    world_id:str=Field(pattern='^[a-f0-9]{32}$')
    timeline_id:str=Field(pattern='^[a-f0-9]{32}$')


class Capture(BaseModel):
    model_config = ConfigDict(extra='forbid')
    seconds: Literal[15,30,60]
    actor: Literal['unknown','human_operator','codex_agent']='unknown'
    simulation:Simulation|None=None


def install(app):
    @app.post('/api/lab/observation/capture')
    def capture(body: Capture):
        from . import fleet_capture
        try:
            arguments={'actor':body.actor}
            if body.simulation is not None:arguments['simulation']=body.simulation.model_dump()
            return fleet_capture.start(body.seconds,**arguments)
        except (ValueError,RuntimeError) as error:
            raise HTTPException(409,str(error)) from error

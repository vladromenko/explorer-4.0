"""Expose the existing bounded diagnostic reader without creating another writer."""
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict


class Capture(BaseModel):
    model_config = ConfigDict(extra='forbid')
    seconds: Literal[15,30,60]
    actor: Literal['unknown','human_operator','codex_agent']='unknown'


def install(app):
    @app.post('/api/lab/observation/capture')
    def capture(body: Capture):
        from . import fleet_capture
        try:
            return fleet_capture.start(body.seconds,actor=body.actor)
        except (ValueError,RuntimeError) as error:
            raise HTTPException(409,str(error)) from error

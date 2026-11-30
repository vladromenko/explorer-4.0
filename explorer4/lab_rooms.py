"""Native private-scene data interface; never reloads a world or commands hardware."""
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field
from .sim import room_editor


class Arrangement(BaseModel):
    model_config=ConfigDict(extra='forbid')
    expected_sha256:str=Field(pattern='^[0-9a-f]{64}$')
    objects:list[dict]=Field(max_length=64)
    actor:Literal['unknown','human_operator','codex_agent']='unknown'


def install(app):
    @app.get('/api/lab/private-room/arrangement')
    def read():
        try:return room_editor.read()
        except (OSError,ValueError,KeyError,TypeError,AttributeError) as error:raise HTTPException(409,str(error)) from error

    @app.post('/api/lab/private-room/arrangement')
    def save(body:Arrangement):
        try:return room_editor.save(body.expected_sha256,body.objects,body.actor)
        except (OSError,ValueError,KeyError,TypeError,AttributeError,RuntimeError) as error:raise HTTPException(409,str(error)) from error

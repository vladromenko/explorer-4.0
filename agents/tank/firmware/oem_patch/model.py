"""Strict invariants for the one identified OEM image and full offline backup."""
import hashlib
import json
from pathlib import Path
import zipfile

BASE=0x08000000
FLASH_BYTES=512*1024
ENTRY=0x62B8
RESUME=0x62BC
BODY_END=0x6350
CAVE=0xCA00
CAVE_RESERVED=256
OEM_BYTES=0xC904
OEM_SHA='3f1167226741ced7aad79fa3016067daa1f0d8ae151c5240def33278dd593ab8'
BODY_SHA='9ee78e8c2bf2850f460e467f774ecab412bd3d5d12589416b57d9cd6bd0497f4'
HEX_SHA='31c31d48db766c2bcecf545de1776c76247864780b681aa7caa40e12c1127f7b'
ENTRY_OLD=bytes.fromhex('10b50446')
ENTRY_NEW=bytes.fromhex('06f0a2bb')
THUNK=bytes.fromhex('016a490009d18169490006d10021c161016341638163426c104710b50446f9f74dbc')
SECTORS={1:(0x4000,0x8000),3:(0xC000,0x10000)}


def sha(data):return hashlib.sha256(data).hexdigest()


def decode_record(line):
    if not line.startswith(':'):raise ValueError('Invalid OEM HEX record')
    record=bytes.fromhex(line[1:])
    if len(record)<5 or len(record)!=record[0]+5 or sum(record)&255:
        raise ValueError('OEM HEX record length/checksum differs')
    return int.from_bytes(record[1:3],'big'),record[3],record[4:-1]


def decode_hex(data):
    image={};upper=0;ended=False
    for line in data.decode('ascii').splitlines():
        if ended:raise ValueError('OEM HEX data follows EOF')
        offset,kind,payload=decode_record(line)
        if kind==0:
            address=upper+offset-BASE
            if address<0 or address+len(payload)>FLASH_BYTES:raise ValueError('OEM HEX leaves flash')
            for index,value in enumerate(payload):
                if address+index in image:raise ValueError('Overlapping OEM HEX records')
                image[address+index]=value
        elif kind==4 and offset==0 and len(payload)==2:upper=int.from_bytes(payload,'big')<<16
        elif kind==5 and offset==0 and len(payload)==4:
            if int.from_bytes(payload,'big')!=0x08000189:raise ValueError('OEM HEX start-linear metadata differs')
        elif kind==1 and offset==0 and len(payload)==0:ended=True
        else:raise ValueError('Unsupported OEM HEX record')
    if not ended or not image or min(image)!=0:raise ValueError('Incomplete OEM HEX')
    output=bytes(image.get(index,255) for index in range(max(image)+1))
    if len(output)!=OEM_BYTES or sha(output)!=OEM_SHA:raise ValueError('OEM active image differs')
    return output


def load_oem(archive):
    manifest=json.loads((Path(__file__).resolve().parents[1]/'provenance.json').read_text())
    digest=hashlib.sha256()
    with archive.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1_048_576),b''):digest.update(chunk)
    if digest.hexdigest()!=manifest['archive_sha256']:raise ValueError('OEM archive differs')
    with zipfile.ZipFile(archive) as source:
        data=source.read('RosRobotControllerLite_ros_250811/RosRobotControllerLite_ros_250811.hex')
    if sha(data)!=HEX_SHA:raise ValueError('Manufacturer HEX differs')
    return decode_hex(data)


def validate_backup(backup,expected_sha,oem):
    if len(backup)!=FLASH_BYTES:raise ValueError('A complete 512 KiB backup is required')
    if not isinstance(expected_sha,str) or len(expected_sha)!=64 or sha(backup)!=expected_sha.lower():
        raise ValueError('Backup does not match the independently recorded readback SHA256')
    if backup[:OEM_BYTES]!=oem:raise ValueError('Live active image differs from the exact OEM image')
    if sha(backup[ENTRY:BODY_END])!=BODY_SHA or backup[ENTRY:ENTRY+4]!=ENTRY_OLD:
        raise ValueError('OEM motor function/body/ABI signature differs')
    if backup[CAVE:CAVE+CAVE_RESERVED]!=b'\xff'*CAVE_RESERVED:
        raise ValueError('Candidate thunk area is not erased')
    if backup[OEM_BYTES:0x10000]!=b'\xff'*(0x10000-OEM_BYTES):
        raise ValueError('Unidentified non-OEM bytes exist in the affected final code sector')


def patch_backup(backup,sections):
    if sections['entry']!=ENTRY_NEW or sections['thunk']!=THUNK:
        raise ValueError('Assembled entry/thunk bytes differ from the audited instructions')
    candidate=bytearray(backup)
    candidate[ENTRY:ENTRY+4]=sections['entry']
    candidate[CAVE:CAVE+len(THUNK)]=sections['thunk']
    changes=[index for index,(old,new) in enumerate(zip(backup,candidate)) if old!=new]
    allowed=set(range(ENTRY,ENTRY+4))|set(range(CAVE,CAVE+len(THUNK)))
    if len(candidate)!=FLASH_BYTES or set(changes)!=allowed:
        raise ValueError('Unexpected changed bytes outside the exact entry/thunk footprint')
    affected={number for number,(start,end) in SECTORS.items() if any(start<=i<end for i in changes)}
    if affected!={1,3}:raise ValueError('Unexpected flash sector footprint')
    return bytes(candidate),changes

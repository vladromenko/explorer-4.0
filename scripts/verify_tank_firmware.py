#!/usr/bin/env python3
"""Compile an offline host fixture against hashed RRC-Lite production source."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

FOLDER=Path(__file__).resolve().parents[1]/'agents/tank/firmware'


def stage_sources(archive,destination):
    manifest=json.loads((FOLDER/'provenance.json').read_text())
    hasher=hashlib.sha256()
    with archive.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1_048_576),b''):hasher.update(chunk)
    digest=hasher.hexdigest()
    if digest!=manifest['archive_sha256']:raise ValueError('The manufacturer source archive hash differs')
    with zipfile.ZipFile(archive) as source:
        for name,description in manifest['sources'].items():
            data=source.read(description['member'])
            if hashlib.sha256(data).hexdigest()!=description['sha256']:raise ValueError('Source hash differs: '+name)
            (destination/name).write_text(data.decode().replace('\r\n','\n'))
    (destination/'gpio.h').write_text('/* No GPIO is accessed by the host-only fixture. */\n')
    patched=destination/'patched/Hiwonder/Peripherals'
    patched.mkdir(parents=True)
    shutil.copyfile(destination/'encoder_motor.c',patched/'encoder_motor.c')
    subprocess.run(['patch','--batch','--fuzz=0','-p1','-i',str(FOLDER/'zero-at-rest.patch')],
                   cwd=destination/'patched',check=True,capture_output=True,text=True)
    candidate=(patched/'encoder_motor.c').read_bytes()
    if hashlib.sha256(candidate).hexdigest()!=manifest['patched_normalized_encoder_sha256']:
        raise ValueError('Patched source hash differs')
    return patched/'encoder_motor.c'


def verify(archive):
    compiler=shutil.which('cc')
    if compiler is None:raise RuntimeError('A host C compiler is required; no toolchain is installed automatically')
    with tempfile.TemporaryDirectory(prefix='rrclite-offline-') as name:
        folder=Path(name);patched=stage_sources(archive,folder)
        flags=[compiler,'-std=c99','-O2','-I',str(folder)]
        subprocess.run([*flags,'-c',str(folder/'encoder_motor.c'),'-o',str(folder/'original.o')],check=True)
        renames=['encoder_motor_control=patched_control','encoder_motor_set_speed=patched_set_speed',
                 'encoder_motor_object_init=patched_init','encoder_update=patched_encoder_update']
        subprocess.run([*flags,*['-D'+value for value in renames],'-c',str(patched),'-o',str(folder/'fixed.o')],check=True)
        binary=folder/'fixture'
        subprocess.run([*flags,str(FOLDER/'zero_at_rest_fixture.c'),str(folder/'pid.c'),
                        str(folder/'original.o'),str(folder/'fixed.o'),'-o',str(binary)],check=True)
        result=subprocess.run([str(binary)],check=True,capture_output=True,text=True,timeout=10)
        return json.loads(result.stdout)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-zip',required=True,type=Path)
    args=parser.parse_args()
    print(json.dumps(verify(args.source_zip),indent=2))


if __name__=='__main__':main()

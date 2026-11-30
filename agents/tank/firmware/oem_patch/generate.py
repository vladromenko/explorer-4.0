"""Prepare private OEM-preserving artifacts only after all offline gates pass."""
import json
import os
from pathlib import Path
import shutil
import tempfile
from .assemble import assemble
from .emulate import validate
from .model import BASE, ENTRY, CAVE, THUNK, OEM_SHA, BODY_SHA, SECTORS, sha, load_oem, validate_backup, patch_backup


def sector_receipts(backup,candidate):
    return [{'sector':number,'address':hex(BASE+start),'bytes':end-start,
             'original_sha256':sha(backup[start:end]),'candidate_sha256':sha(candidate[start:end])}
            for number,(start,end) in SECTORS.items()]


def write_artifacts(output,backup,candidate,sections,report):
    if output.exists():raise FileExistsError('Refusing to overwrite an existing output path')
    output.parent.mkdir(parents=True,exist_ok=True)
    staging=Path(tempfile.mkdtemp(prefix='.oem-candidate-',dir=output.parent))
    try:
        (staging/'NOT-FLASHED.txt').write_text(
            'OFFLINE CANDIDATE ONLY. No device has been opened or programmed.\n'
            'Bind the input SHA256 to the independent two-read full-MCU backup receipt.\n'
            'Emulated GPIO is not a physical movement/braking/PWM test.\n')
        (staging/'candidate-NOT-FLASHED.bin').write_bytes(candidate)
        for number,(start,end) in SECTORS.items():
            (staging/f'original-sector-{number}.bin').write_bytes(backup[start:end])
            (staging/f'candidate-NOT-FLASHED-sector-{number}.bin').write_bytes(candidate[start:end])
        (staging/'thunk.disassembly.txt').write_text(sections['disassembly'])
        (staging/'manifest.json').write_text(json.dumps(report,indent=2)+'\n')
        os.rename(staging,output)
    finally:
        if staging.exists():shutil.rmtree(staging)


def prepare(archive,backup_path,expected_sha,output,tool_prefix):
    if output.exists():raise FileExistsError('Refusing to overwrite an existing output path')
    if str(backup_path.resolve()).startswith(('/dev/','/proc/','/sys/')):
        raise ValueError('Backup must be an offline file, never a device or pseudo-filesystem')
    if not backup_path.is_file():raise ValueError('Backup must be a regular file, never a device')
    if not archive.is_file():raise ValueError('OEM archive must be a regular file')
    backup=backup_path.read_bytes();oem=load_oem(archive)
    validate_backup(backup,expected_sha,oem)
    sections=assemble(tool_prefix);candidate,changes=patch_backup(backup,sections)
    emulation=validate(backup,candidate)
    report={'status':'OFFLINE_OEM_PRESERVING_CANDIDATE_NOT_FLASHED',
            'submitted_backup_file':str(backup_path.resolve()),
            'submitted_backup_sha256':sha(backup),'independent_expected_backup_sha256':expected_sha.lower(),
            'backup_bytes':len(backup),'candidate_sha256':sha(candidate),'oem_active_image_sha256':OEM_SHA,
            'motor_function_block_sha256':BODY_SHA,'assembly_sha256':sections['assembly_sha256'],
            'changed_bytes':len(changes),'changed_regions':[{'address':hex(BASE+ENTRY),'bytes':4},
                                                          {'address':hex(BASE+CAVE),'bytes':len(THUNK)}],
            'all_other_backup_bytes_preserved':True,'sectors':sector_receipts(backup,candidate),
            'emulation':emulation,'device_opened':False,'firmware_flashed':False,
            'limitation':'This offline tool cannot establish hardware origin, live MCU identity, recovery readiness or physical behavior.'}
    write_artifacts(output,backup,candidate,sections,report)
    return report

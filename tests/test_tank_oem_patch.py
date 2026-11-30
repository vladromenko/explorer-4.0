"""Offline OEM image gates and instruction validation; fixtures are synthetic backups."""
import os
from pathlib import Path
import zipfile
import pytest
from agents.tank.firmware.oem_patch import model
from agents.tank.firmware.oem_patch.assemble import assemble
from agents.tank.firmware.oem_patch.generate import prepare


@pytest.fixture(scope='module')
def archive():
    value=os.environ.get('RRCLITE_SOURCE_ZIP')
    if not value:pytest.skip('Privately preserved manufacturer source is required')
    return Path(value)


@pytest.fixture(scope='module')
def baseline(archive):
    image=model.load_oem(archive)
    backup=bytearray(image+b'\xff'*(model.FLASH_BYTES-len(image)))
    backup[0x60000:0x60040]=bytes(range(64))  # Opaque data must remain unchanged.
    return image,bytes(backup)


@pytest.mark.parametrize(('kind','message'),[
    ('short','complete 512'),('hash','independently recorded'),('active','active image'),
    ('body','active image'),('cave','not erased'),('tail','Unidentified')])
def test_backup_gates_fail_closed(baseline,kind,message):
    image,original=baseline;backup=bytearray(original);expected=None
    if kind=='short':backup=backup[:-1]
    if kind=='hash':expected='0'*64
    offsets={'active':0x100,'body':model.ENTRY,'cave':model.CAVE,'tail':0xE000}
    if kind in offsets:backup[offsets[kind]]^=1
    expected=expected or model.sha(backup)
    with pytest.raises(ValueError,match=message):model.validate_backup(bytes(backup),expected,image)


def test_oem_hex_rejects_bad_record_checksum(archive):
    with zipfile.ZipFile(archive) as source:
        value=source.read('RosRobotControllerLite_ros_250811/RosRobotControllerLite_ros_250811.hex')
    first,rest=value.split(b'\n',1)
    bad=first[:-3]+(b'00' if first[-3:-1]!=b'00' else b'01')+first[-1:]+b'\n'+rest
    with pytest.raises(ValueError,match='checksum'):model.decode_hex(bad)


def test_audited_instruction_bytes_are_mandatory(baseline):
    _,backup=baseline
    with pytest.raises(ValueError,match='audited instructions'):
        model.patch_backup(backup,{'entry':model.ENTRY_NEW,'thunk':b'\x00'*len(model.THUNK)})


def test_generator_rejects_live_pseudo_files_without_reading(archive,tmp_path):
    with pytest.raises(ValueError,match='offline file'):
        prepare(archive,Path('/proc/self/maps'),'0'*64,tmp_path/'never-created','unused-prefix-')
    assert not (tmp_path/'never-created').exists()


def test_full_generation_preserves_oem_and_opaque_bytes_and_runs_real_emulator(archive,baseline,tmp_path):
    pytest.importorskip('unicorn')
    prefix=os.environ.get('RRCLITE_ARM_PREFIX')
    if not prefix:pytest.skip('Audited Arm assembler tool prefix is required')
    image,backup=baseline;path=tmp_path/'SYNTHETIC-only-backup.bin';path.write_bytes(backup)
    output=tmp_path/'SYNTHETIC-candidate-NOT-FOR-HARDWARE'
    report=prepare(archive,path,model.sha(backup),output,prefix)
    candidate=(output/'candidate-NOT-FLASHED.bin').read_bytes()
    allowed=set(range(model.ENTRY,model.ENTRY+4))|set(range(model.CAVE,model.CAVE+len(model.THUNK)))
    assert {i for i,(before,after) in enumerate(zip(backup,candidate)) if before!=after}==allowed
    assert candidate[0x60000:0x60040]==bytes(range(64))
    assert len(candidate)==model.FLASH_BYTES and report['changed_bytes']==38
    assert report['firmware_flashed'] is False and report['device_opened'] is False
    assert report['emulation']['cases']==2304 and report['emulation']['fresh_restart_cases']==8
    assert report['emulation']['persistent_ticks_per_sign']==2000
    for number,(start,end) in model.SECTORS.items():
        assert (output/f'original-sector-{number}.bin').read_bytes()==backup[start:end]
        assert (output/f'candidate-NOT-FLASHED-sector-{number}.bin').read_bytes()==candidate[start:end]
    with pytest.raises(FileExistsError):prepare(archive,path,model.sha(backup),output,prefix)

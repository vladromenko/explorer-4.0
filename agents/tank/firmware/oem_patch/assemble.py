"""Assemble two tiny fixed-address sections; never builds or flashes a full firmware."""
import hashlib
from pathlib import Path
import subprocess
import tempfile

HERE=Path(__file__).resolve().parent


def assemble(tool_prefix):
    with tempfile.TemporaryDirectory(prefix='rrclite-thunk-') as name:
        folder=Path(name);obj=folder/'thunk.o';elf=folder/'thunk.elf'
        subprocess.run([str(tool_prefix)+'as','-mcpu=cortex-m4','-mthumb',
                        str(HERE/'zero_at_rest.S'),'-o',str(obj)],check=True,capture_output=True,text=True)
        subprocess.run([str(tool_prefix)+'ld','-T',str(HERE/'layout.ld'),str(obj),'-o',str(elf)],
                       check=True,capture_output=True,text=True)
        sections={}
        for section in ('entry','thunk'):
            target=folder/(section+'.bin')
            subprocess.run([str(tool_prefix)+'objcopy','-O','binary','-j','.'+section,str(elf),str(target)],
                           check=True,capture_output=True,text=True)
            sections[section]=target.read_bytes()
        sections['disassembly']=subprocess.check_output([str(tool_prefix)+'objdump','-d',str(elf)],text=True)
        sections['assembly_sha256']=hashlib.sha256((HERE/'zero_at_rest.S').read_bytes()).hexdigest()
        return sections

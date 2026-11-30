#!/usr/bin/env python3
"""Build-only RRC-Lite baseline/candidate; never opens UART, GPIO or a programmer."""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path, PurePosixPath
import posixpath
import subprocess
import xml.etree.ElementTree as ET
import zipfile

HERE=Path(__file__).resolve().parent
VENDOR='RosRobotControllerLite_ros_250811/'
ARCHIVE_SHA='1d8e525c139dea1bab4015a3ee3acdbf209c0af4b247e6ea635a3b46221e9837'
CPU=['-mcpu=cortex-m4','-mthumb','-mfpu=fpv4-sp-d16','-mfloat-abi=hard']
CFLAGS=CPU+['-std=gnu11','-Os','-g3','-ffunction-sections','-fdata-sections','-fno-common']


def sha(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def stage(archive,destination):
    if sha(archive)!=ARCHIVE_SHA:raise ValueError('Manufacturer ZIP hash differs')
    selected=('Core/','Hiwonder/','Third_Party/','Middlewares/','Drivers/STM32F4xx_HAL_Driver/',
              'Drivers/CMSIS/Include/','Drivers/CMSIS/Device/ST/STM32F4xx/Include/')
    with zipfile.ZipFile(archive) as source:
        project=ET.fromstring(source.read(VENDOR+'MDK-ARM/RosRobotControllerM4.uvprojx'))
        for item in source.infolist():
            relative=item.filename.removeprefix(VENDOR);path=PurePosixPath(relative)
            if relative.startswith(selected) and path.suffix.lower() in {'.c','.h','.s','.txt'}:
                if path.is_absolute() or '..' in path.parts:raise ValueError('Unsafe ZIP path')
                target=destination/path;target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(source.read(item))
    return project


def project_config(project):
    sources=[]
    for item in project.iter('File'):
        value=item.findtext('FilePath')
        if value:
            value=posixpath.normpath('MDK-ARM/'+value.replace('\\','/'))
            if value.endswith('.c'):sources.append(value.replace('/portable/RVDS/','/portable/GCC/'))
    sources+=['Core/Startup/startup_stm32f407vetx.s','Core/Src/syscalls.c','Core/Src/sysmem.c',
              'Core/Src/gnu_stdio_adapter.c']
    include=next(node.text for node in project.iter('IncludePath') if node.text and '../Core/Inc' in node.text)
    paths=[posixpath.normpath('MDK-ARM/'+part).replace('/portable/RVDS/','/portable/GCC/') for part in include.split(';')]
    return sources,paths


def compiler_compatibility(source):
    path=source/'Hiwonder/Misc/syscall.c';text=path.read_text()
    old='#else\n    #error Unsupported compiler'
    replacement=('#elif defined(__GNUC__)\n'
                 '    /* GNU/newlib uses supplied Core/Src/syscalls.c instead of ARMCC semihosting. */\n'+old)
    if text.count(old)!=1:raise ValueError('Unexpected vendor syscall guard')
    path.write_text(text.replace(old,replacement))
    (source/'Core/Src/gnu_stdio_adapter.c').write_text(
        '/* Route newlib hooks to the same vendor RTT stdout/stdin functions. */\n'
        'extern int stdout_putchar(int);\nextern int stdin_getchar(void);\n'
        'int __io_putchar(int ch) { return stdout_putchar(ch); }\n'
        'int __io_getchar(void) { return stdin_getchar(); }\n')


def patch_motor(source,output):
    target=output/'candidate-source/Hiwonder/Peripherals';target.mkdir(parents=True,exist_ok=True)
    path=target/'encoder_motor.c';path.write_text((source/'Hiwonder/Peripherals/encoder_motor.c').read_text())
    patch=HERE.parent/'zero-at-rest.patch'
    subprocess.run(['patch','--batch','--fuzz=0','-p1','-i',str(patch)],cwd=output/'candidate-source',check=True)
    expected=json.loads((HERE.parent/'provenance.json').read_text())['patched_normalized_encoder_sha256']
    if sha(path)!=expected:raise ValueError('Patched motor source hash differs')
    return path


def compile_one(value,source,output,gcc,flags,motor):
    path=motor if motor is not None and value=='Hiwonder/Peripherals/encoder_motor.c' else source/value
    obj=output/(value.replace('/','_')+'.o')
    result=subprocess.run([str(gcc),*flags,'-c',str(path),'-o',str(obj)],capture_output=True,text=True)
    (output/(obj.name+'.log')).write_text(result.stdout+result.stderr)
    return value,obj,result.returncode


def compile_all(sources,source,output,gcc,flags,motor):
    def compile_value(value):return compile_one(value,source,output,gcc,flags,motor)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(compile_value,sources))
    failed=[name for name,_,code in results if code]
    if failed:raise RuntimeError('Compilation failed (see per-source logs): '+', '.join(failed))
    return [str(obj) for _,obj,_ in results]


def link(objects,output,gcc,runtime,variant):
    elf=output/('rrclite-gnu-'+variant+'.elf')
    command=[str(gcc),*CPU,'-B'+str(runtime),'-T'+str(HERE/'stm32f407ve.ld'),
        '--specs=nano.specs','--specs=nosys.specs','-Wl,--gc-sections,-Map='+str(output/'firmware.map'),
        *objects,'-Wl,--start-group','-lc','-lm','-Wl,--end-group','-o',str(elf)]
    result=subprocess.run(command,capture_output=True,text=True)
    (output/'link.log').write_text(result.stdout+result.stderr)
    if result.returncode:raise RuntimeError('Link failed: '+result.stderr)
    for fmt,suffix in [('ihex','.hex'),('binary','.bin')]:
        subprocess.run([str(gcc.with_name('arm-none-eabi-objcopy')),'-O',fmt,str(elf),str(elf.with_suffix(suffix))],check=True)
    size=subprocess.check_output([str(gcc.with_name('arm-none-eabi-size')),str(elf)],text=True)
    return {'size':size,'sha256':{path.name:sha(path) for path in output.glob('rrclite-gnu-*') if path.is_file()}}


def build(args):
    output=args.output.resolve();output.mkdir(parents=True,exist_ok=True)
    source=output/'gnu-source';project=stage(args.source_zip.resolve(),source)
    sources,includes=project_config(project);compiler_compatibility(source)
    toolchain=args.toolchain.resolve();gcc=toolchain/'usr/bin/arm-none-eabi-gcc'
    version=subprocess.check_output([str(gcc),'--version'],text=True)
    if '13.2.1' not in version:raise ValueError('Expected privately extracted Ubuntu GNU13.2.1 toolchain')
    runtime=toolchain/'usr/lib/arm-none-eabi/newlib'
    flags=CFLAGS+['-isystem',str(toolchain/'usr/include/newlib'),'-B'+str(runtime)]
    flags+=['-I'+str(source/path) for path in includes]+['-DUSE_HAL_DRIVER','-DSTM32F407xx']
    variant='candidate' if args.apply_fix else 'baseline'
    motor=patch_motor(source,output) if args.apply_fix else None
    binary=output/('candidate-output' if args.apply_fix else 'gnu-output');binary.mkdir(exist_ok=True)
    objects=compile_all(sources,source,binary,gcc,flags,motor)
    result=link(objects,binary,gcc,runtime,variant)
    result.update(scope='BUILD ONLY: not flashed or physically validated',archive_sha256=ARCHIVE_SHA,
        compiler=version,variant=variant,linker_sha256=sha(HERE/'stm32f407ve.ld'))
    (binary/'build.json').write_text(json.dumps(result,indent=2));return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-zip',required=True,type=Path)
    parser.add_argument('--toolchain',required=True,type=Path,help='Private extracted package root, containing usr/bin')
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--apply-fix',action='store_true')
    print(json.dumps(build(parser.parse_args()),indent=2))


if __name__=='__main__':main()

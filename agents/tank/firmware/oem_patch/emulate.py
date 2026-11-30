"""Execute the actual OEM Thumb function and audited thunk in private Unicorn RAM."""
import struct
from .model import BASE, ENTRY, RESUME, FLASH_BYTES

OBJECT=0x20001000
STACK=0x2001F000
RETURN=BASE+0x7E000
GPIO=BASE+0x7F000
PERIOD=0x3C23D70A


def bits(value):return struct.unpack('<I',struct.pack('<f',value))[0]


def motor_bytes(index,target,rps,stale=True):
    value=bytearray(72)
    struct.pack_into('<qqifIi',value,0,777+index,0,60000,0,rps,345 if index%2==0 else -456)
    struct.pack_into('<I3f',value,32,target,40,2,2)
    struct.pack_into('<3fifI',value,48,.7 if stale else 0,-.4 if stale else 0,
                     800 if stale else 0,1980,3,GPIO+index*32+1)
    return bytes(value)


class Machine:
    def __init__(self,image):
        import unicorn
        from unicorn import arm_const
        if unicorn.__version__!='2.1.4':raise RuntimeError('Audited Unicorn 2.1.4 is required')
        self.api=unicorn;self.arm=arm_const
        self.uc=unicorn.Uc(unicorn.UC_ARCH_ARM,unicorn.UC_MODE_THUMB|unicorn.UC_MODE_MCLASS)
        self.uc.ctl_set_cpu_model(arm_const.UC_CPU_ARM_CORTEX_M4)
        self.uc.mem_map(BASE,FLASH_BYTES);self.uc.mem_map(0x20000000,0x20000)
        self.uc.mem_write(BASE,image)
        for index in range(4):self.uc.mem_write(GPIO+index*32,b'\x70\x47')
        self.uc.mem_write(RETURN,b'\x00\xbe')
        self.uc.reg_write(arm_const.UC_ARM_REG_C1_C0_2,0xF00000)
        self.uc.reg_write(arm_const.UC_ARM_REG_FPEXC,1<<30)
        self.uc.hook_add(unicorn.UC_HOOK_CODE,self.hook)
        self.general=[getattr(arm_const,'UC_ARM_REG_R'+str(index)) for index in range(13)]
        self.floating=[getattr(arm_const,'UC_ARM_REG_S'+str(index)) for index in range(32)]
        self.fp_seed=[PERIOD]+[bits(index+1.25) for index in range(1,32)]

    def hook(self,uc,address,size,user):
        if address==BASE+RESUME:
            self.resume={'r0':uc.reg_read(self.arm.UC_ARM_REG_R0),
                         'r4':uc.reg_read(self.arm.UC_ARM_REG_R4),
                         's0':uc.reg_read(self.arm.UC_ARM_REG_S0),'sp':uc.reg_read(self.arm.UC_ARM_REG_SP)}
        if address in {GPIO+index*32 for index in range(4)}:
            word=uc.reg_read(self.arm.UC_ARM_REG_R1)
            pwm=struct.unpack('<i',struct.pack('<I',word))[0]
            self.calls.append((address,uc.reg_read(self.arm.UC_ARM_REG_R0),pwm))
            uc.reg_write(self.arm.UC_ARM_REG_PC,uc.reg_read(self.arm.UC_ARM_REG_LR))
        if address==RETURN:self.done=True;uc.emu_stop()

    def run(self,motor,fpscr=0):
        self.calls=[];self.resume=None;self.done=False
        self.uc.mem_write(OBJECT-16,b'\xa5'*16+motor+b'\x5a'*16)
        for index,register in enumerate(self.general):self.uc.reg_write(register,0x11000000+index*0x010101)
        for register,value in zip(self.floating,self.fp_seed):self.uc.reg_write(register,value)
        self.uc.reg_write(self.arm.UC_ARM_REG_R0,OBJECT)
        self.uc.reg_write(self.arm.UC_ARM_REG_SP,STACK)
        self.uc.reg_write(self.arm.UC_ARM_REG_LR,RETURN+1)
        self.uc.reg_write(self.arm.UC_ARM_REG_XPSR,1<<24)
        self.uc.reg_write(self.arm.UC_ARM_REG_FPSCR,fpscr)
        self.uc.emu_start(BASE+ENTRY+1,0,count=2000)
        if not self.done:raise AssertionError('OEM function/thunk did not return within the instruction bound')
        if self.uc.mem_read(OBJECT-16,16)!=b'\xa5'*16 or self.uc.mem_read(OBJECT+72,16)!=b'\x5a'*16:
            raise AssertionError('Thunk/OEM wrote outside the motor object')
        state={'motor':bytes(self.uc.mem_read(OBJECT,72)),'calls':self.calls,'resume':self.resume,
               'general':[self.uc.reg_read(register) for register in self.general],
               'floating':[self.uc.reg_read(register) for register in self.floating],
               'fpscr':self.uc.reg_read(self.arm.UC_ARM_REG_FPSCR),
               'sp':self.uc.reg_read(self.arm.UC_ARM_REG_SP),'lr':self.uc.reg_read(self.arm.UC_ARM_REG_LR)}
        if state['sp']!=STACK or state['general'][4:12]!=[0x11000000+i*0x010101 for i in range(4,12)]:
            raise AssertionError('AAPCS stack/callee-saved integer register corruption')
        if state['floating'][16:]!=self.fp_seed[16:]:raise AssertionError('AAPCS callee-saved VFP corruption')
        return state


def verify_case(original,fixed,index,target,rps,fpscr):
    before=motor_bytes(index,target,rps);old=original.run(before,fpscr);new=fixed.run(before,fpscr)
    stopped=(target&0x7FFFFFFF)==0 and (rps&0x7FFFFFFF)==0
    if stopped:
        expected=bytearray(before)
        for offset in (28,48,52,56):struct.pack_into('<I',expected,offset,0)
        if new['motor']!=expected or new['calls']!=[(GPIO+index*32,OBJECT,0)]:
            raise AssertionError('Stopped thunk does not mirror source correction')
        if new['resume'] is not None or new['floating']!=fixed.fp_seed or new['fpscr']!=fpscr:
            raise AssertionError('Stopped path changed OEM body/period/FPU state')
    else:
        for key in ('motor','calls','general','floating','fpscr','sp','lr'):
            if old[key]!=new[key]:raise AssertionError('OEM nonzero/moving behavior differs: '+key)
        if new['resume']!={'r0':OBJECT,'r4':OBJECT,'s0':PERIOD,'sp':STACK-8}:
            raise AssertionError('Displaced OEM prologue or period ABI was not restored')
    return stopped


def verify_persistence(original,fixed):
    for index in (0,1):
        motor=motor_bytes(index,0,0,stale=False);old=motor;new=motor
        pulse=345 if index==0 else -456
        for tick in range(2000):
            old_state=original.run(old);new_state=fixed.run(new)
            old=old_state['motor'];new=new_state['motor']
            if old_state['calls']!=[(GPIO+index*32,OBJECT,pulse)] or new_state['calls']!=[(GPIO+index*32,OBJECT,0)]:
                raise AssertionError('Actual OEM residual/corrected idle is not stable over 20 simulated seconds')


def verify_restart(original,fixed):
    for index in range(4):
        for zero in (0,0x80000000):
            stopped=fixed.run(motor_bytes(index,zero,0))['motor']
            restarted=bytearray(stopped);fresh=bytearray(motor_bytes(index,0,0,stale=False))
            struct.pack_into('<i',fresh,28,0)
            for value in (restarted,fresh):struct.pack_into('<I',value,32,bits(.3))
            old=original.run(bytes(fresh));new=fixed.run(bytes(restarted))
            for key in ('motor','calls','general','floating','fpscr','sp','lr'):
                if old[key]!=new[key]:raise AssertionError('Restart differs from a fresh OEM controller: '+key)


def validate(oem_image,candidate):
    original=Machine(oem_image);fixed=Machine(candidate)
    values=[0,0x80000000,bits(1e-30),bits(-1e-30),1,0x80000001,
            bits(.2),bits(-.2),0x7FC12345,0x7FA12345,0x7F800000,0xFF800000]
    stopped=0;unchanged=0
    for mode in (0,1<<24,1<<25,3<<24):
        for index in range(4):
            for target in values:
                for rps in values:
                    result=verify_case(original,fixed,index,target,rps,mode)
                    stopped+=int(result);unchanged+=int(not result)
    verify_persistence(original,fixed)
    verify_restart(original,fixed)
    return {'status':'PASS_OFFLINE_OEM_THUMB_EMULATION','unicorn':'2.1.4','cases':stopped+unchanged,
            'stopped_cases':stopped,'unchanged_cases':unchanged,'persistent_ticks_per_sign':2000,
            'fresh_restart_cases':8,
            'emulated_cpu':'Cortex-M4 with VFP enabled','gpio':'Intercepted callback only; no physical I/O',
            'hardware_opened':False,'firmware_flashed':False}

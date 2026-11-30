SECTIONS
{
    .entry 0x080062b8 : { KEEP(*(.entry)) }
    .thunk 0x0800ca00 : { KEEP(*(.thunk)) }
    /DISCARD/ : { *(.ARM.attributes) }
}
ASSERT(SIZEOF(.entry) == 4, "OEM entry replacement must be exactly four bytes")
ASSERT(SIZEOF(.thunk) <= 128, "Thunk exceeds its reserved offline area")

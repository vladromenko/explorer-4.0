.syntax unified
.cpu cortex-m4
.thumb

.section .entry,"ax",%progbits
.global oem_entry_replacement
.thumb_func
oem_entry_replacement:
    b.w zero_at_rest_thunk

.section .thunk,"ax",%progbits
.global zero_at_rest_thunk
.thumb_func
zero_at_rest_thunk:
    /* Integer zero tests preserve s0 (the OEM period argument) and FPSCR. */
    ldr r1, [r0, #32]
    lsls r1, r1, #1
    bne.n original_control
    ldr r1, [r0, #24]
    lsls r1, r1, #1
    bne.n original_control
    movs r1, #0
    str r1, [r0, #28]
    str r1, [r0, #48]
    str r1, [r0, #52]
    str r1, [r0, #56]
    ldr r2, [r0, #68]
    bx r2

original_control:
    /* Replay exactly the two displaced, position-independent OEM instructions. */
    push {r4, lr}
    mov r4, r0
    b.w 0x080062bc

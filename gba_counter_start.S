/* Original emulator-only homebrew. No Nintendo logo, BIOS or commercial assets. */
.syntax unified
.arm
.section .header,"ax",%progbits
.global _start
_start:
    b boot
    .space 156, 0
    .ascii "TCLVBENCH   "
    .ascii "TBEN"
    .ascii "00"
    .byte 0x96, 0, 0
    .space 7,0
    .byte 0,0,0,0
.section .text.boot,"ax",%progbits
boot:
    msr cpsr_c, #0xdf
    ldr sp, =0x03007e00
    ldr r0, =0x04000208
    mov r1, #0
    strh r1, [r0]
    bl counter_main
1:  b 1b

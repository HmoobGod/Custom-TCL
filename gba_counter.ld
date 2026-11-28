ENTRY(_start)
SECTIONS {
  . = 0x08000000;
  .header : { KEEP(*(.header)) }
  ASSERT(SIZEOF(.header) == 0xc0, "Incorrect GBA header size")
  .text : { *(.text.boot) *(.text*) *(.rodata*) }
  /DISCARD/ : { *(.ARM.exidx*) *(.ARM.attributes) *(.comment) *(.note*) }
}

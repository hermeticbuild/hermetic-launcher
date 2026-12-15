/* A freestanding launcher has no writable globals, dynamic relocations or CRT.
 * Keep the ELF and code in one mapping even on 64 KiB page systems. */
ENTRY(_start)
PHDRS {
  code PT_LOAD FILEHDR PHDRS FLAGS(5);
  stack PT_GNU_STACK FLAGS(6);
}
SECTIONS {
  . = 0x200000 + SIZEOF_HEADERS;
  .text : { *(.text .text.*) *(.rodata .rodata.*) } :code
  /DISCARD/ : { *(.eh_frame*) *(.comment) *(.note*) *(.ARM.exidx*) *(.ARM.extab*) }
}

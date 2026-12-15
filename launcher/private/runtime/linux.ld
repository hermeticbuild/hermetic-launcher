ENTRY(_start)
PHDRS {
  code PT_LOAD FILEHDR PHDRS FLAGS(5);
  config PT_LOAD FLAGS(4);
  stack PT_GNU_STACK FLAGS(6);
}
SECTIONS {
  . = 0x200000 + SIZEOF_HEADERS;
  .text : { *(.text .text.*) *(.rodata .rodata.*) } :code
  . = . + CONSTANT(MAXPAGESIZE);
  .hlcfg : { KEEP(*(.hlcfg)) } :config
  /DISCARD/ : { *(.eh_frame*) *(.comment) *(.note*) *(.ARM.exidx*) *(.ARM.extab*) }
}

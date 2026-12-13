#pragma once

#define CNTRL_FLASH_ROUTINE(name) __attribute__((section(".flashmem.cntrl_" #name), noinline))
#define CNTRL_NOINLINE __attribute__((noinline))

#pragma once
#define DMAMEM

#include <stdint.h>

inline uint32_t ARM_DWT_CYCCNT = 0;
#if CNTRL_DMA_SWITCH_SCAN
inline unsigned SCB_ICSR = 0;
constexpr unsigned IRQ_DMA_CH0 = 0, IRQ_DMA_CH15 = 15;
inline unsigned display_irq_priority = 128;
inline unsigned NVIC_GET_PRIORITY(unsigned) { return display_irq_priority; }
inline void NVIC_SET_PRIORITY(unsigned, unsigned priority) { display_irq_priority = priority; }
int digitalReadFast(uint8_t pin);
#endif

constexpr uint8_t LOW = 0;
constexpr uint8_t HIGH = 1;
constexpr uint8_t OUTPUT = 1;
constexpr uint8_t INPUT = 0;

void digitalWrite(uint8_t pin, uint8_t value);
void digitalWriteFast(uint8_t pin, uint8_t value);
void pinMode(uint8_t pin, uint8_t mode);
void delay(unsigned long milliseconds);
void delayMicroseconds(unsigned int microseconds);
void analogWrite(uint8_t pin, int value);

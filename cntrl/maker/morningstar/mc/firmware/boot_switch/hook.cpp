#include "gesture.h"
#include "selection.h"
#include "usb_boot.h"

// The composer extends stock's cleared BSS and MPU boundary by 256 bytes.
SwitchGesture<CNTRL_SWITCH_WINDOW_MS> gesture;
bool blocked = false;
UsbBootRequest usb_boot_request;
extern "C" const char custom_entry;

[[noreturn]] static void enter_cntrl(volatile uint32_t &request) {
    // Disconnect USB before reset so the host discovers CNTRL's descriptors.
    *reinterpret_cast<volatile uint32_t *>(0x402e0140) = 2;
    *reinterpret_cast<volatile uint32_t *>(0x400d9034) = 0x80000000;
    auto delay = reinterpret_cast<void (*)(uint32_t)>(0x4d735);
    delay(100);
    __asm__ volatile("cpsid i" ::: "memory");
    request = request_cntrl;
    __asm__ volatile("dsb" ::: "memory");
    *reinterpret_cast<volatile uint32_t *>(0xe000ed0c) = 0x05fa0004;
    __asm__ volatile("dsb" ::: "memory");
    while (true) __asm__ volatile("wfi");
}

extern "C" uintptr_t boot_entry() {
    auto words = reinterpret_cast<const volatile uint32_t *>(0x60084000);
    auto &request = *reinterpret_cast<volatile uint32_t *>(boot_request_register);
    const auto fallback = inspect_boot_selection(words).choice;
    auto selection = select_boot(fallback, request);
    if (selection == BootChoice::doom) {
        __asm__ volatile("dsb" ::: "memory");
        if (const auto entry = doom_startup(reinterpret_cast<const volatile uint32_t *>(doom_origin + 0x1000)))
            return entry;
        selection = fallback;
    }
    return selection == BootChoice::cntrl ? reinterpret_cast<uintptr_t>(&custom_entry) : 0;
}

extern "C" unsigned stock_reader(void *reader) {
    auto read = reinterpret_cast<unsigned (*)(void *)>(0x2649);
    unsigned raw = read(reader);
    uint32_t now = *reinterpret_cast<volatile uint32_t *>(0x200130d8);
    auto words = reinterpret_cast<const volatile uint32_t *>(0x60084000);
    BootSelection selection = inspect_boot_selection(words);
    auto &request = *reinterpret_cast<volatile uint32_t *>(boot_request_register);
    // The pinned stock CDC SET_LINE_CODING handler stores dwDTERate here.
    const auto baud = *reinterpret_cast<const volatile uint32_t *>(0x20013c60);
    if (usb_boot_request.update(baud, now)) enter_cntrl(request);
    const bool temporary = request == visiting_stock;
    unsigned pair = temporary ? selection.pair : default_exit_pair;
    constexpr unsigned physical[] = {2, 1, 0, 3, 4, 5};
    unsigned first = 0, second = 0;
    for (unsigned i = 0; i < 6; ++i) if (pair & (1u << i)) {
        if (!first) first = 1u << physical[i]; else second = 1u << physical[i];
    }
    if (blocked) {
        if ((raw & (first | second)) == (first | second)) {
            blocked = false;
            gesture.cancel();
        }
        return raw | first | second;
    }
    uint8_t pressed = (!(raw & first) ? 1 : 0) | (!(raw & second) ? 2 : 0);
    GestureResult result = gesture.update(pressed, now);
    if (result.activate) {
        if (temporary && selection.visit) {
            if (!selection.next || selection.next > selection_records - 2) { blocked = true; return raw | first | second; }
            uint32_t returned = visit_return | selection.visit;
            uint32_t record[] = {returned, ~returned};
            auto destination = reinterpret_cast<void *>(0x60084000 + selection.next * 8);
            // This stock routine executes from ITCM and waits for flash ready
            // before returning. The source record is on the RAM stack.
            auto program = reinterpret_cast<void (*)(void *, const void *, uint32_t)>(0x4da91);
            program(destination, record, sizeof(record));
            if (inspect_boot_selection(words).returned != selection.visit) {
                blocked = true;
                return raw | first | second;
            }
        }
        enter_cntrl(request);
    }
    raw |= first | second;
    if (result.pressed & 1) raw &= ~first;
    if (result.pressed & 2) raw &= ~second;
    return raw;
}

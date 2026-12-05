#pragma once
class EventResponder {
public:
    bool clearEvent() { bool old = triggered_; triggered_ = false; return old; }
    void attachImmediate(void (*callback)(EventResponder &)) { callback_ = callback; }
    void triggerEvent() { if (callback_) callback_(*this); else triggered_ = true; }
    operator bool() const { return triggered_; }
private:
    bool triggered_ = false;
    void (*callback_)(EventResponder &) = nullptr;
};
using EventResponderRef = EventResponder &;

#pragma once
#include "checked_array.h"
#include "checked_list.h"

namespace cntrl {
class Values {
public:
    template<class Document>
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(values_prepare)
#endif
    bool prepare(const Document &document) {
        const auto setup = document.setup_identity();
        if (table(setup)) return true;
        const auto count = document.value_count();
        if (!count) return true;
        Table values{setup, {}};
        if (!values.data.resize(count)) return false;
        for (unsigned i = 0; i < count; ++i)
            values.data[i] = initial(document.value(i));
        return tables_.append(std::move(values)) != nullptr;
    }

    static int initial(const uint8_t *definition) { return number(definition + 65); }
    static int minimum(const uint8_t *definition) { return number(definition + 67); }
    static int maximum(const uint8_t *definition) { return number(definition + 69); }
    static int number(const uint8_t *bytes) { return int16_t(unsigned(bytes[0]) | (unsigned(bytes[1]) << 8)); }

    int read(uint32_t setup, unsigned index, int default_value) const {
        const auto *values = table(setup);
        return values && index < values->data.size() ? values->data[index] : default_value;
    }
    bool write(uint32_t setup, unsigned index, int value) {
        for (auto &values : tables_) if (values.setup == setup && index < values.data.size()) {
            if (values.data[index] != value) {
                values.data[index] = int16_t(value);
                ++revision_;
            }
            return true;
        }
        return false;
    }
    unsigned revision() const { return revision_; }
    void reset() {
        tables_.release();
        ++revision_;
    }
private:
    struct Table { uint32_t setup; CheckedArray<int16_t> data; };
    CheckedList<Table> tables_;
    unsigned revision_ = 0;

    const Table *table(uint32_t setup) const {
        for (const auto &values : tables_) if (values.setup == setup) return &values;
        return nullptr;
    }
};
} // namespace cntrl

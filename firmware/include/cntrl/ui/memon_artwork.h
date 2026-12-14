#pragma once
#include "display.h"
#include <cntrl/hardware.h>
#include <cntrl/memon_settings.h>

namespace cntrl::ui {
// Draw the two cap positions from the sprite's 96-pixel geometry. Keeping the
// bevel and cap separate lets the same artwork use the setup's RGB palette.
class MemonArtwork final : public BitmapSource {
public:
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(memon_artwork_configure)
#endif
    void configure(const MemonSettings &settings) {
        for (unsigned tile = 0; tile < 4; ++tile) {
            for (unsigned on = 0; on < 2; ++on) {
                const int delta = on ? settings.color_offset : -int(settings.color_offset);
                for (unsigned layer = 0; layer < 3; ++layer) {
                    constexpr int bevel[] = {-62, 22, 0};
                    cap_[tile][on][layer] = color(settings.colors[tile], delta + bevel[layer]);
                }
            }
        }
    }

    Bitmap background(unsigned display) const {
        return {this, 0, display * photo_width * photo_height * 2, photo_width, photo_height};
    }

    Bitmap bitmap(Viewport view, unsigned lit) const {
        return {this, uint32_t(view.width << 18 | view.height << 4 | lit), 0,
                uint16_t(view.width), uint16_t(view.height)};
    }

    static unsigned tile_size(Viewport view) { return std::min(view.width, view.height) / 2; }

#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(memon_artwork_read)
#endif
    bool read_bitmap(uint32_t generation, unsigned offset, uint16_t *pixels, unsigned count) const override {
        if (!generation) {
            const unsigned first = offset / 2;
            if (offset % 2 || first > sizeof(photo_pixels) || count > sizeof(photo_pixels) - first) return false;
            for (unsigned i = 0; i < count; ++i) pixels[i] = photo_palette[photo_pixels[first + i]];
            return true;
        }
        const unsigned width = generation >> 18, height = (generation >> 4) & 0x3fff;
        const unsigned size = tile_size({width, height});
        unsigned first = offset / 2;
        if (offset % 2 || !size || first > width * height || count > width * height - first) return false;
        const unsigned left = (width - 2 * size) / 2, top = (height - 2 * size) / 2;
        while (count) {
            const unsigned row = first / width, start = first % width;
            const unsigned length = std::min(count, width - start);
            const auto *background = photo_pixels + photo_width * photo_height
                + (row * photo_height / height) * photo_width;
            const unsigned y = row - top;
            if (width == photo_width) {
                for (unsigned i = 0; i < length; ++i) pixels[i] = photo_palette[background[start + i]];
            } else {
                for (unsigned i = 0; i < length; ++i)
                    pixels[i] = photo_palette[background[(start + i) * photo_width / width]];
            }
            if (y < 2 * size) {
                const unsigned tile_row = y >= size ? 2 : 0;
                const unsigned sy = (y % size) * 96 / size;
                for (unsigned side = 0; side < 2; ++side) {
                    const unsigned tile = tile_row + side, x = left + side * size;
                    const bool on = generation & (1u << tile);
                    for (unsigned column = std::max(start, x); column < std::min(start + length, x + size); ++column) {
                        auto &color = pixels[column - start];
                        color = pixel((column - x) * 96 / size, sy, tile, on, color);
                    }
                }
            }
            pixels += length; first += length; count -= length;
        }
        return true;
    }

    uint16_t label_color(unsigned tile, bool lit) const {
        const auto face = cap_[tile][lit][2];
        const unsigned brightness = 54 * (face >> 11) * 2
            + 183 * ((face >> 5) & 63) + 19 * (face & 31) * 2;
        return brightness > 6400 ? 0 : 0xffff;
    }

    static constexpr uint16_t color(const uint8_t (&rgb)[3], int delta = 0) {
        return uint16_t((std::clamp(rgb[0] + delta, 0, 255) >> 3) << 11
                      | (std::clamp(rgb[1] + delta, 0, 255) >> 2) << 5
                      | (std::clamp(rgb[2] + delta, 0, 255) >> 3));
    }

private:
    static constexpr unsigned photo_width = 160, photo_height = 128;
#ifdef __IMXRT1062__
#define CNTRL_MEMON_PHOTO __attribute__((section(".progmem.memon_artwork")))
#else
#define CNTRL_MEMON_PHOTO
#endif
#include "memon_background.inc"
#undef CNTRL_MEMON_PHOTO
    static_assert(sizeof(photo_pixels) == 3 * photo_width * photo_height);

    struct Layer {
        int left, top, right, bottom, radius;
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(memon_artwork_covers)
#endif
        bool covers(int x, int y) const {
            if (x < left || x > right || y < top || y > bottom) return false;
            const int dx = x - std::clamp(x, left + radius, right - radius);
            const int dy = y - std::clamp(y, top + radius, bottom - radius);
            return dx * dx + dy * dy <= radius * radius;
        }
    };

    static constexpr Layer frame[] = {
        {9,9,86,86,3}, {7,7,88,88,4}, {5,5,90,90,5},
        {3,4,92,93,5}, {2,2,93,92,6}, {1,1,94,94,7},
    };
    static constexpr uint8_t metal[6][3] = {
        {16,18,20}, {36,40,43}, {104,110,113},
        {75,80,84}, {149,155,157}, {52,56,59},
    };
    static constexpr Layer caps[2][3] = {
        {{13,12,82,77,3}, {11,10,84,79,4}, {11,10,84,85,4}},
        {{13,17,82,83,3}, {11,15,84,84,4}, {11,13,84,84,4}},
    };
    uint16_t cap_[4][2][3] = {};
    uint16_t pixel(unsigned x, unsigned y, unsigned tile, bool on, uint16_t background) const {
        for (unsigned i = 0; i < 3; ++i)
            if (caps[on][i].covers(x, y)) return cap_[tile][on][2 - i];
        for (unsigned i = 0; i < 6; ++i)
            if (frame[i].covers(x, y)) return color(metal[i]);
        return background;
    }
};
} // namespace cntrl::ui

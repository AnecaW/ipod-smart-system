/* SPDX-License-Identifier: GPL-3.0-only */

/* Has Apple's scalable fonts make the glyphs of more characters, the way the
 * RepriseOS core does it for the words of an extension (text.c): they go into
 * the set of each font, which then renders those it lacks. */

#include "glyphs.h"
#include "osos-2.0.5.h"
#include "rv_ui.h"

enum { LARGEST = 80 /* tenths of a point: beyond it are the clocks */ };

typedef int (*asker)(void *);

/* Font `i` of those the menus and titles use, NULL for another and *more 0
 * after the last. */
static void *font_at(uint32_t i, int *more)
{
    typedef int (*getter)(void *, int, void *);
    void *list = (void *)FontCache_Instance[2], *entry = NULL;
    *more = list && i < RV_FIELD(list, Array_count, uint32_t);
    if (!*more || !RV_METHOD(list, Array_get_method, getter)(list, (int)i, &entry) || !entry ||
        RV_FIELD(entry, ScaledFontEntry_size, int16_t) > LARGEST)
        return NULL;
    void *font = RV_FIELD(entry, ScaledFontEntry_font, void *);
    return font && RV_METHOD(font, Font_uses_glyph_set_method, asker)(font) ? font : NULL;
}

int apple_glyph_made(uint32_t character)
{
    typedef uint32_t (*getter)(void *, uint32_t);
    int more = 1;
    for (uint32_t i = 0; more; i++) {
        void *font = font_at(i, &more);
        if (font && !RV_METHOD(font, Font_built_glyph_method, getter)(font, character))
            return 0;
    }
    return 1;
}

void apple_glyphs_make(const char *characters)
{
    typedef void *(*set_getter)(void *);
    typedef int (*builder)(void *, uint32_t, uint32_t *);
    int more = 1;
    for (uint32_t i = 0; more; i++) {
        void *font = font_at(i, &more), *set;
        uint32_t made = 0;
        if (!font || !RV_METHOD(font, Font_open_method, asker)(font))
            continue;
        set = RV_METHOD(font, Font_glyph_set_method, set_getter)(font);
        if (!set)
            continue;
        BitSet_AddUtf8(set, characters);
        RV_METHOD(font, Font_build_glyphs_method, builder)(font, GlyphStrikeKind_Append, &made);
    }
    FontCache_BuildAllGlyphs(GlyphStrikeKind_Append); /* the fonts for other scripts */
}

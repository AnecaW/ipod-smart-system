/* SPDX-License-Identifier: GPL-3.0-only */

#include "glyphs.h"
#include "flow.h"
#include "player.h"
#include "rv_libc.h"
#include "state.h"
#include "typing.h"

enum { MISSING = 160, REST_MS = 120 /* the rest of a page comes first */ };

/* A bit for each character that was looked at: 0x80 to 0xffff. */
static uint32_t seen[0x10000 / 32];
static char missing[MISSING];
static uint32_t used, came_ms;

void glyphs_want(const char *text)
{
    while (*text) {
        const char *from = text;
        uint8_t first = (uint8_t)*text++;
        uint32_t code = first, more = first >= 0xf0 ? 3 : first >= 0xe0 ? 2 : first >= 0xc0;
        if (more)
            code &= 0x3fu >> more;
        for (; more && ((uint8_t)*text & 0xc0) == 0x80; more--)
            code = code << 6 | ((uint8_t)*text++ & 0x3f);
        if (more || first >= 0xf8 || code < 0x80 || code > 0xffff || seen[code / 32] >> code % 32 & 1)
            continue;
        uint32_t bytes = (uint32_t)(text - from);
        if (!apple_glyph_made(code)) {
            if (used + bytes >= MISSING)
                return; /* the text comes again when it is drawn anew */
            memcpy(missing + used, from, bytes);
            used += bytes;
            came_ms = clock_ms;
        }
        seen[code / 32] |= 1u << code % 32;
    }
}

/* A sync and another language build them again, with the characters of then. */
void glyphs_forget(void)
{
    memset(seen, 0, sizeof seen);
    used = 0;
}

void glyphs_tick(void)
{
    if (!used || clock_ms - came_ms < REST_MS)
        return;
    missing[used] = 0;
    used = 0;
    apple_glyphs_make(missing);
    /* What shows them already draws them now. */
    browse_refresh();
    wireless_changed();
    flow_texts();
    typing_refresh();
    if (player_shown())
        apple_player_song();
}

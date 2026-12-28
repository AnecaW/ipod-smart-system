/* SPDX-License-Identifier: GPL-3.0-only */

/* Apple's fonts draw only the characters they were told of when the iPod
 * started: those of its own words and of its library. The Raspberry Pi sends
 * names in any script, so glyphs.c looks for the ones that are missing and
 * apple_glyphs.c has them made. */

#ifndef GLYPHS_H
#define GLYPHS_H
#include <stdint.h>

void glyphs_want(const char *text); /* it came from the Raspberry Pi */
void glyphs_tick(void);             /* every poll */
void glyphs_forget(void);           /* Apple may have made its fonts anew */

/* apple_glyphs.c */
int apple_glyph_made(uint32_t character);
void apple_glyphs_make(const char *characters);

#endif

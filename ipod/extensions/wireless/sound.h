/* SPDX-License-Identifier: GPL-3.0-only */

/* The sound of the Raspberry Pi: USB frames land in the link's ring and take
 * the way of the iPod's own songs, through its sound settings to its DAC. The
 * two take turns. With headphones at the Raspberry Pi all of it goes there. */

#ifndef SOUND_H
#define SOUND_H
#include <stdint.h>

void sound_tick(void);  /* every poll: opens, feeds and closes the output */
void sound_close(void);
void sound_output_changed(void); /* the Raspberry Pi told where the sound goes */
void sound_come_home(void);      /* the connection ends: back to the iPod's jack */
void sound_state(uint8_t play_state); /* what the Raspberry Pi plays now */
/* A song of the iPod itself has the output: the Raspberry Pi pauses. */
void sound_yield(void);
int sound_yielded(void);
void sound_take_back(void); /* the listener wants the Raspberry Pi's again */

#endif

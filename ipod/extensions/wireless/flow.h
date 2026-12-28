/* SPDX-License-Identifier: GPL-3.0-only */

/* Apple's own Cover Flow over the albums in a list of the Raspberry Pi. A cover turns round as Apple's albums do. On the
 * back of an album are its songs, on the back of a server the parts of its
 * library.
 *
 * flow.c decides, apple_flow.c answers in the place of Apple's library, and
 * the simulator has a stand-in for it. UI task. */

#ifndef FLOW_H
#define FLOW_H
#include <stdint.h>

struct level;

/* Opens Cover Flow once the first rows of the node are there. */
void flow_open(uint32_t node, const char *title);
void flow_changed(struct level *level); /* rows have come, or none will */
void flow_cover_came(void);
void flow_texts(void); /* to be drawn again */
void flow_tick(void); /* every poll */
/* The answers to a Select on a server; 1 when it was Cover Flow's. */
int flow_node(uint16_t id, uint32_t node, const char *title);
int flow_result(uint16_t id, uint8_t code, const char *text);
void flow_lost(void); /* the Raspberry Pi has gone or starts afresh */
void flow_unload(void);

/* What Apple's code asks while one is open. */
int flow_active(void);
const char *flow_name(void); /* for the title bar, NULL for Apple's own */
uint32_t flow_place(void);   /* the cover it opens on */
uint32_t flow_count(void);
const char *flow_title(uint32_t index);
const char *flow_detail(uint32_t index);
const uint16_t *flow_cover(uint32_t index); /* 128 x 128 RGB565, NULL for none yet */
uint32_t flow_back_count(void);
const char *flow_back_title(uint32_t row);
const char *flow_back_detail(uint32_t row);

/* What happens on the screen. An event answers 1 for Apple's code to go on
 * with it. */
void flow_entered(void *flow); /* it is on top */
void flow_covered(void);       /* another screen is, or it closes */
void flow_closed(void *flow);
int flow_select(uint32_t index);
int flow_play(uint32_t index);
int flow_back_select(uint32_t row);
int flow_back_play(uint32_t row);
int flow_menu(void);
int flow_changes(void); /* one set of covers makes way for another: no input */
int flow_left(void);    /* the covers have flown off */
void flow_started(uint32_t index, uint32_t row); /* a song was chosen */

/* apple_flow.c: puts the above in Apple's place. */
int apple_flow_push(void *flow); /* 0 when the screen cannot open */
int apple_flow_index(void);      /* the cover in the middle, -1 off the screen */
void apple_flow_covers(void);    /* the covers and how many there are */
void apple_flow_cover(uint32_t index); /* one cover has another picture */
void apple_flow_texts(void);     /* the text of the cover in the middle */
void apple_flow_back(void);      /* the rows of the back */
void apple_flow_turn(void);      /* turns the cover, as Select does */
void apple_flow_turn_back(void); /* ... and Menu */
int apple_flow_moves(void);
void apple_flow_leave(void);     /* the covers fly off, then flow_left */
void apple_flow_refill(uint32_t index); /* other covers, and the one in the middle */
void apple_flow_unload(void);

#endif

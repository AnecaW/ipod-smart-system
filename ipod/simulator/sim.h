/* SPDX-License-Identifier: GPL-3.0-only */

/* What sim.c, the core, and apple.c, Apple's screens, share. */

#ifndef SIM_H
#define SIM_H
#include "rv_api.h"

enum { SIM_APPLE = 40 }; /* the kind of a screen of Apple's */

struct frame {
    const struct rv_screen *screen;
    struct rv_context ctx;
    uint32_t selected;
    uint32_t since_tick;
    int look; /* the LOOK_ of a list */
    struct frame *below;
};
extern struct frame *top;
extern int redraws;
extern uint64_t now_ms;
extern int simulated_player_playing;

/* Opens a screen that is not among the extension's. */
struct frame *sim_push(const struct rv_screen *screen, void *arg);

/* apple.c */
extern const struct rv_screen sim_now, sim_flow, sim_typing;
void apple_input(int kind, int button, int delta);
void apple_covered(struct frame *f);
void apple_uncovered(struct frame *f);
void apple_closed(struct frame *f);
void apple_tick(void);

#endif

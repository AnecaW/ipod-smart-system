/* SPDX-License-Identifier: GPL-3.0-only */
#ifndef PHONE_H
#define PHONE_H
#include "state.h"

void phone_receive(struct reader *r);
void phone_reset(int gone);
void phone_tick(void);
void phone_open(const struct rv_context *ctx);
const char *phone_caption(const struct rv_context *ctx);
enum { PHONE_SCREENS = 3 };
extern const struct rv_screen phone_screens[PHONE_SCREENS];

#endif

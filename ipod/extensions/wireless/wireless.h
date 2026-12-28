/* SPDX-License-Identifier: GPL-3.0-only */

#ifndef WIRELESS_H
#define WIRELESS_H
#include "state.h"

enum { WIRELESS_SCREENS = 14 };
extern const struct rv_screen wireless_screens[WIRELESS_SCREENS];
/* What stands under a picture: the network, the account, the server. */
const char *wifi_caption(const struct rv_context *ctx);
const char *network_caption(const struct rv_context *ctx);
const char *spotify_caption(const struct rv_context *ctx);
const char *mornye_caption(const struct rv_context *ctx);

#endif

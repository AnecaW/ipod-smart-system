/* SPDX-License-Identifier: GPL-3.0-only */

/* The pictures beside the rows of a list, as Apple's Albums and Playlists have
 * them. lists.c decides what a row shows and has the covers fetched;
 * apple_lists.c puts them into Apple's rows, and the simulator has a stand-in
 * for it. All of it runs on the UI task. */

#ifndef LISTS_H
#define LISTS_H
#include <stdint.h>

struct level;

/* Pictures of the iPod's own, for a row without a cover. */
enum stock_picture {
    PICTURE_NONE, PICTURE_ALBUM, PICTURE_ARTIST, PICTURE_SONG, PICTURE_PLAYLIST,
    PICTURE_ALL_SONGS,
    ICON_PLAYLIST, ICON_FOLDER, /* small ones */
};

struct row;
enum stock_picture row_picture(const struct row *row);

/* The core asks for a text of `level`: what is asked next is about it too. */
void list_drawn(struct level *level);
/* The cover of a row of the list that was drawn last, a BMap of 55 x 55, or
 * NULL and what stands in for it. */
const void *list_picture(uint32_t index, enum stock_picture *instead);
void lists_tick(void);
void lists_cover_came(void);
void lists_unload(void); /* gives the covers back */

/* apple_lists.c: `look` is a LOOK_; called when a list is about to open. */
void apple_list_open(void *controller, uint8_t look);
uint32_t apple_stock_picture(enum stock_picture picture); /* a BMap, 0 for none */

#endif

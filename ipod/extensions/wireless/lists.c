/* SPDX-License-Identifier: GPL-3.0-only */

#include "lists.h"
#include "rv_libc.h"
#include "state.h"

enum {
    COVERS = 16,  /* four screens of rows */
    WANTED = 5,   /* the rows on the screen, and one that is half on it */
    REST_MS = 80, /* the wheel stands still: the covers are asked for */
};

static struct art covers[COVERS];
static uint32_t used[COVERS], uses;
static struct {
    uint32_t id[WANTED], ms;
    unsigned next;
} wanted;
static struct level *drawn;

void list_drawn(struct level *level)
{
    drawn = level;
}

void lists_unload(void)
{
    art_unregister(covers);
    for (unsigned i = 0; i < COVERS; i++) {
        art_free(covers + i);
        used[i] = 0;
    }
    memset(&wanted, 0, sizeof wanted);
    drawn = NULL;
}

static const void *cover(uint32_t id)
{
    for (unsigned i = 0; i < COVERS; i++)
        if (covers[i].id == id) {
            used[i] = ++uses;
            if (covers[i].ready)
                return covers[i].bmap;
        }
    for (unsigned i = 0; i < WANTED; i++)
        if (wanted.id[i] == id)
            return NULL;
    wanted.id[wanted.next++ % WANTED] = id;
    wanted.ms = clock_ms;
    return NULL;
}

enum stock_picture row_picture(const struct row *row)
{
    if (row->kind == ROW_KIND_TRACK)
        return PICTURE_SONG;
    if (row->kind != ROW_KIND_NODE)
        return PICTURE_NONE;
    return row->flags & ROW_FLAG_ARTIST ? PICTURE_ARTIST
           : row->look == LOOK_TITLES   ? PICTURE_ALBUM
                                        : PICTURE_PLAYLIST;
}

const void *list_picture(uint32_t index, enum stock_picture *instead)
{
    struct row *row = drawn && drawn->known ? level_row(drawn, index) : NULL;
    *instead = PICTURE_NONE;
    if (!row)
        return NULL;
    if (drawn->look == LOOK_ICONS) {
        *instead = row->kind == ROW_KIND_NODE && row->look == LOOK_ICONS ? ICON_FOLDER
                                                                         : ICON_PLAYLIST;
        return NULL;
    }
    *instead = row_picture(row);
    if (index == 0 && drawn->flags & LIST_FLAG_HEADED)
        *instead = PICTURE_ALL_SONGS; /* the first row of the albums */
    return row->art ? cover(row->art) : NULL;
}

/* Rows that fly by under the wheel ask for nothing. */
void lists_tick(void)
{
    if (!wanted.next || clock_ms - wanted.ms < REST_MS)
        return;
    art_register(covers, COVERS, ART_SIZE_ROW);
    for (unsigned w = 0; w < WANTED; w++) {
        uint32_t id = wanted.id[w];
        unsigned slot = 0;
        for (unsigned i = 0; i < COVERS && id; i++) {
            if (covers[i].id == id) {
                slot = i;
                break;
            }
            if (used[i] < used[slot])
                slot = i;
        }
        if (id) {
            art_want(covers + slot, id);
            if (!covers[slot].asked && !covers[slot].ready)
                return; /* the queue is full: the next tick goes on */
            used[slot] = ++uses;
            wanted.id[w] = 0;
        }
    }
    wanted.next = 0;
}

void lists_cover_came(void)
{
    static uint32_t shown;
    uint32_t ready = 0;
    for (unsigned i = 0; i < COVERS; i++)
        if (covers[i].ready)
            ready += covers[i].id;
    if (ready != shown)
        browse_refresh();
    shown = ready;
}

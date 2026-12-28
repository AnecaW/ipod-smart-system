/* SPDX-License-Identifier: GPL-3.0-only */

/* Apple's own Search screen: a strip of letters under the wheel over a list.
 * typing.c looks for songs with it and has passwords, names and addresses
 * typed into it. apple_typing.c puts typing.c in the place of Apple's search,
 * and the simulator has a stand-in for it. All of it runs on the UI task. */

#ifndef TYPING_H
#define TYPING_H
#include "lists.h"
#include "rv_api.h"

struct level;

/* A search in Spotify or Mornye, while the listener types. */
void search_open(uint8_t service);

enum typing_kind { TYPING_TEXT, TYPING_SECRET, TYPING_ADDRESS, TYPING_PIN };
/* Asks for a line of text, which `done` gets once the screen has gone. */
void typing_open(rv_text_id title, enum typing_kind kind, const char *initial,
                 void (*done)(const char *text));

/* From the messages; 1 when the request was a search's. */
int typing_node(uint16_t id, uint32_t node, const char *title);
int typing_result(uint16_t id, uint8_t code, const char *text);
void typing_changed(const struct level *level);
void typing_refresh(void); /* its texts are drawn again */
void typing_lost(void); /* the Raspberry Pi has gone or starts afresh */
void typing_tick(void); /* every poll */
int typing_active(void);
void typing_unload(void);

/* What Apple's screen asks. */
const char *typing_title(void);   /* the bar and the first row; NULL: it is a search */
const char *typing_text(void);    /* what is typed */
uint32_t typing_count(void);      /* the rows under the first */
const char *typing_row(uint32_t index, const char **detail, enum stock_picture *picture);
/* ... and what it tells. */
void typing_typed(const char *text); /* a search: all of it */
void typing_chosen(uint32_t index);
void typing_play(uint32_t index);
void typing_left(void);   /* the screen goes, and may still draw while it does */
void typing_closed(void); /* it has gone */

/* The strip has Apple's letters for a search. For the rest it has keys of its
 * own, numbered from the left. */
enum typing_key {
    KEY_SET = 0x6e00,     /* and the number of the set of characters it turns to */
    KEY_DONE = 0x6e80,
    KEY_CHARACTER = 0x7000, /* and the character */
    KEY_SPACE = 0x6fa5, KEY_DELETE = 0x6fa6, /* Apple's, for Next and Previous */
};
uint32_t typing_keys(void);
uint32_t typing_key_at(uint32_t index);
uint32_t typing_first_key(void);         /* the first that is a character */
const char *typing_key_text(uint32_t key);
void typing_pressed(uint32_t key);
void typing_held(uint32_t key, int center); /* the center button, or Previous or Next */
void typing_turn(void);                     /* Play: the next set of characters */

/* apple_typing.c */
int apple_typing_push(void); /* 0 when Apple's screen cannot be had */
void apple_typing_pop(void);
void apple_typing_rows(void);    /* the rows have changed */
void apple_typing_text(void);    /* the text has */
void apple_typing_letters(void); /* the strip has other keys */
void apple_typing_unload(void);

#endif

/* SPDX-License-Identifier: GPL-3.0-only */

#include "typing.h"
#include "player.h"
#include "rv_libc.h"
#include "state.h"

enum {
    TEXT_BYTES = 128, PIN_BYTES = 6, SECRET_BYTES = 63, /* as WPA has them */
    REST_MS = 300,    /* the listener pauses: the words are sent */
    REVEAL_MS = 1200, /* how long a secret shows its last character */
};

enum set { SMALL, CAPITAL, DIGITS, SETS };

static struct {
    uint8_t open;
    uint32_t typed_ms;
    char text[TEXT_BYTES];
    /* a search */
    uint8_t service;
    uint8_t changed;  /* the text, since it was sent */
    uint16_t request; /* the one that is on its way */
    struct level *results;
    /* a line of text */
    void (*done)(const char *text); /* NULL for a search */
    rv_text_id title;
    uint8_t kind, set, show, revealing;
} typing;

static void drop_results(void)
{
    struct level *results = typing.results;
    typing.results = NULL;
    if (results)
        level_free(results);
}

/* Searching */

void search_open(uint8_t service)
{
    if (!linked()) {
        alert_no_module();
        return;
    }
    if (typing.open)
        return;
    drop_results();
    memset(&typing, 0, sizeof typing);
    typing.service = service;
    typing.open = (uint8_t)apple_typing_push();
}

static void send(void)
{
    struct writer w;
    write_begin(&w, MSG_SEARCH);
    write_u8(&w, typing.service);
    write_text(&w, typing.text);
    poll_faster();
    typing.request = write_send(&w);
    if (typing.request)
        typing.changed = 0;
}

int typing_node(uint16_t id, uint32_t node, const char *title)
{
    if (!id || id != typing.request)
        return 0;
    typing.request = 0;
    if (!typing.open || !*typing.text)
        return 1;
    drop_results();
    typing.results = level_open(node, title);
    if (typing.results)
        typing.results->look = LOOK_COVERS;
    return 1;
}

int typing_result(uint16_t id, uint8_t code, const char *text)
{
    if (!id || id != typing.request)
        return 0;
    typing.request = 0;
    drop_results();
    if (typing.open) {
        apple_typing_rows();
        if (code != RESULT_OK && code != RESULT_NOT_FOUND)
            result_alert(code, text);
    }
    return 1;
}

void typing_changed(const struct level *level)
{
    if (typing.open && level == typing.results)
        apple_typing_rows();
}

void typing_lost(void)
{
    typing.request = 0;
    typing.changed = *typing.text != 0;
    drop_results();
    if (typing.open)
        apple_typing_rows();
}

void typing_tick(void)
{
    if (!typing.open)
        return;
    if (typing.revealing && clock_ms - typing.typed_ms > REVEAL_MS) {
        typing.revealing = 0;
        apple_typing_text();
    }
    if (typing.changed && !typing.request && linked() && clock_ms - typing.typed_ms > REST_MS)
        send();
}

void typing_refresh(void)
{
    if (!typing.open)
        return;
    apple_typing_rows();
    apple_typing_text();
}

int typing_active(void)
{
    return typing.open;
}

void typing_unload(void)
{
    apple_typing_unload();
    typing.open = 0;
}

/* A line of text */

void typing_open(rv_text_id title, enum typing_kind kind, const char *initial,
                 void (*done)(const char *text))
{
    if (typing.open)
        return;
    drop_results();
    memset(&typing, 0, sizeof typing);
    typing.title = title;
    typing.kind = (uint8_t)kind;
    typing.done = done;
    typing.set = kind == TYPING_PIN || (kind == TYPING_ADDRESS && *initial <= '9') ? DIGITS : SMALL;
    rv_copy_utf8(typing.text, sizeof typing.text, initial);
    typing.open = (uint8_t)apple_typing_push();
}

static const char *characters(void)
{
    static const char *const sets[SETS] = {
        [SMALL] = "abcdefghijklmnopqrstuvwxyz",
        [CAPITAL] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        [DIGITS] = "0123456789.-_@!?#$%&*+=/\\:;,'\"()<>[]{}|^~`",
    };
    if (typing.set == DIGITS && typing.kind == TYPING_PIN)
        return "0123456789";
    if (typing.set == DIGITS && typing.kind == TYPING_ADDRESS)
        return "0123456789.:/-_@~";
    return sets[typing.set];
}

uint32_t typing_first_key(void)
{
    return typing.kind == TYPING_PIN ? 0 : SETS - 1;
}

uint32_t typing_keys(void)
{
    return typing_first_key() + strlen(characters()) + 1;
}

uint32_t typing_key_at(uint32_t index)
{
    uint32_t turns = typing_first_key(), count = strlen(characters());
    if (index < turns)
        return KEY_SET + (index < typing.set ? index : index + 1);
    if (index - turns < count)
        return KEY_CHARACTER + (uint8_t)characters()[index - turns];
    return index - turns == count ? KEY_DONE : 0;
}

const char *typing_key_text(uint32_t key)
{
    static const char *const names[SETS] = {"abc", "ABC", "123"};
    static char character[2];
    if (key == KEY_DONE)
        return rv_text(self, RV_TEXT(done));
    if (key - KEY_SET < SETS)
        return names[key - KEY_SET];
    character[0] = (char)(key - KEY_CHARACTER);
    return character;
}

static void turn_to(uint32_t set)
{
    typing.set = (uint8_t)set;
    apple_typing_letters();
}

void typing_turn(void)
{
    if (typing.kind != TYPING_PIN)
        turn_to((typing.set + 1u) % SETS);
}

static void add(char character)
{
    uint32_t length = strlen(typing.text);
    uint32_t most = typing.kind == TYPING_PIN      ? PIN_BYTES
                    : typing.kind == TYPING_SECRET ? SECRET_BYTES
                                                   : TEXT_BYTES - 1;
    if (length >= most)
        return;
    typing.text[length] = character;
    typing.text[length + 1] = 0;
    typing.typed_ms = clock_ms;
    typing.revealing = typing.kind == TYPING_SECRET;
}

static void delete_last(void)
{
    uint32_t length = strlen(typing.text);
    /* The first text may be UTF-8: a whole character goes. */
    while (length && (typing.text[--length] & 0xc0) == 0x80)
        ;
    typing.text[length] = 0;
    typing.revealing = 0;
}

static char accepted[TEXT_BYTES];
static void (*accepts)(const char *text);

static void hand_over(void *arg)
{
    char text[TEXT_BYTES];
    (void)arg;
    memcpy(text, accepted, sizeof text);
    memset(accepted, 0, sizeof accepted);
    accepts(text);
    memset(text, 0, sizeof text);
}

/* The text goes over once the screen has gone: it may open the next one. */
static void accept(void)
{
    memcpy(accepted, typing.text, sizeof accepted);
    accepts = typing.done;
    apple_typing_pop();
    later(hand_over, NULL);
}

void typing_pressed(uint32_t key)
{
    if (key == KEY_DONE) {
        accept();
        return;
    }
    if (key - KEY_SET < SETS) {
        turn_to(key - KEY_SET);
        return;
    }
    if (key == KEY_DELETE)
        delete_last();
    else if (key == KEY_SPACE && typing.kind == TYPING_ADDRESS)
        add('.');
    else if (key == KEY_SPACE && typing.kind != TYPING_PIN)
        add(' ');
    else if (key - KEY_CHARACTER < 0x80)
        add((char)(key - KEY_CHARACTER));
    apple_typing_text();
}

/* As in a search: Previous clears the text, and the center button is done. */
void typing_held(uint32_t key, int center)
{
    if (center) {
        accept();
    } else if (key == KEY_DELETE) {
        typing.text[0] = 0;
        apple_typing_text();
    }
}

/* What Apple's screen asks */

const char *typing_title(void)
{
    return typing.done ? rv_text(self, typing.title) : NULL;
}

const char *typing_text(void)
{
    static const char dot[] = "\xe2\x80\xa2";
    static char hidden[SECRET_BYTES * (sizeof dot - 1) + 1];
    uint32_t used = 0;
    if (typing.kind != TYPING_SECRET || typing.show)
        return typing.text;
    for (const char *at = typing.text; *at; at++) {
        if (typing.revealing && !at[1]) {
            hidden[used++] = *at;
        } else {
            memcpy(hidden + used, dot, sizeof dot - 1);
            used += sizeof dot - 1;
        }
    }
    hidden[used] = 0;
    return hidden;
}

uint32_t typing_count(void)
{
    if (typing.done)
        return typing.kind == TYPING_SECRET ? 2 : 1;
    return typing.results && typing.results->known ? typing.results->total : 0;
}

const char *typing_row(uint32_t index, const char **detail, enum stock_picture *picture)
{
    *detail = "";
    *picture = PICTURE_NONE;
    if (typing.done) {
        if (index)
            return rv_text(self, typing.show ? RV_TEXT(hide_password) : RV_TEXT(show_password));
        *detail = rv_text(self, RV_TEXT(hold_center));
        return rv_text(self, RV_TEXT(done));
    }
    const struct row *row = index < typing_count() ? level_row(typing.results, index) : NULL;
    if (!row)
        return rv_text(self, RV_TEXT(loading));
    *detail = row->detail;
    *picture = row_picture(row);
    return row->title;
}

/* ... and what it tells */

/* Apple's search writes small letters, and a capital after a space. */
void typing_typed(const char *text)
{
    int capital = 0;
    rv_copy_utf8(typing.text, sizeof typing.text, text);
    for (char *at = typing.text; *at; at++) {
        if (*at == ' ') {
            capital = 1;
        } else if (*at >= 'A' && *at <= 'Z') {
            if (!capital)
                *at = (char)(*at + ('a' - 'A'));
            capital = 0;
        }
    }
    typing.typed_ms = clock_ms;
    typing.changed = *typing.text != 0;
    if (!*typing.text) {
        typing.request = 0;
        drop_results();
        apple_typing_rows();
    }
    poll_faster();
}

void typing_chosen(uint32_t index)
{
    if (typing.done && index) {
        typing.show ^= 1;
        apple_typing_text();
        apple_typing_rows();
    } else if (typing.done) {
        accept();
    } else if (typing.results && index < typing_count()) {
        row_choose(typing.results, index);
    }
}

/* Play on a song plays it, as in Apple's lists. */
void typing_play(uint32_t index)
{
    const struct row *row = typing.done || index >= typing_count()
                                ? NULL
                                : level_row(typing.results, index);
    if (row && row->kind == ROW_KIND_TRACK)
        row_choose(typing.results, index);
    else if (player_shown())
        player_toggle();
}

void typing_left(void)
{
    typing.open = 0;
    typing.request = 0;
}

void typing_closed(void)
{
    drop_results();
    memset(&typing, 0, sizeof typing); /* a password leaves no copy behind */
}

/* SPDX-License-Identifier: GPL-3.0-only */

#include "flow.h"
#include "player.h"
#include "rv_libc.h"
#include "rv_ui.h"
#include "sound.h"
#include "state.h"

enum {
    SIDE = 4, SLOTS = 2 * SIDE + 1, /* the covers that can be on screen */
    REST_MS = 120,  /* the wheel stands still: the covers around are asked for */
    AHEAD_MS = 500, /* ... and the songs of the one in the middle */
    PATIENCE_MS = 6000, /* for the first rows, and for a back to turn to */
    BEGIN_MS = 100,     /* a movement shows in the next frame */
    CHANGE_MS = 2000,   /* no change of covers takes longer */
};

/* One set of covers: a list of the Raspberry Pi, and what is behind the cover
 * that was turned last. */
struct deck {
    struct level *level, *back;
    int32_t turned;     /* the cover `back` belongs to, -1 for none */
    uint32_t place;     /* the cover in the middle when it was left */
    struct art covers[SLOTS];
    struct deck *below; /* where Menu goes back to */
};

/* A screen. The albums of a server take the place of the servers in the same
 * one, since Apple's code has a single view for the covers. From a list it
 * opens another, so there may be several; `flow` is the one last on top. */
struct flow {
    struct deck *deck, *coming;
    int32_t at;
    uint32_t moved_ms, turning_ms, change_ms;
    uint16_t asked;  /* the request that opens a server */
    uint8_t shown;
    uint8_t turning; /* the cover turns once its rows are there */
    uint8_t returns; /* Menu came back to these covers: one shows its back */
    enum { STILL, WAITS, TURNS_BACK, LEAVES, ARRIVES } change;
    struct flow *next;
};
static struct flow *flows, *flow;
static struct flow *opening; /* waits for its first rows */
static uint32_t opening_ms;

int flow_active(void)
{
    return flow != NULL;
}

/* Decks */

static struct deck *deck_new(uint32_t node, const char *title)
{
    struct deck *d = rv_alloc(self, sizeof *d);
    if (!d)
        return NULL;
    d->turned = -1;
    d->level = level_open(node, title);
    if (d->level && art_register(d->covers, SLOTS, ART_SIZE_COVER))
        return d;
    if (d->level)
        level_free(d->level);
    rv_free(self, d);
    return NULL;
}

static void drop_back(struct deck *d)
{
    if (d->back)
        level_free(d->back);
    d->back = NULL;
    d->turned = -1;
}

static void deck_free(struct deck *d)
{
    if (!d)
        return;
    art_unregister(d->covers);
    for (unsigned i = 0; i < SLOTS; i++)
        art_free(d->covers + i);
    drop_back(d);
    level_free(d->level);
    rv_free(self, d);
}

static void flow_free(struct flow *f)
{
    while (f->deck) {
        struct deck *below = f->deck->below;
        deck_free(f->deck);
        f->deck = below;
    }
    deck_free(f->coming);
    rv_free(self, f);
}

/* Opening and closing */

void flow_open(uint32_t node, const char *title)
{
    if (!linked()) {
        alert_no_module();
        return;
    }
    if (opening)
        return;
    struct flow *f = rv_alloc(self, sizeof *f);
    if (!f)
        return;
    f->at = -1;
    f->deck = deck_new(node, title);
    if (!f->deck) {
        rv_free(self, f);
        return;
    }
    opening = f;
    opening_ms = clock_ms;
    if (f->deck->level->known)
        flow_changed(f->deck->level);
}

static void give_up(void)
{
    struct flow *f = opening;
    opening = NULL;
    if (f)
        flow_free(f);
}

/* Apple's view makes its covers when it opens, so the number of rows has to
 * be known by then. */
static void push(void *arg)
{
    struct flow *f = arg;
    if (f != opening)
        return;
    struct level *level = f->deck->level;
    for (uint32_t i = 0; i < PAGE && i < level->total; i++) {
        const struct row *row = level_row(level, i);
        if (row && row->flags & ROW_FLAG_LAST_USED)
            f->deck->place = i;
    }
    struct flow *before = flow;
    f->next = flows;
    flows = flow = f;
    opening = NULL;
    if (!apple_flow_push(f)) {
        uint32_t node = level->node;
        char title[NAME_BYTES];
        rv_copy_utf8(title, sizeof title, level->title);
        flow_closed(f);
        flow = before;
        browse_open(node, title, LOOK_COVERS); /* Apple's list has the same rows */
    }
}

/* Whether the first rows of a deck can be shown; tells why not. */
static int filled(const struct level *level)
{
    if (!level->failed && !level->total) /* level_failed tells of the other */
        alert(RV_TEXT(nothing_here), NULL);
    return level->total != 0;
}

/* The rows of the back are there: the cover that waits for them turns. */
static void back_came(struct flow *f)
{
    struct deck *d = f->deck;
    int turn = f->turning && d->turned == f->at && f->shown;
    f->turning = 0;
    if (f != flow)
        return;
    if (!turn)
        apple_flow_back();
    else if (filled(d->back))
        apple_flow_turn();
}

/* The albums a server's back was asked for are there. */
static void deck_came(struct flow *f)
{
    if (f == flow && f->shown && f->change == WAITS && filled(f->coming->level)) {
        f->change = TURNS_BACK;
        f->change_ms = clock_ms;
        apple_flow_turn_back();
        return;
    }
    deck_free(f->coming);
    f->coming = NULL;
    f->change = STILL;
}

static void covers_changed(struct flow *f)
{
    f->moved_ms = clock_ms - REST_MS;
    if (f != flow || f->change != STILL)
        return;
    apple_flow_covers();
    apple_flow_texts();
    for (int32_t index = f->at - SIDE; f->at >= 0 && index <= f->at + SIDE; index++)
        if (index >= 0 && (uint32_t)index < flow_count())
            apple_flow_cover((uint32_t)index);
}

void flow_texts(void)
{
    if (!flow || !flow->shown || flow->change != STILL)
        return;
    apple_flow_texts();
    apple_flow_back();
}

void flow_changed(struct level *level)
{
    if (opening && level == opening->deck->level) {
        if (filled(level))
            later(push, opening);
        else
            give_up();
        return;
    }
    for (struct flow *f = flows; f; f = f->next) {
        if (f->coming && level == f->coming->level && f->change == WAITS)
            deck_came(f);
        else if (level == f->deck->back)
            back_came(f);
        else if (level == f->deck->level)
            covers_changed(f);
        else
            continue;
        return;
    }
}

void flow_closed(void *closed)
{
    struct flow *f = closed;
    for (struct flow **at = &flows; *at; at = &(*at)->next)
        if (*at == f) {
            *at = f->next;
            break;
        }
    if (flow == f)
        flow = NULL;
    flow_free(f);
}

void flow_entered(void *entered)
{
    flow = entered;
    if (!flow)
        return;
    flow->shown = 1;
    flow->at = -1;
    flow->moved_ms = clock_ms;
}

/* Puts the covers of a deck in the place of those before. */
static void show_deck(struct deck *d, int returns)
{
    flow->deck = d;
    flow->returns = (uint8_t)returns;
    flow->at = -1;
    flow->moved_ms = clock_ms;
    flow->change = ARRIVES;
    flow->change_ms = clock_ms;
    apple_flow_refill(d->place);
}

/* The deck that comes in, or the one below. */
static void next_deck(void)
{
    struct deck *d = flow->deck;
    if (flow->coming) {
        flow->coming->below = d;
        d = flow->coming;
        flow->coming = NULL;
        show_deck(d, 0);
    } else {
        show_deck(d->below, 1);
        deck_free(d);
    }
}

void flow_covered(void)
{
    if (!flow)
        return;
    if (flow->change == LEAVES) /* the end of it will not be heard */
        next_deck();
    flow->shown = flow->turning = 0;
    flow->change = STILL;
}

void flow_lost(void)
{
    give_up();
    for (struct flow *f = flows; f; f = f->next)
        f->asked = f->turning = 0;
}

void flow_unload(void)
{
    apple_flow_unload();
    give_up();
    while (flows)
        flow_closed(flows);
}

/* What the screen shows */

const char *flow_name(void)
{
    return flow->deck->level->node == NODE_SERVERS ? rv_text(self, RV_TEXT(mornye)) : NULL;
}

uint32_t flow_place(void)
{
    return flow->deck->place;
}

uint32_t flow_count(void)
{
    const struct level *level = flow->deck->level;
    return level->known ? level->total : 0;
}

const char *flow_title(uint32_t index)
{
    struct row *row = level_row(flow->deck->level, index);
    return row ? row->title : "";
}

const char *flow_detail(uint32_t index)
{
    struct row *row = level_row(flow->deck->level, index);
    if (flow->asked && (int32_t)index == flow->at)
        return rv_text(self, RV_TEXT(connecting));
    return row ? row->detail : "";
}

const uint16_t *flow_cover(uint32_t index)
{
    struct row *row = level_row(flow->deck->level, index);
    struct art *art = flow->deck->covers + index % SLOTS;
    if (!row || !row->art || !art->ready || art->id != row->art)
        return NULL;
    art->used = 1; /* the view has it now */
    return art->pixels;
}

static struct row *back_row(uint32_t index)
{
    return flow->deck->back ? level_row(flow->deck->back, index) : NULL;
}

uint32_t flow_back_count(void)
{
    const struct level *back = flow->deck->back;
    return back && back->known ? back->total : 0;
}

const char *flow_back_title(uint32_t index)
{
    struct row *row = back_row(index);
    return row ? row->title : "";
}

/* Apple has the length of a song there. */
const char *flow_back_detail(uint32_t index)
{
    struct row *row = back_row(index);
    return row && row->kind == ROW_KIND_TRACK ? row->detail : "";
}

/* The covers around the one in the middle, nearest first. */
static void want_covers(void)
{
    struct deck *d = flow->deck;
    for (int32_t away = 0; away <= SIDE; away++)
        for (int side = 1; side >= (away ? -1 : 1); side -= 2) {
            int32_t index = flow->at + side * away;
            if (index < 0 || (uint32_t)index >= flow_count())
                continue;
            struct row *row = level_row(d->level, (uint32_t)index);
            if (row && row->art)
                art_want(d->covers + index % SLOTS, row->art);
        }
}

void flow_cover_came(void)
{
    if (!flow || flow->at < 0 || flow->change == LEAVES)
        return;
    const struct deck *d = flow->deck;
    for (int32_t index = flow->at - SIDE; index <= flow->at + SIDE; index++)
        if (index >= 0 && (uint32_t)index < flow_count()) {
            const struct art *art = d->covers + index % SLOTS;
            const struct row *row = level_row(d->level, (uint32_t)index);
            if (row && art->ready && !art->used && art->id == row->art)
                apple_flow_cover((uint32_t)index);
        }
}

/* What is on the back of the cover `index`, or NULL for one that does not turn
 * by itself. */
static struct level *back_of(uint32_t index)
{
    struct deck *d = flow->deck;
    struct row *row = level_row(d->level, index);
    if (d->turned == (int32_t)index)
        return d->back;
    if (!row || row->kind != ROW_KIND_NODE)
        return NULL;
    drop_back(d);
    d->back = level_open(row->item, row->title);
    if (d->back)
        d->turned = (int32_t)index;
    return d->back;
}

/* One set of covers makes way for another. */
static void go_on(void)
{
    uint32_t since = clock_ms - flow->change_ms;
    if (!flow_changes() || since < BEGIN_MS)
        return;
    if (since < CHANGE_MS && (flow->change == LEAVES || apple_flow_moves()))
        return;
    if (flow->change == TURNS_BACK) {
        flow->deck->place = (uint32_t)flow->at;
        flow->change = LEAVES;
        flow->change_ms = clock_ms;
        apple_flow_leave();
    } else if (flow->change == LEAVES) { /* its end was not heard */
        next_deck();
    } else {
        struct deck *d = flow->deck;
        flow->change = STILL;
        if (flow->returns && d->back && d->back->known && d->turned == (int32_t)d->place)
            apple_flow_turn();
    }
}

void flow_tick(void)
{
    if (opening && clock_ms - opening_ms > PATIENCE_MS) {
        give_up();
        result_alert(RESULT_TIMEOUT, NULL);
    }
    if (!flow || !flow->shown)
        return;
    int index = apple_flow_index();
    if (index < 0)
        return;
    go_on();
    if (index != flow->at) {
        flow->at = index;
        flow->moved_ms = clock_ms;
        flow->turning = 0;
        return;
    }
    if (flow->turning && clock_ms - flow->turning_ms > PATIENCE_MS) {
        flow->turning = 0;
        result_alert(RESULT_TIMEOUT, NULL);
    }
    uint32_t still = clock_ms - flow->moved_ms;
    if (still >= REST_MS)
        want_covers();
    if (still >= AHEAD_MS && !flow->asked) /* it turns with its songs in place */
        back_of((uint32_t)index);
}

/* What the buttons do */

int flow_changes(void)
{
    return flow->change != STILL && flow->change != WAITS;
}

static void turn_soon(uint32_t index)
{
    flow->at = (int32_t)index;
    flow->turning = 1;
    flow->turning_ms = clock_ms;
    if (flow->deck->back->known)
        back_came(flow);
}

/* Select on a cover. A server connects first and turns once it has; an album
 * whose songs are still on their way turns with them. */
int flow_select(uint32_t index)
{
    struct deck *d = flow->deck;
    struct row *row = level_row(d->level, index);
    if (!row || flow->asked || flow->turning)
        return 0;
    if (row->kind == ROW_KIND_SERVER) {
        if (d->turned == (int32_t)index && d->back)
            return 1;
        flow->asked = row_send(MSG_SELECT, d->level, index);
        flow->at = (int32_t)index;
        apple_flow_texts();
        return 0;
    }
    struct level *back = row->kind == ROW_KIND_NODE ? back_of(index) : NULL;
    if (back && back->known && back->total)
        return 1;
    if (back)
        turn_soon(index);
    else
        row_choose(d->level, index);
    return 0;
}

/* Menu leaves the albums of a server for the servers. */
int flow_menu(void)
{
    if (!flow->deck->below)
        return 1;
    flow->change = LEAVES;
    flow->change_ms = clock_ms;
    apple_flow_leave();
    return 0;
}

int flow_left(void)
{
    if (flow->change != LEAVES)
        return flow->change == STILL;
    next_deck();
    return 0;
}

static struct flow *asking(uint16_t id)
{
    for (struct flow *f = flows; id && f; f = f->next)
        if (f->asked == id)
            return f;
    return NULL;
}

/* The server is connected: `node` holds the parts of its library. */
int flow_node(uint16_t id, uint32_t node, const char *title)
{
    struct flow *f = asking(id);
    if (!f)
        return 0;
    f->asked = 0;
    drop_back(f->deck);
    if (f != flow || !f->shown)
        return 1;
    apple_flow_texts();
    f->deck->back = level_open(node, title);
    if (!f->deck->back)
        return 1;
    f->deck->turned = f->at;
    turn_soon((uint32_t)f->at);
    return 1;
}

int flow_result(uint16_t id, uint8_t code, const char *text)
{
    struct flow *f = asking(id);
    if (!f)
        return 0;
    f->asked = 0;
    if (f == flow)
        apple_flow_texts();
    if (code != RESULT_OK)
        result_alert(code, text);
    return 1;
}

/* A row on the back: a song plays by Apple's way to Now Playing, a part of a
 * library opens as a list, and its Cover Flow in the place of this one. */
int flow_back_select(uint32_t index)
{
    struct row *row = back_row(index);
    if (!row || flow->change != STILL)
        return 0;
    if (row->kind == ROW_KIND_TRACK && !(row->flags & ROW_FLAG_UNAVAILABLE))
        return 1;
    if (row->kind != ROW_KIND_COVER_FLOW) {
        row_choose(flow->deck->back, index);
        return 0;
    }
    flow->coming = deck_new(row->item, row->title);
    if (!flow->coming)
        return 0;
    flow->change = WAITS;
    if (flow->coming->level->known)
        deck_came(flow);
    return 0;
}

/* Play/Pause: what plays goes on or pauses. */
static int toggled(void)
{
    if (state.now.state == PLAY_STATE_STOPPED || sound_yielded())
        return 0;
    player_toggle();
    return 1;
}

/* Without anything playing it starts the album in the middle ... */
int flow_play(uint32_t index)
{
    struct row *row = level_row(flow->deck->level, index);
    if (toggled() || !row || row->kind != ROW_KIND_NODE)
        return 0;
    struct level *back = back_of(index);
    struct row *first = back && back->known ? level_row(back, 0) : NULL;
    return first && first->kind == ROW_KIND_TRACK && !(first->flags & ROW_FLAG_UNAVAILABLE);
}

/* ... or the song on its back. */
int flow_back_play(uint32_t index)
{
    return !toggled() && flow_back_select(index);
}

/* Apple's code plays song `index` of the album and goes to Now Playing. */
void flow_started(uint32_t album, uint32_t index)
{
    struct level *back = back_of(album);
    struct row *cover = level_row(flow->deck->level, album);
    if (back)
        row_play(back, index, cover);
}

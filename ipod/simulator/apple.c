/* SPDX-License-Identifier: GPL-3.0-only */

/* Stand-ins for the screens of Apple's that the extension fills: Now Playing,
 * Cover Flow, the rows of the music lists and Search with its strip of
 * letters. The apple_*.c of the extension reach the real ones and run on the
 * iPod and in ipod/emulator alone; here the code behind them (player.c,
 * flow.c, lists.c, typing.c) meets something that asks the same questions.
 * What the screens look like is Apple's, so the pictures here only show what
 * they are told. */

#include <stdlib.h>
#include <string.h>

#include "apple_hooks.h"
#include "flow.h"
#include "glyphs.h"
#include "lists.h"
#include "player.h"
#include "port.h"
#include "sim.h"
#include "state.h"
#include "typing.h"

const struct rv_hook apple_hooks[APPLE_HOOKS];

/* Now Playing ------------------------------------------------------------------ */

enum { VOLUME, SCRUB, SHUFFLE_MODE, NOW_MODES };
static struct {
    int ours, mode, volume; /* percent of the headphones at the Raspberry Pi, -1 for none */
    uint32_t scrub;
    int bar; /* the word of the bar for Shuffle that the wheel is on */
} now = {.volume = -1};

void apple_player_power(void) {}

/* The status bar --------------------------------------------------------------- */

static uint8_t status[STATUS_ICONS];

void apple_status(const uint8_t wanted[STATUS_ICONS]) { memcpy(status, wanted, sizeof status); }
int sim_status(int place) { return status[place]; }

int apple_player_take(void)
{
    now.ours = 1;
    simulated_player_playing = 0;
    return 1;
}

static int on_now(const struct frame *f)
{
    return f && f->screen == &sim_now;
}

/* Apple's screen goes when nothing plays any more. */
void apple_player_release(void)
{
    now.ours = 0;
    while (on_now(top))
        rv_ui_pop(NULL);
    redraws++;
}

void apple_player_prepare(void) {}
void apple_player_song(void) { redraws++; }
void apple_player_time(void) { redraws++; }
void apple_player_volume(int percent) { now.volume = percent; }
int apple_player_stale(void) { return 0; }

void apple_player_push(void)
{
    now.mode = VOLUME;
    if (!on_now(top))
        sim_push(&sim_now, NULL);
}

/* Now Playing in the Main Menu, which is there while something plays. */
int sim_now_open(void)
{
    if (now.ours)
        apple_player_push();
    return now.ours;
}

int sim_now_volume(void) { return now.volume; }
int sim_now_mode(void) { return now.mode; }
int sim_now_ours(void) { return now.ours; }

/* What Apple's screen draws from its questions. */
const char *sim_now_text(int which)
{
    static char text[64];
    switch (which) {
    case 0:
        return state.now.title;
    case 1:
        return state.now.artist;
    case 2:
        return state.now.album;
    default:
        if (player_source())
            return player_source();
        rv_format(text, sizeof text, "%u of %u", state.now.index, state.now.count);
        return text;
    }
}

uint32_t sim_now_ms(int what)
{
    return what ? player_length() : player_position();
}

int sim_now_flags(void)
{
    return player_playing() | (state.now.shuffle << 1) | (state.now.repeat << 3);
}

const void *sim_now_cover(void) { return player_cover(); }

static void now_input(int kind, int button, int delta)
{
    if (kind == RV_INPUT_WHEEL && now.mode == SCRUB) {
        int64_t at = (int64_t)now.scrub + delta * (int64_t)player_length() / 60;
        now.scrub = at < 0 ? 0 : at > player_length() ? player_length() : (uint32_t)at;
    } else if (kind == RV_INPUT_WHEEL && now.mode == SHUFFLE_MODE && player_of_spotify()) {
        now.bar = now.bar + delta < 0 ? 0 : now.bar + delta > 2 ? 2 : now.bar + delta;
        player_wish_mode((uint32_t)now.bar);
    } else if (kind == RV_INPUT_WHEEL && now.mode == SHUFFLE_MODE) {
        int mode = (int)state.now.shuffle + delta;
        player_shuffle((uint32_t)(mode < 0 ? 0 : mode > SHUFFLE_ALBUMS ? SHUFFLE_ALBUMS : mode));
    } else if (kind == RV_INPUT_WHEEL && now.volume >= 0) {
        now.volume = now.volume + delta < 0 ? 0 : now.volume + delta > 100 ? 100 : now.volume + delta;
        player_turn_volume(now.volume);
    } else if (kind == RV_INPUT_WHEEL) {
        platform_set_volume(platform_volume() + (uint32_t)delta);
    } else if (kind == RV_INPUT_LONG_PRESS && (button == RV_BUTTON_NEXT || button == RV_BUTTON_PREVIOUS)) {
        player_scan(button == RV_BUTTON_NEXT ? 1 : -1);
    } else if (kind != RV_INPUT_RELEASE) {
        return;
    } else if (button == RV_BUTTON_CENTER) {
        if (now.mode == SCRUB)
            player_seek(now.scrub);
        now.mode = (now.mode + 1) % NOW_MODES;
        now.bar = (int)player_mode();
        now.scrub = player_position();
    } else if (button == RV_BUTTON_MENU) {
        rv_ui_pop(NULL);
    } else if (button == RV_BUTTON_PLAY) {
        player_toggle();
    } else if (player_scanning()) {
        player_scan(0);
    } else {
        button == RV_BUTTON_NEXT ? player_next() : player_previous();
    }
}

const struct rv_screen sim_now = {.id = "now", .kind = SIM_APPLE};

/* Cover Flow ------------------------------------------------------------------- */

enum { FLIGHT_MS = 1200 }; /* the covers fly in for about as long */
static struct {
    int index, turned, row, leaves, arrives;
} flow = {.leaves = -1};

const struct rv_screen sim_flow = {.id = "flow", .kind = SIM_APPLE};

static int on_flow(void)
{
    return top && top->screen == &sim_flow;
}

int apple_flow_push(void *f)
{
    flow.index = (int)flow_place();
    flow.turned = flow.row = 0;
    flow.leaves = -1;
    flow.arrives = FLIGHT_MS;
    sim_push(&sim_flow, f);
    return 1;
}

int apple_flow_index(void) { return on_flow() ? flow.index : -1; }
void apple_flow_covers(void) { redraws++; }
void apple_flow_cover(uint32_t index) { flow_cover(index); }
void apple_flow_texts(void) { redraws++; }
void apple_flow_back(void) { redraws++; }
int apple_flow_moves(void) { return flow.leaves > 0 || flow.arrives > 0; }
void apple_flow_unload(void) {}
void apple_flow_turn(void) { flow.turned = 1, flow.row = 0; }
void apple_flow_turn_back(void) { flow.turned = 0; }
void apple_flow_leave(void) { flow.leaves = 200; }

void apple_flow_refill(uint32_t index)
{
    flow.index = (int)index;
    flow.turned = flow.row = 0;
    flow.arrives = FLIGHT_MS;
}

int sim_flow_index(void) { return flow.index; }
int sim_flow_turned(void) { return flow.turned; }
int sim_flow_changes(void) { return flow_changes(); }
int sim_flow_row(void) { return flow.row; }
int sim_flow_count(int back) { return (int)(back ? flow_back_count() : flow_count()); }
const char *sim_flow_name(void) { return flow_name(); }
const void *sim_flow_cover(int index) { return flow_cover((uint32_t)index); }

const char *sim_flow_text(int back, int index, int detail)
{
    uint32_t at = (uint32_t)index;
    return back ? detail ? flow_back_detail(at) : flow_back_title(at)
                : detail ? flow_detail(at) : flow_title(at);
}

static int within(int at, uint32_t count)
{
    return at < 0 || !count ? 0 : at >= (int)count ? (int)count - 1 : at;
}

/* A song goes the way Apple's does: chosen, then Now Playing. */
static void flow_play_song(void)
{
    flow_started((uint32_t)flow.index, (uint32_t)flow.row);
    apple_player_push();
}

static void flow_input(int kind, int button, int delta)
{
    if (flow_changes())
        return;
    if (kind == RV_INPUT_WHEEL && flow.turned) {
        flow.row = within(flow.row + delta, flow_back_count());
    } else if (kind == RV_INPUT_WHEEL) {
        flow.index = within(flow.index + delta, flow_count());
    } else if (kind != RV_INPUT_RELEASE) {
        return;
    } else if (button == RV_BUTTON_CENTER && flow.turned) {
        if (flow_back_select((uint32_t)flow.row))
            flow_play_song();
    } else if (button == RV_BUTTON_CENTER) {
        if (flow_select((uint32_t)flow.index))
            apple_flow_turn();
    } else if (button == RV_BUTTON_PLAY && flow.turned) {
        if (flow_back_play((uint32_t)flow.row))
            flow_play_song();
    } else if (button == RV_BUTTON_PLAY) {
        flow.row = 0;
        if (flow_play((uint32_t)flow.index))
            flow_play_song();
    } else if (button == RV_BUTTON_MENU && flow.turned) {
        flow.turned = 0;
    } else if (button == RV_BUTTON_MENU && flow_menu()) {
        rv_ui_pop(NULL);
    }
}

/* Lists ---------------------------------------------------------------------------- */

void apple_list_open(void *controller, uint8_t look)
{
    ((struct frame *)controller)->look = look;
}

uint32_t apple_stock_picture(enum stock_picture picture) { return picture; }

int sim_look(void) { return top ? top->look : 0; }

/* The cover of a row that was asked for last, or what stands in for it. */
const void *sim_row_picture(int index, int *instead)
{
    enum stock_picture other = PICTURE_NONE;
    const void *cover = list_picture((uint32_t)index, &other);
    *instead = (int)other;
    return cover;
}

/* Search and the strip of letters ----------------------------------------------- */

static struct {
    int open, letters, selected;
    uint32_t key; /* on the strip, from the left */
    char text[128];
    uint64_t gone;
} search;

const struct rv_screen sim_typing = {.id = "typing", .kind = SIM_APPLE};

int apple_typing_push(void)
{
    if (search.open)
        return 0;
    memset(&search, 0, sizeof search);
    search.open = search.letters = 1;
    search.key = typing_title() ? typing_first_key() : 0;
    sim_push(&sim_typing, NULL);
    return 1;
}

void apple_typing_pop(void)
{
    if (top && top->screen == &sim_typing)
        rv_ui_pop(NULL);
}

void apple_typing_rows(void) { redraws++; }
void apple_typing_text(void) { redraws++; }
void apple_typing_letters(void) { search.key = typing_first_key(); }
void apple_typing_unload(void) {}

int sim_typing_letters(void) { return search.letters; }
int sim_typing_key(void) { return (int)search.key; }
int sim_typing_keys(void) { return typing_title() ? (int)typing_keys() : 26; }

const char *sim_typing_text(int which)
{
    static char letter[2];
    if (which == 0)
        return typing_title() ? typing_title() : "Search";
    if (which == 1)
        return typing_text();
    if (typing_title())
        return typing_key_text(typing_key_at((uint32_t)which - 2));
    letter[0] = (char)('A' + which - 2);
    return letter;
}

static void letter(char c)
{
    size_t length = strlen(search.text);
    if (length + 1 >= sizeof search.text)
        return;
    search.text[length] = c;
    search.text[length + 1] = 0;
    typing_typed(search.text);
}

static void typing_input(int kind, int button, int delta)
{
    int line = typing_title() != NULL;
    if (kind == RV_INPUT_WHEEL && search.letters) {
        search.key = (uint32_t)within((int)search.key + delta, (uint32_t)sim_typing_keys());
    } else if (kind == RV_INPUT_WHEEL) {
        search.selected = within(search.selected + delta, typing_count() + 1);
    } else if (kind == RV_INPUT_LONG_PRESS && search.letters && line) {
        typing_held(button == RV_BUTTON_PREVIOUS ? KEY_DELETE : KEY_SPACE, button == RV_BUTTON_CENTER);
    } else if (kind == RV_INPUT_LONG_PRESS && search.letters && button == RV_BUTTON_PREVIOUS) {
        search.text[0] = 0;
        typing_typed(search.text);
    } else if (kind != RV_INPUT_RELEASE) {
        return;
    } else if (button == RV_BUTTON_MENU) {
        if (search.letters && *typing_text() && typing_count())
            search.letters = 0;
        else
            rv_ui_pop(NULL);
    } else if (!search.letters && button == RV_BUTTON_CENTER) {
        if (search.selected)
            typing_chosen((uint32_t)search.selected - 1);
        else
            search.letters = 1;
    } else if (!search.letters && button == RV_BUTTON_PLAY && search.selected) {
        typing_play((uint32_t)search.selected - 1);
    } else if (search.letters && line && button == RV_BUTTON_PLAY) {
        typing_turn();
    } else if (search.letters && line) {
        typing_pressed(button == RV_BUTTON_CENTER ? typing_key_at(search.key)
                       : button == RV_BUTTON_NEXT ? KEY_SPACE : KEY_DELETE);
    } else if (search.letters && button == RV_BUTTON_CENTER) {
        letter((char)('A' + search.key));
    } else if (search.letters && button == RV_BUTTON_NEXT) {
        letter(' ');
    } else if (search.letters && button == RV_BUTTON_PREVIOUS && *search.text) {
        search.text[strlen(search.text) - 1] = 0;
        typing_typed(search.text);
    }
}

int sim_typing_count(void) { return (int)typing_count() + 1; }
int sim_typing_selected(void) { return search.letters ? -1 : search.selected; }

/* Row 0 is what is typed, as in Apple's Search. */
const char *sim_typing_row(int index, const char **detail, int *picture)
{
    enum stock_picture other = PICTURE_NONE;
    *detail = "";
    if (!index) {
        *detail = typing_text();
        *picture = -1;
        return typing_title() ? typing_title() : "Search";
    }
    const char *text = typing_row((uint32_t)index - 1, detail, &other);
    *picture = (int)other;
    return text;
}

/* Glyphs: here every character can be drawn. The ones asked about are kept. */

static char glyphs[256];

int apple_glyph_made(uint32_t character)
{
    return character < 0x3000; /* as an iPod without a song in Japanese */
}

void apple_glyphs_make(const char *characters)
{
    strncpy(glyphs, characters, sizeof glyphs - 1);
}

const char *sim_glyphs(void) { return glyphs; }

/* The screens above, for sim.c ------------------------------------------------------ */

void apple_input(int kind, int button, int delta)
{
    if (top->screen == &sim_now)
        now_input(kind, button, delta);
    else if (top->screen == &sim_flow)
        flow_input(kind, button, delta);
    else
        typing_input(kind, button, delta);
    redraws++;
}

void apple_uncovered(struct frame *f)
{
    if (f->screen == &sim_flow)
        flow_entered(f->ctx.arg);
}

void apple_covered(struct frame *f)
{
    if (f->screen == &sim_flow)
        flow_covered();
}

void apple_closed(struct frame *f)
{
    if (f->screen == &sim_flow)
        flow_closed(f->ctx.arg);
    if (f->screen == &sim_typing) {
        search.open = 0;
        search.gone = now_ms + 1000; /* it still draws while it slides out */
        typing_left();
    }
}

void apple_tick(void)
{
    flow.arrives -= flow.arrives > 0;
    if (flow.leaves > 0 && !--flow.leaves && on_flow())
        flow_left();
    if (search.gone && now_ms >= search.gone) {
        search.gone = 0;
        if (!search.open)
            typing_closed();
    }
}

/* The core of this simulator has rv_usb.h and rv_pcm.h, so port.c never comes
 * here. */

int own_watch(void (*event)(enum rv_usb_event event)) { (void)event; abort(); }
int own_taken(void) { abort(); }
int own_ejected(void) { abort(); }
int own_select(enum rv_usb_mode mode) { (void)mode; abort(); }
int own_open(const struct rv_usb_function *function) { (void)function; abort(); }
void own_close(void) { abort(); }
int own_submit(struct rv_usb_transfer *transfer) { (void)transfer; abort(); }
void own_unload(void) { abort(); }

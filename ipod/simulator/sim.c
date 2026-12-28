/* SPDX-License-Identifier: GPL-3.0-only */

/* The RVX core around the extension, for a PC: the calls of rv_api.h, rv_usb.h
 * and rv_pcm.h that the extension uses, with the behaviour the SDK documents.
 * The extension's own sources compile unchanged beside this file.
 * ipod_sim.py drives it and draws what it asks for.
 *
 * It is not Apple's firmware. Screens, timers, USB rules and the sound ring
 * follow the documentation; timing, memory and the exact pixels do not. */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "rv_api.h"
#include "rv_canvas.h"
#include "port.h"
#include "rv_ui.h"
#include "rv_usb.h"
#include "sim.h"

uint32_t simulated_microseconds, simulated_shuffle, simulated_repeat, simulated_volume = 40;
int simulated_player_playing;
int simulated_jack = 1, simulated_remote = -1;
extern const struct rv_descriptor *rv_module_entry(rv_extension_handle handle);

#define SELF ((rv_extension_handle)(uintptr_t)0x1000)
static const struct rv_descriptor *extension;

/* Memory, counted as Settings > Extensions does */

static size_t held, most_held;
static int allocations, fail_after = -1;

void *(rv_alloc)(rv_extension_handle self, uint32_t bytes)
{
    (void)self;
    if (fail_after == 0)
        return NULL;
    if (fail_after > 0)
        fail_after--;
    size_t *block = aligned_alloc(32, (bytes + 32 + 31) & ~31u);
    memset(block, 0, (bytes + 32 + 31) & ~31u);
    block[0] = bytes;
    held += bytes;
    allocations++;
    most_held = held > most_held ? held : most_held;
    return (uint8_t *)block + 32;
}

void (rv_free)(rv_extension_handle self, void *block)
{
    (void)self;
    if (!block)
        return;
    size_t *head = (size_t *)((uint8_t *)block - 32);
    held -= head[0];
    allocations--;
    free(head);
}

/* Timers */

struct rv_timer {
    uint64_t due;
    uint32_t period;
    int repeat, dead;
    void (*callback)(void *);
    void *arg;
    struct rv_timer *next;
};
static struct rv_timer *timers;
uint64_t now_ms;

struct rv_timer *(rv_timer_start)(rv_extension_handle self, uint32_t ms, int repeat,
                                  void (*callback)(void *), void *arg)
{
    (void)self;
    struct rv_timer *t = calloc(1, sizeof *t);
    *t = (struct rv_timer){now_ms + ms, ms ? ms : 1, repeat, 0, callback, arg, timers};
    timers = t;
    return t;
}

void (rv_timer_stop)(rv_extension_handle self, struct rv_timer *timer)
{
    (void)self;
    for (struct rv_timer *t = timers; t; t = t->next)
        if (t == timer) {
            t->dead = 1;
            return;
        }
    fprintf(stderr, "sim: a timer that already ended was stopped\n");
    abort();
}

/* Screens */

struct frame *top;
int redraws;

static const struct rv_screen *find(const char *id)
{
    for (uint32_t i = 0; i < extension->screen_count; i++)
        if (!strcmp(extension->screens[i].id, id))
            return extension->screens + i;
    return NULL;
}

static int is_canvas(const struct frame *f)
{
    return f && f->screen->kind == RV_SCREEN_KIND_CANVAS;
}

static int is_apples(const struct frame *f)
{
    return f && f->screen->kind == SIM_APPLE;
}

struct frame *sim_push(const struct rv_screen *screen, void *arg)
{
    if (is_canvas(top) && top->screen->canvas.covered)
        top->screen->canvas.covered(&top->ctx);
    if (is_apples(top))
        apple_covered(top);
    struct frame *f = calloc(1, sizeof *f);
    f->screen = screen;
    f->ctx = (struct rv_context){.self = SELF, .controller = f, .arg = arg, .row = -1};
    f->below = top;
    top = f;
    redraws++;
    if (is_apples(f))
        apple_uncovered(f);
    return f;
}

int (rv_ui_push)(rv_extension_handle self, const char *id, void *arg)
{
    const struct rv_screen *screen = find(id);
    (void)self;
    if (!screen) {
        fprintf(stderr, "sim: no screen %s\n", id);
        return RV_NOT_FOUND;
    }
    if (top && top->screen == screen && screen->kind == RV_SCREEN_KIND_DYNAMIC_LIST) {
        /* The core has one title and one count for the two: they show each other's. */
        fprintf(stderr, "sim: the list %s opens over itself\n", id);
        abort();
    }
    struct frame *f = sim_push(screen, arg);
    if (screen->kind == RV_SCREEN_KIND_DYNAMIC_LIST && screen->dynamic.initial)
        f->selected = screen->dynamic.initial(&f->ctx);
    if (screen->kind == RV_SCREEN_KIND_DIALOG)
        f->selected = screen->dialog.initial;
    if (screen->opened)
        screen->opened(&f->ctx);
    if (top == f && screen->settled)
        screen->settled(&f->ctx);
    return RV_OK;
}

void (rv_ui_pop)(rv_extension_handle self)
{
    (void)self;
    struct frame *f = top;
    if (!f)
        return;
    if (is_apples(f))
        apple_covered(f);
    top = f->below;
    redraws++;
    if (is_apples(f))
        apple_closed(f);
    if (f->screen->closed)
        f->screen->closed(&f->ctx);
    if (f->screen->kind == RV_SCREEN_KIND_DYNAMIC_LIST) {
        /* The slide-out draws once more, with nothing in the context. */
        struct rv_context gone = {.self = self, .row = -1};
        const char *detail;
        if (f->screen->dynamic.count(&gone))
            f->screen->dynamic.row(&gone, 0, &detail);
    }
    free(f);
    if (is_canvas(top) && top->screen->canvas.uncovered)
        top->screen->canvas.uncovered(&top->ctx);
    if (is_apples(top))
        apple_uncovered(top);
}

void (rv_ui_refresh)(rv_extension_handle self, const char *screen)
{
    (void)self;
    (void)screen;
    for (struct frame *f = top; f; f = f->below)
        if (f->screen->kind == RV_SCREEN_KIND_DYNAMIC_LIST) {
            uint32_t n = f->screen->dynamic.count(&f->ctx);
            if (f->selected >= n)
                f->selected = n ? n - 1 : 0;
        }
    redraws++;
}

void (rv_ui_invalidate)(rv_extension_handle self, const struct rv_rect *rect)
{
    (void)self;
    (void)rect;
    redraws++;
}

/* Settings: ints with their fallback */

static struct { uint16_t key; int32_t value; } stored[16];
static unsigned stored_count;
static int writes;

int32_t (rv_setting_get_int)(rv_extension_handle self, uint16_t key)
{
    (void)self;
    for (unsigned i = 0; i < stored_count; i++)
        if (stored[i].key == key)
            return stored[i].value;
    for (uint32_t i = 0; extension && i < extension->setting_count; i++)
        if (extension->settings[i].key == key)
            return extension->settings[i].fallback;
    return 0;
}

int (rv_setting_set_int)(rv_extension_handle self, uint16_t key, int32_t value)
{
    if (extension && rv_setting_get_int(self, key) == value)
        return RV_OK;
    writes++;
    for (unsigned i = 0; i < stored_count; i++)
        if (stored[i].key == key) {
            stored[i].value = value;
            return RV_OK;
        }
    stored[stored_count].key = key;
    stored[stored_count++].value = value;
    return RV_OK;
}

#ifndef SIM_LOCALE
#define SIM_LOCALE "en_US"
#endif

const char *(rv_text_locale)(void)
{
    return SIM_LOCALE;
}

/* USB */

static void (*watcher)(enum rv_usb_event);
static const struct rv_usb_function *function;
static void *function_arg;
enum { UNPLUGGED, ASKING, DISK, CHARGE, FUNCTION };
static int usb_state, configured;
enum { MESSAGES, SOUND, QUEUES }; /* endpoints 0x83 and 0x81 */
static struct rv_usb_transfer *in_head[QUEUES], *in_tail[QUEUES];

int (rv_usb_watch)(rv_extension_handle self, void (*event)(enum rv_usb_event))
{
    (void)self;
    if (event && getenv("SIM_PORT_TAKEN")) /* as when USB Audio In has it */
        return RV_ALREADY_BOUND;
    watcher = event;
    return RV_OK;
}

int (rv_usb_select)(rv_extension_handle self, enum rv_usb_mode mode)
{
    (void)self;
    if (usb_state != ASKING)
        return RV_NOT_BOUND;
    if (mode == RV_USB_FUNCTION) {
        if (!function)
            return RV_NOT_FOUND;
        usb_state = FUNCTION;
    } else {
        usb_state = mode == RV_USB_DISK ? DISK : CHARGE;
    }
    return RV_OK;
}

int (rv_usb_open)(rv_extension_handle self, const struct rv_usb_function *f, void *arg)
{
    (void)self;
    /* The checks of the core's parse(). */
    if (f->struct_size < sizeof *f || f->descriptor_bytes > RV_USB_DESCRIPTOR_BYTES)
        return RV_BAD_ARGUMENT;
    unsigned at = 0;
    while (at < f->descriptor_bytes)
        at += f->descriptors[at] >= 2 ? f->descriptors[at] : 255;
    if (at != f->descriptor_bytes)
        return RV_BAD_ARGUMENT;
    function = f;
    function_arg = arg;
    return RV_OK;
}

static void deactivate(void)
{
    if (configured && function) {
        configured = 0;
        function->event(function_arg, RV_USB_FUNCTION_INACTIVE, 0);
    }
    configured = 0;
    for (int queue = 0; queue < QUEUES; queue++) {
        while (in_head[queue]) {
            struct rv_usb_transfer *t = in_head[queue];
            in_head[queue] = t->link;
            t->busy = 0;
            t->result = RV_NOT_BOUND;
        }
        in_tail[queue] = NULL;
    }
}

void (rv_usb_close)(rv_extension_handle self)
{
    (void)self;
    int was = usb_state;
    deactivate();
    function = NULL;
    if (was == FUNCTION)
        usb_state = ASKING + 100; /* the computer asks again: sim_usb_ask */
}

int (rv_usb_submit)(rv_extension_handle self, struct rv_usb_transfer *t)
{
    (void)self;
    if (!configured)
        return RV_NOT_BOUND;
    if (t->busy)
        return RV_CONFLICT;
    int queue = t->endpoint == RV_USB_EP_83 ? MESSAGES : t->endpoint == 0x81 ? SOUND : QUEUES;
    if (!t->bytes || ((uintptr_t)t->data & 3) || queue == QUEUES || (queue == MESSAGES && t->bytes > 64))
        return RV_BAD_ARGUMENT;
    t->busy = 1;
    t->link = NULL;
    if (in_tail[queue])
        in_tail[queue]->link = t;
    else
        in_head[queue] = t;
    in_tail[queue] = t;
    return RV_OK;
}

void sim_usb_plug(int in)
{
    if (in && usb_state == UNPLUGGED) {
        usb_state = ASKING;
        if (watcher)
            watcher(RV_USB_COMPUTER);
    } else if (!in && usb_state != UNPLUGGED) {
        deactivate();
        usb_state = UNPLUGGED;
        if (watcher)
            watcher(RV_USB_DISCONNECTED);
    }
}

int sim_usb_state(void)
{
    return usb_state;
}

void sim_usb_configure(int on)
{
    if (on && !configured && function) {
        configured = 1;
        function->event(function_arg, RV_USB_FUNCTION_ACTIVE, 1);
    } else if (!on) {
        deactivate();
    }
}

void sim_usb_alternate(int interface, int alternate)
{
    if (function)
        function->event(function_arg, RV_USB_FUNCTION_ALTERNATE,
                        (uint32_t)(interface | alternate << 8));
}

int sim_usb_descriptors(uint8_t *out)
{
    if (!function)
        return 0;
    memcpy(out, function->descriptors, function->descriptor_bytes);
    return function->descriptor_bytes;
}

const char *sim_usb_string(int n)
{
    return function && n < function->string_count ? function->strings[n] : NULL;
}

/* What the core lets through to the function, with its limits. */
int sim_usb_control(int type, int request, int value, int index, int length, uint8_t *data)
{
    if (!function || !configured)
        return -1;
    struct rv_usb_setup s = {(uint8_t)type, (uint8_t)request, (uint16_t)value, (uint16_t)index,
                             (uint16_t)length};
    if (!(type & 0x80) && length && ((type & 0x60) != 0x20 || length > 64 || (index & 255)))
        return -1;
    int result = function->control(function_arg, &s, type & 0x80 || length ? data : NULL);
    if (type & 0x80)
        return result > 0 ? result < length ? result : length : -1;
    return result < 0 ? -1 : 0;
}

/* One interrupt packet, or a block of the iPod's sound; 0 for none. */
int sim_usb_in(int queue, uint8_t *out)
{
    struct rv_usb_transfer *t = in_head[queue];
    if (!t)
        return 0;
    in_head[queue] = t->link;
    if (!in_head[queue])
        in_tail[queue] = NULL;
    memcpy(out, t->data, t->bytes);
    int bytes = t->bytes;
    t->result = RV_OK;
    t->actual = t->bytes;
    t->busy = 0;
    if (t->done)
        t->done(t);
    return bytes;
}

/* An isochronous packet: whole, or dropped when the ring is short of room. */
int sim_usb_iso(const uint8_t *data, int bytes)
{
    if (!function || !function->iso_ring || !function->iso_ring->frames)
        return 0;
    struct rv_pcm_ring *r = function->iso_ring;
    uint32_t frames[256], n = (uint32_t)bytes / 4;
    sound_report.packets++;
    sound_report.frames += n;
    if (n > 256 || n > r->size - rv_pcm_ring_level(r)) {
        sound_report.dropped++;
        return 0;
    }
    memcpy(frames, data, n * 4);
    return (int)rv_pcm_ring_write(r, frames, n);
}

/* The headphone output: a stand-in for port_own_sound.c, which reaches Apple's.
 * The sound settings are one thing here, half the level, so that a test hears
 * whether a song went through them. A song of the iPod is a tone. */

static const struct rv_pcm_source *source;
static uint32_t pcm_rate = 44100, wanted_rate = 44100, pcm_underruns, tone_at;
static int filled;
static port_taker taker;
int simulated_equaliser;

int own_sound_open(const struct rv_pcm_source *s)
{
    if (source)
        return RV_CONFLICT;
    source = s;
    simulated_player_playing = 0; /* the player pauses */
    pcm_underruns = 0;
    filled = 0;
    return RV_OK;
}

void own_sound_close(void)
{
    source = NULL;
}

void own_sound_rate(uint32_t rate)
{
    wanted_rate = rate;
}

int own_sound_send(port_taker t)
{
    taker = t;
    return RV_OK;
}

static int ring_block(int16_t *out)
{
    struct rv_pcm_ring *r = source->ring;
    uint32_t level = rv_pcm_ring_level(r), latency = source->latency_frames;
    if (!filled && level < latency)
        return 0;
    filled = 1;
    uint32_t take = RV_PCM_BLOCK_FRAMES + (level > latency + 64) - (level + 64 < latency);
    if (level < take) {
        pcm_underruns++;
        filled = 0;
        take = level;
    }
    for (uint32_t i = 0; i < take && i < RV_PCM_BLOCK_FRAMES; i++)
        ((uint32_t *)out)[i] = r->frames[(r->tail + i) & (r->size - 1)];
    r->tail += take;
    return (int)take;
}

/* A triangle of 689 Hz. */
static int ipods_song(int16_t *out)
{
    for (int i = 0; i < RV_PCM_BLOCK_FRAMES; i++, tone_at++) {
        int step = (int)(tone_at % 64);
        out[2 * i] = out[2 * i + 1] = (int16_t)((step < 32 ? step - 16 : 48 - step) * 1000);
    }
    return RV_PCM_BLOCK_FRAMES;
}

/* One block of the output device. What it answers is what the jack gets. */
int sim_pcm_block(int16_t *out, uint32_t *rate, uint32_t *underruns)
{
    if (source && pcm_rate != wanted_rate) {
        pcm_rate = wanted_rate;
        filled = 0;
        source->ring->tail = source->ring->head;
    }
    *rate = pcm_rate;
    *underruns = pcm_underruns;
    memset(out, 0, RV_PCM_BLOCK_FRAMES * 4);
    int frames = source && source->ring->frames ? ring_block(out)
                 : simulated_player_playing     ? ipods_song(out) : 0;
    sound_report.blocks++;
    sound_report.played += source && frames;
    for (int i = 0; simulated_equaliser && i < 2 * RV_PCM_BLOCK_FRAMES; i++)
        out[i] /= 2;
    if (!taker)
        return frames;
    taker(out, RV_PCM_BLOCK_FRAMES, pcm_rate);
    memset(out, 0, RV_PCM_BLOCK_FRAMES * 4);
    return 0;
}

/* Drawing: handed to ipod_sim.py */

struct drawing {
    void (*fill)(int x, int y, int w, int h, uint32_t color);
    void (*bar)(int x, int y, int w, int h);
    void (*text)(int x, int y, int font, uint32_t color, const char *text);
    int (*measure)(int font, const char *text);
};
static struct drawing drawing;
static int in_draw;
static const uint32_t roles[RV_COLOR_ROLE_COUNT] = {
    [RV_COLOR_BACKGROUND] = 0xffffffff, [RV_COLOR_TEXT] = 0xff000000,
    [RV_COLOR_HIGHLIGHT] = 0xff0a6fd6, [RV_COLOR_HIGHLIGHT_TEXT] = 0xffffffff,
    [RV_COLOR_DIM] = 0xff8a8a8a, [RV_COLOR_PARAGRAPH] = 0xff333333,
    [RV_COLOR_ACCENT_TEXT] = 0xff1a7bd4, [RV_COLOR_FILL] = 0xffe9e9ec,
    [RV_COLOR_SEPARATOR] = 0xffc4c4c8, [RV_COLOR_ACCENT_WASH] = 0xffdcebfa,
};
static const int line_heights[RV_FONT_COUNT] = {18, 16, 23};

void sim_drawing(const struct drawing *d)
{
    drawing = *d;
}

rv_color (rv_gfx_color)(uint8_t role)
{
    return role < RV_COLOR_ROLE_COUNT ? roles[role] : 0;
}

rv_color (rv_gfx_mix)(rv_color from, rv_color to, uint8_t weight)
{
    uint32_t out = 0xff000000;
    for (int s = 0; s < 24; s += 8) {
        int a = from >> s & 255, b = to >> s & 255;
        out |= (uint32_t)(a + (b - a) * weight / 255) << s;
    }
    return out;
}

void (rv_gfx_fill)(const struct rv_rect *r, rv_color color)
{
    if (in_draw)
        drawing.fill(r->x, r->y, r->width, r->height, color);
}

void (rv_gfx_bar)(const struct rv_rect *r)
{
    if (in_draw)
        drawing.bar(r->x, r->y, r->width, r->height);
}

void (rv_gfx_text)(int x, int y, uint8_t font, rv_color color, const char *text)
{
    if (in_draw && text && *text)
        drawing.text(x, y, font, color, text);
}

int (rv_gfx_measure)(uint8_t font, const char *text)
{
    return in_draw && text ? drawing.measure(font, text) : 0;
}

int (rv_gfx_line_height)(uint8_t font)
{
    return in_draw && font < RV_FONT_COUNT ? line_heights[font] : 0;
}

void (rv_gfx_text_in)(const struct rv_rect *r, uint8_t font, rv_color color, const char *text,
                      int8_t align)
{
    int width = rv_gfx_measure(font, text);
    int x = align < 0 ? r->x : align > 0 ? r->x + r->width - width : r->x + (r->width - width) / 2;
    rv_gfx_text(x, r->y + (r->height - rv_gfx_line_height(font)) / 2, font, color, text);
}

int (rv_gfx_paragraph)(int x, int y, int width, uint8_t font, rv_color color, const char *text,
                       uint32_t lines)
{
    char line[256];
    while (*text && lines--) {
        size_t cut = 0, at = 0;
        while (text[at] && text[at] != '\n' && at < sizeof line - 1) {
            size_t next = at + 1;
            while (text[next] && text[next] != ' ' && text[next] != '\n')
                next++;
            if (next >= sizeof line)
                break;
            memcpy(line, text, next);
            line[next] = 0;
            if (cut && rv_gfx_measure(font, line) > width)
                break;
            cut = at = next;
        }
        memcpy(line, text, cut);
        line[cut] = 0;
        rv_gfx_text(x, y, font, color, line);
        y += rv_gfx_line_height(font);
        text += cut;
        while (*text == ' ' || *text == '\n')
            text++;
        if (!cut)
            break;
    }
    return y;
}

/* What ipod_sim.py reads and does */

void sim_boot(void)
{
    extension = rv_module_entry(SELF);
}

void sim_advance(uint32_t ms)
{
    for (; ms; ms--) {
        now_ms++;
        simulated_microseconds += 1000;
        for (struct rv_timer *t = timers; t; t = t->next)
            if (!t->dead && now_ms >= t->due) {
                if (t->repeat)
                    t->due = now_ms + t->period;
                else
                    t->dead = 1;
                t->callback(t->arg);
            }
        for (struct rv_timer **at = &timers; *at;) {
            struct rv_timer *t = *at;
            if (t->dead) {
                *at = t->next;
                free(t);
            } else {
                at = &t->next;
            }
        }
        apple_tick();
        if (is_canvas(top) && top->screen->canvas.tick_ms &&
            ++top->since_tick >= top->screen->canvas.tick_ms) {
            uint32_t elapsed = top->since_tick;
            top->since_tick = 0;
            top->screen->canvas.tick(&top->ctx, elapsed);
        }
        if (usb_state == ASKING + 100) { /* reconnected as Apple's: it asks again */
            usb_state = ASKING;
            if (watcher)
                watcher(RV_USB_COMPUTER);
        }
    }
}

const char *sim_screen(void)
{
    return top ? top->screen->id : "";
}

int sim_kind(void)
{
    return top ? top->screen->kind : -1;
}

int sim_depth(void)
{
    int n = 0;
    for (struct frame *f = top; f; f = f->below)
        n++;
    return n;
}

const char *sim_title(void)
{
    const char *text = top->screen->title_text ? top->screen->title_text(&top->ctx) : NULL;
    return text ? text : rv_text(SELF, top->screen->title);
}

static const struct rv_row *list_row(uint32_t index)
{
    return top->screen->list.rows + index;
}

int sim_count(void)
{
    if (!top)
        return 0;
    if (top->screen->kind == RV_SCREEN_KIND_DYNAMIC_LIST)
        return (int)top->screen->dynamic.count(&top->ctx);
    if (top->screen->kind == RV_SCREEN_KIND_LIST)
        return (int)top->screen->list.count;
    if (top->screen->kind == RV_SCREEN_KIND_DIALOG)
        return top->screen->dialog.count;
    return 0;
}

static const struct rv_setting *setting_of(uint16_t key)
{
    for (uint32_t i = 0; i < extension->setting_count; i++)
        if (extension->settings[i].key == key)
            return extension->settings + i;
    return NULL;
}

const char *sim_row(int index, const char **detail, int *status, int *beside)
{
    *detail = NULL;
    *status = 0;
    *beside = 1;
    const struct rv_screen *s = top->screen;
    if (s->kind == RV_SCREEN_KIND_DYNAMIC_LIST) {
        const char *text = s->dynamic.row(&top->ctx, (uint32_t)index, detail);
        *beside = s->dynamic.detail == RV_DETAIL_BESIDE;
        if (s->dynamic.status)
            *status = s->dynamic.status(&top->ctx, (uint32_t)index);
        return text;
    }
    if (s->kind == RV_SCREEN_KIND_DIALOG)
        return rv_text(SELF, s->dialog.buttons[index]);
    const struct rv_row *row = list_row((uint32_t)index);
    if (row->kind == RV_ROW_KIND_SETTING) {
        const struct rv_setting *setting = setting_of(row->key);
        *detail = rv_text(SELF, setting->labels[rv_setting_get_int(SELF, row->key)]);
    }
    return rv_text(SELF, row->label);
}

/* What the pane beside a menu shows: a line, and an icon. */
const char *sim_caption(int index, const char **asset)
{
    const struct rv_screen *s = top->screen;
    *asset = s->bitmap ? s->bitmap->asset : NULL;
    if (s->kind == RV_SCREEN_KIND_DYNAMIC_LIST)
        return s->layout == RV_LAYOUT_SPLIT && s->caption_text ? s->caption_text(&top->ctx) : NULL;
    if (s->kind != RV_SCREEN_KIND_LIST || !s->list.panes)
        return NULL;
    const struct rv_pane *pane = s->list.panes + index;
    if (pane->bitmap)
        *asset = pane->bitmap->asset;
    return pane->caption_text ? pane->caption_text(&top->ctx) : rv_text(SELF, pane->caption);
}

const char *sim_empty(void)
{
    return rv_text(SELF, top->screen->dynamic.empty);
}

const char *sim_message(int detail)
{
    const struct rv_screen *s = top ? top->screen : NULL;
    const char *(*text)(const struct rv_context *);
    rv_text_id id;
    if (!s || (s->kind != RV_SCREEN_KIND_DIALOG && s->kind != RV_SCREEN_KIND_PROGRESS))
        return ""; /* it went while a test was looking */
    if (s->kind == RV_SCREEN_KIND_DIALOG) {
        text = detail ? s->dialog.detail_text : s->dialog.message_text;
        id = detail ? s->dialog.detail : s->dialog.message;
    } else {
        text = detail ? s->progress.detail_text : s->progress.message_text;
        id = detail ? s->progress.detail : s->progress.message;
    }
    const char *now = text ? text(&top->ctx) : NULL;
    return now ? now : rv_text(SELF, id);
}

int sim_selected(void)
{
    return top ? (int)top->selected : 0;
}

int sim_full_screen(void)
{
    return is_canvas(top) && top->screen->canvas.full_screen;
}

void sim_draw(void)
{
    in_draw = 1;
    int full = top->screen->canvas.full_screen;
    top->screen->canvas.draw(&top->ctx, 320, full ? 240 : 220);
    in_draw = 0;
}

static void choose(void)
{
    const struct rv_screen *s = top->screen;
    struct rv_context *ctx = &top->ctx;
    if (s->kind == RV_SCREEN_KIND_DYNAMIC_LIST) {
        if (top->selected < s->dynamic.count(ctx) && s->dynamic.select &&
            s->dynamic.select(ctx, top->selected))
            rv_ui_pop(SELF);
    } else if (s->kind == RV_SCREEN_KIND_DIALOG) {
        if (!s->dialog.chosen || s->dialog.chosen(ctx, top->selected))
            rv_ui_pop(SELF);
    } else if (s->kind == RV_SCREEN_KIND_LIST) {
        const struct rv_row *row = list_row(top->selected);
        if (row->kind == RV_ROW_KIND_PUSH)
            rv_ui_push(SELF, row->screen, NULL);
        else if (row->kind == RV_ROW_KIND_ACTION)
            row->action(ctx);
        else if (row->kind == RV_ROW_KIND_SETTING)
            rv_setting_set_int(SELF, row->key, (rv_setting_get_int(SELF, row->key) + 1) %
                                                   (int32_t)setting_of(row->key)->label_count);
    }
}

/* A wheel step, press, release or long press, as the hardware sends them. */
void sim_input(int kind, int button, int delta)
{
    if (!top)
        return;
    struct rv_input in = {(uint8_t)kind, (uint8_t)button, (int16_t)delta};
    if (is_apples(top)) {
        apple_input(kind, button, delta);
        return;
    }
    if (is_canvas(top)) {
        if (!top->screen->canvas.input(&top->ctx, &in) && kind == RV_INPUT_RELEASE &&
            button == RV_BUTTON_MENU)
            rv_ui_pop(SELF);
        return;
    }
    if (kind == RV_INPUT_WHEEL) {
        int n = sim_count(), at = (int)top->selected + delta;
        top->selected = (uint32_t)(at < 0 || !n ? 0 : at >= n ? n - 1 : at);
        redraws++;
    } else if (kind == RV_INPUT_RELEASE && button == RV_BUTTON_CENTER) {
        choose();
    } else if (kind == RV_INPUT_RELEASE && button == RV_BUTTON_MENU) {
        if (top->screen->kind == RV_SCREEN_KIND_PROGRESS) {
            if (top->screen->progress.cancel && top->screen->progress.cancel(&top->ctx))
                rv_ui_pop(SELF);
        } else {
            rv_ui_pop(SELF);
        }
    }
}

/* The long-press menu: the label of offered row `n`, and choosing it. */
static const struct rv_context_row *offered(int n)
{
    const struct rv_screen *s = top->screen;
    top->ctx.row = (int32_t)top->selected;
    for (uint32_t i = 0; i < s->context_count; i++)
        if ((!s->context[i].available || s->context[i].available(&top->ctx)) && !n--)
            return s->context + i;
    return NULL;
}

const char *sim_context(int n)
{
    const struct rv_context_row *row = offered(n);
    return row ? rv_text(SELF, row->row.label) : NULL;
}

void sim_context_choose(int n)
{
    const struct rv_context_row *row = offered(n);
    if (row)
        row->row.action(&top->ctx);
}

/* The rows the extension adds to Apple's menus. */
const char *sim_entry(int n, int *menus, int *shown)
{
    if (n >= (int)extension->entry_count)
        return NULL;
    const struct rv_menu_entry *e = extension->entries + n;
    *menus = e->menus;
    struct rv_context ctx = {.self = SELF, .row = -1};
    *shown = (!e->shown_by || rv_setting_get_int(SELF, e->shown_by)) && (!e->available || e->available(&ctx));
    return rv_text(SELF, e->row.label);
}

void sim_entry_open(int n)
{
    const struct rv_menu_entry *e = extension->entries + n;
    struct rv_context ctx = {.self = SELF, .row = -1};
    if (e->row.kind == RV_ROW_KIND_PUSH)
        rv_ui_push(SELF, e->row.screen, NULL);
    else if (e->row.kind == RV_ROW_KIND_ACTION)
        e->row.action(&ctx);
}

void sim_home(void)
{
    while (top)
        rv_ui_pop(SELF);
}

void simulated_go_home(void)
{
    sim_home();
}

int sim_redraws(void) { return redraws; }
size_t sim_held(void) { return held; }
size_t sim_most_held(void) { return most_held; }
int sim_allocations(void) { return allocations; }
void sim_fail_after(int n) { fail_after = n; }
int sim_sounding(void) { return source != NULL; } /* the extension has the output */

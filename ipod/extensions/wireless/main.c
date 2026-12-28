/* SPDX-License-Identifier: GPL-3.0-only */

/* Wireless: the menu rows, the settings, and what a computer on the cable
 * gets. The Raspberry Pi looks like any computer until it speaks, so with
 * Automatic the iPod connects as the Wireless device first and, when nobody
 * says hello in eight seconds, reconnects as a disk: a Mac or PC still syncs.
 * Always On is for a Raspberry Pi built into the iPod, which may start later
 * than that. */

#include "apple_hooks.h"
#include "flow.h"
#include "glyphs.h"
#include "lists.h"
#include "phone.h"
#include "player.h"
#include "port.h"
#include "rv_libc.h"
#include "rv_menus.h"
#include "rv_ui.h"
#include "sound.h"
#include "state.h"
#include "typing.h"
#include "wireless.h"

enum {
    QUICK_MS = 12, FAST_MS = 40, SLOW_MS = 250, QUICKLY_MS = 400, AWAIT_MS = 4000, HELLO_MS = 8000, HELLO_AGAIN_MS = 1500,
    OFF_MS = 1000, /* the menu shows the choice before Apple's screen covers it */
};

rv_extension_handle self;

static struct rv_timer *poll_timer;
static uint8_t pace, fall_back;
static uint32_t opened_ms, awaited_ms, hello_ms, wanted_ms, last_us, spare_us;
static char language[8]; /* the Raspberry Pi writes in it */

static void poll(void *arg);

static void set_pace(uint8_t ms)
{
    if (poll_timer && pace == ms)
        return;
    if (poll_timer)
        rv_timer_stop(self, poll_timer);
    pace = ms;
    poll_timer = rv_timer_start(self, ms, 1, poll, NULL);
}

void poll_faster(void)
{
    awaited_ms = clock_ms;
    if (link_status.open)
        set_pace(QUICK_MS);
}

static void advance_clock(void)
{
    uint32_t now = platform_microseconds();
    spare_us += now - last_us;
    last_us = now;
    clock_ms += spare_us / 1000;
    spare_us %= 1000;
}

static void say_hello(void)
{
    struct writer w;
    write_begin(&w, MSG_HELLO);
    write_u8(&w, LINK_MINOR);
    rv_copy_utf8(language, sizeof language, rv_text_locale());
    write_text(&w, language);
    hello_ms = clock_ms;
    awaited_ms = clock_ms;
    write_send(&w);
}

static void disconnect(void)
{
    sound_close();
    sound_come_home();
    link_close();
    model_reset();
    phone_reset(1);
    if (poll_timer)
        rv_timer_stop(self, poll_timer);
    poll_timer = NULL;
    status_tick();
    wireless_changed();
}

/* Closing the function asks the computer again, and usb_event answers with
 * the disk. */
static void give_disk(void *arg)
{
    (void)arg;
    if (!link_status.open)
        return; /* the cable came out meanwhile */
    fall_back = 1;
    disconnect();
}

/* Nobody said hello, or the module was turned off with the cable in. */
static int disk_is_due(void)
{
    int mode = rv_setting_get_int(self, KEY_MODE);
    if (mode != MODE_OFF)
        wanted_ms = clock_ms;
    return clock_ms - wanted_ms > OFF_MS ||
           (mode == MODE_AUTO && !link_status.heard && clock_ms - opened_ms > HELLO_MS);
}

static void poll(void *arg)
{
    (void)arg;
    advance_clock();
    if (link_status.reset || (state.welcome && strcmp(language, rv_text_locale()))) {
        link_status.reset = 0;
        model_reset();
        say_hello();
    }
    link_poll(model_receive);
    if (!link_status.active && state.welcome) {
        model_reset();
        wireless_changed();
    }
    if (link_status.heard && link_status.active && !state.welcome &&
        clock_ms - hello_ms > HELLO_AGAIN_MS)
        say_hello();
    sound_tick();
    player_tick();
    flow_tick();
    lists_tick();
    typing_tick();
    glyphs_tick();
    wait_tick();
    phone_tick();
    status_tick();
    if (disk_is_due()) {
        /* This timer goes with the connection, so the change waits. */
        opened_ms = wanted_ms = clock_ms;
        later(give_disk, NULL);
        return;
    }
    set_pace(clock_ms - awaited_ms < QUICKLY_MS ? QUICK_MS
             : clock_ms - awaited_ms < AWAIT_MS || link_status.streaming || flow_active() ||
                     typing_active() ? FAST_MS : SLOW_MS);
}

static void usb_event(enum rv_usb_event event)
{
    if (event != RV_USB_COMPUTER) { /* the cable came out */
        fall_back = 0;
        if (link_status.open)
            disconnect();
        return;
    }
    static uint8_t was_ejected;
    if (port_ejected() && !was_ejected)
        fall_back = 0; /* it may be a Raspberry Pi that started late */
    was_ejected = (uint8_t)port_ejected();
    if (rv_setting_get_int(self, KEY_MODE) == MODE_OFF || fall_back) {
        port_select(was_ejected ? RV_USB_CHARGE : RV_USB_DISK);
        return;
    }
    last_us = platform_microseconds();
    advance_clock();
    opened_ms = hello_ms = wanted_ms = clock_ms;
    if (link_open() != RV_OK) {
        port_select(RV_USB_DISK);
        return;
    }
    set_pace(FAST_MS);
}

static const rv_text_id mode_labels[] = {RV_TEXT(mode, automatic), RV_TEXT(mode, always),
                                         RV_TEXT(mode, off)};
static const rv_text_id mode_captions[] = {RV_TEXT(mode, automatic_caption),
                                           RV_TEXT(mode, always_caption),
                                           RV_TEXT(mode, off_caption)};
static const struct rv_setting settings[] = {
    RV_SETTING_CHOICE(KEY_MODE, RV_TEXT(module), MODE_AUTO, mode_labels,
                      .captions = mode_captions),
    RV_SETTING_BOOL(KEY_IN_MAIN_SPOTIFY, 0, 1),
    RV_SETTING_BOOL(KEY_IN_MAIN_MORNYE, 0, 1),
    RV_SETTING_BOOL(KEY_PHONE, 0, 0), /* one is connected: its row shows */
};

static void open_spotify(const struct rv_context *ctx)
{
    (void)ctx;
    browse_open(NODE_SPOTIFY, rv_text(self, RV_TEXT(spotify)), LOOK_MENU);
}

/* The menu under a long Select in Now Playing is Apple's, and so are its rows
 * Browse Album and Browse Artist (apple_player.c). This one comes with them. */

static int plays_here(const struct rv_context *ctx)
{
    (void)ctx;
    return player_shown();
}

static int is_linked(const struct rv_context *ctx)
{
    (void)ctx;
    return linked();
}

static void open_queue(const struct rv_context *ctx)
{
    (void)ctx;
    browse_open(NODE_QUEUE, rv_text(self, RV_TEXT(up_next)), LOOK_SONGS);
}

static int may_like(uint8_t service, uint8_t liking)
{
    return player_shown() && state.now.service == service && state.now.liking == liking;
}

static int can_like(const struct rv_context *ctx) { (void)ctx; return may_like(SERVICE_SPOTIFY, LIKING_NO); }
static int can_unlike(const struct rv_context *ctx) { (void)ctx; return may_like(SERVICE_SPOTIFY, LIKING_YES); }
static int can_favour(const struct rv_context *ctx) { (void)ctx; return may_like(SERVICE_MORNYE, LIKING_NO); }
static int can_forsake(const struct rv_context *ctx) { (void)ctx; return may_like(SERVICE_MORNYE, LIKING_YES); }

static int can_be_added(const struct rv_context *ctx)
{
    (void)ctx;
    return player_shown() && state.now.liking != LIKING_UNKNOWN;
}

static void like(const struct rv_context *ctx)
{
    (void)ctx;
    item_act(state.now.item, ITEM_ACTION_FAVOURITE);
}

static void add_to_playlist(const struct rv_context *ctx)
{
    (void)ctx;
    browse_from(state.now.item, ITEM_ACTION_PLAYLISTS);
}

static int marked(uint8_t mark)
{
    return player_shown() && state.now.mark == mark;
}

static int can_download(const struct rv_context *ctx) { (void)ctx; return marked(ROW_MARK_DOWNLOADABLE); }
static int is_downloaded(const struct rv_context *ctx) { (void)ctx; return marked(ROW_MARK_DOWNLOADED); }

static void keep(const struct rv_context *ctx)
{
    (void)ctx;
    item_keep(state.now.item, state.now.mark, state.now.title);
}

static const struct rv_menu_entry entries[] = {
    RV_MENU_ENTRY(RV_MENU_SETTINGS, RV_SETTINGS_MUSIC_MENU,
                  RV_ROW_PUSH(RV_TEXT(wireless), "wireless"),
                  .pane = RV_PANE(.bitmap = RV_BITMAP("settings-wireless"),
                                  .caption_text = network_caption)),
    RV_MENU_ENTRY(RV_MENU_SETTINGS, RV_SETTINGS_MUSIC_MENU,
                  RV_ROW_PUSH(RV_TEXT(services), "services"),
                  .pane = RV_PANE(.bitmap = RV_BITMAP("settings-services"),
                                  .caption = RV_TEXT(services_caption))),
    RV_MENU_ENTRY(RV_MENU_MAIN, RV_MAIN_PODCASTS, RV_ROW_ACTION(RV_TEXT(spotify), open_spotify),
                  .pane = RV_PANE(.bitmap = RV_BITMAP("menu-spotify"),
                                  .caption_text = spotify_caption),
                  .shown_by = KEY_IN_MAIN_SPOTIFY),
    RV_MENU_ENTRY(RV_MENU_MAIN, RV_MAIN_PODCASTS, RV_ROW_ACTION(RV_TEXT(mornye), servers_open),
                  .pane = RV_PANE(.bitmap = RV_BITMAP("menu-mornye"),
                                  .caption_text = mornye_caption),
                  .shown_by = KEY_IN_MAIN_MORNYE),
    RV_MENU_ENTRY(RV_MENU_EXTRAS, RV_EXTRAS_CONTACTS, RV_ROW_ACTION(RV_TEXT(phone, label), phone_open),
                  .pane = RV_PANE(.bitmap = RV_BITMAP("menu-phone"), .caption_text = phone_caption),
                  .shown_by = KEY_PHONE),
    RV_MENU_ENTRY(RV_MENU_NOW_PLAYING_CONTEXT, 0, RV_ROW_ACTION(RV_TEXT(like), like),
                  .available = can_like),
    RV_MENU_ENTRY(RV_MENU_NOW_PLAYING_CONTEXT, 0, RV_ROW_ACTION(RV_TEXT(unlike), like),
                  .available = can_unlike),
    RV_MENU_ENTRY(RV_MENU_NOW_PLAYING_CONTEXT, 0, RV_ROW_ACTION(RV_TEXT(favour), like),
                  .available = can_favour),
    RV_MENU_ENTRY(RV_MENU_NOW_PLAYING_CONTEXT, 0, RV_ROW_ACTION(RV_TEXT(forsake), like),
                  .available = can_forsake),
    RV_MENU_ENTRY(RV_MENU_NOW_PLAYING_CONTEXT, 0, RV_ROW_ACTION(RV_TEXT(add_to_playlist), add_to_playlist),
                  .available = can_be_added),
    RV_MENU_ENTRY(RV_MENU_NOW_PLAYING_CONTEXT, 0, RV_ROW_ACTION(RV_TEXT(download), keep),
                  .available = can_download),
    RV_MENU_ENTRY(RV_MENU_NOW_PLAYING_CONTEXT, 0, RV_ROW_ACTION(RV_TEXT(remove_download), keep),
                  .available = is_downloaded),
    RV_MENU_ENTRY(RV_MENU_NOW_PLAYING_CONTEXT, 0, RV_ROW_ACTION(RV_TEXT(up_next), open_queue),
                  .available = plays_here),
    RV_MENU_ENTRY(RV_MENU_NOW_PLAYING_CONTEXT, 0, RV_ROW_PUSH(RV_TEXT(sound_output), "outputs"),
                  .available = is_linked),
};

static struct rv_screen screens[WIRELESS_SCREENS + BROWSE_SCREENS + PHONE_SCREENS + 1];

static void unload(void)
{
    port_watch(NULL);
    flow_unload();
    typing_unload();
    player_unload();
    sound_close();
    sound_come_home();
    link_close();
    apple_status((const uint8_t[STATUS_ICONS]){0});
    port_unload();
    poll_timer = NULL;
}

static struct rv_descriptor descriptor = {
    .size = sizeof descriptor,
    RV_SETTINGS(settings),
    RV_ENTRIES(entries),
    .screens = screens,
    .screen_count = RV_COUNT(screens),
    .hooks = apple_hooks,
    .hook_count = APPLE_HOOKS,
    .unload = unload,
};

const struct rv_descriptor *rv_module_entry(rv_extension_handle handle)
{
    self = handle;
    memcpy(screens, wireless_screens, sizeof wireless_screens);
    memcpy(screens + WIRELESS_SCREENS, browse_screens, sizeof browse_screens);
    memcpy(screens + WIRELESS_SCREENS + BROWSE_SCREENS, phone_screens, sizeof phone_screens);
    screens[RV_COUNT(screens) - 1] = code_screen;
    last_us = platform_microseconds();
    /* Another extension may hold the picker, such as USB Audio In: the menus
     * then say so (port_taken). */
    port_watch(usb_event);
    return &descriptor;
}

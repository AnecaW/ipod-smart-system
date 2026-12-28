/* SPDX-License-Identifier: GPL-3.0-only */

#include "player.h"
#include "rv_libc.h"
#include "rv_ui.h"
#include "sound.h"
#include "state.h"

enum {
    EXPECT_MS = 10000, /* for the Raspberry Pi to start a song that was chosen */
    SCAN_MS = 250, SCAN_STEP_MS = 3000, SCAN_STEPS_MOST = 40,
    MODE_MS = 700, /* the wheel rests on Repeat or Shuffle */
    VOLUME_MS = 120, /* between two messages while the wheel turns */
    HEED_MS = 1500, /* for news that was on its way when the listener pressed Play */
};

/* Apple's screen draws from the memory a cover came in, so one comes in while
 * the other is shown, and neither is given back before the module goes. */
static struct art covers[2];
static uint8_t shown;
static uint8_t taken;
static int8_t scanning;
static uint32_t scan_ms, scan_steps, scan_at;
static uint32_t shown_second;
static int wished = -1; /* the volume the wheel asks for */
static uint32_t wish_ms;
static uint32_t expected, expected_ms; /* the song that was chosen, 0 for none */
static struct now before; /* what plays until it comes */
static uint8_t pressed; /* the state that Play asked for, until the Raspberry Pi tells it */
static uint32_t pressed_ms;

int player_shown(void)
{
    return taken;
}

int player_playing(void)
{
    return state.now.state == PLAY_STATE_PLAYING || state.now.state == PLAY_STATE_BUFFERING;
}

uint32_t player_length(void)
{
    return state.now.duration_ms;
}

uint32_t player_position(void)
{
    return scanning ? scan_at : now_position();
}

int player_scanning(void)
{
    return scanning;
}

const void *player_cover(void)
{
    const struct art *cover = covers + shown;
    return cover->ready && cover->id && cover->id == state.now.art ? cover->bmap : NULL;
}

static void want_cover(void)
{
    if (!state.now.art || player_cover())
        return;
    art_want(covers + !shown, state.now.art);
    player_cover_came(); /* the song before the last one may have left it there */
}

const char *player_source(void)
{
    if (state.now.count)
        return NULL;
    if (*state.now.quality) /* such as "Spotify Lossless", or "On" another device */
        return state.now.quality;
    return rv_text(self, state.now.service == SERVICE_SPOTIFY ? RV_TEXT(spotify)
                                                              : RV_TEXT(mornye));
}

/* Taking over and giving back */

static void take(void)
{
    if (taken || !apple_player_take())
        return;
    taken = 1;
    art_register(covers, RV_COUNT(covers), ART_SIZE_COVER);
    rv_ui_refresh(self, NULL);
}

static void release(void)
{
    if (!taken)
        return;
    taken = 0;
    scanning = 0;
    apple_player_release();
    art_unregister(covers);
}

void player_give_back(void)
{
    release();
    sound_yield();
}

void player_follow(void)
{
    if (!linked() || state.now.state == PLAY_STATE_STOPPED || sound_yielded()) {
        release();
        return;
    }
    take();
    if (!taken)
        return;
    want_cover();
    apple_player_song();
}

void player_cover_came(void)
{
    const struct art *cover = covers + !shown;
    if (!taken || !cover->ready || !cover->id || cover->id != state.now.art)
        return;
    shown ^= 1;
    apple_player_song();
}

/* A song that was chosen */

void player_expect(struct level *level, uint32_t index, const struct row *album)
{
    const struct row *song = level_row(level, index);
    struct now *n = &state.now;
    if (!song)
        return;
    if (!expected)
        before = *n;
    /* Spotify keeps its own Repeat and Shuffle; the iPod's settings are for the
     * other music. */
    int spotify = in_spotify();
    int kept = spotify && before.service == SERVICE_SPOTIFY;
    expected = song->item;
    expected_ms = clock_ms;
    *n = (struct now){.state = PLAY_STATE_BUFFERING, .service = before.service,
                      .repeat = kept ? before.repeat : spotify ? 0 : (uint8_t)platform_repeat(),
                      .shuffle = kept ? before.shuffle : spotify ? 0 : (uint8_t)platform_shuffle(), .item = song->item,
                      .art = album ? album->art : song->art, .stamp_ms = clock_ms,
                      .index = (uint16_t)(index + 1), .count = (uint16_t)level->total};
    if (level->node == NODE_QUEUE) { /* the row that plays is its first */
        n->index = (uint16_t)(before.index + index);
        n->count = before.count;
    } else if (n->shuffle == SHUFFLE_SONGS && !spotify) {
        n->index = 1; /* the others follow in whatever order */
    }
    rv_copy_utf8(n->title, sizeof n->title, song->title);
    if (album) {
        rv_copy_utf8(n->artist, sizeof n->artist, album->detail);
        rv_copy_utf8(n->album, sizeof n->album, album->title);
    }
    sound_take_back();
    player_follow();
}

void player_expect_failed(void)
{
    if (!expected)
        return;
    expected = 0;
    state.now = before;
    player_follow();
}

int player_awaits(const struct now *told)
{
    if (!expected)
        return 0;
    if (told && told->item == expected) {
        expected = 0;
        return 0;
    }
    if (clock_ms - expected_ms > EXPECT_MS) {
        expected = 0;
        return told == NULL;
    }
    if (told)
        before = *told;
    return 1;
}

void player_lost(void)
{
    expected = 0;
    player_follow();
    player_output_changed();
}

/* The wheel turns the headphones at the Raspberry Pi, for the iPod's own songs
 * as well. */
void player_output_changed(void)
{
    int elsewhere = linked() && state.output != OUTPUT_IPOD;
    if (!elsewhere)
        wished = -1;
    if (wished < 0)
        apple_player_volume(elsewhere ? state.output_volume : -1);
}

void player_show(void)
{
    if (state.now.state == PLAY_STATE_STOPPED)
        return;
    sound_take_back();
    player_follow();
    if (taken)
        apple_player_push();
}

void player_unload(void)
{
    apple_player_volume(-1);
    release();
}

/* The buttons */

static void transport(uint8_t command)
{
    request_u8(MSG_TRANSPORT, command);
}

/* Shown at once; the answer of the Raspberry Pi corrects it. */
static void set_state(uint8_t play_state)
{
    state.now.position_ms = now_position();
    state.now.stamp_ms = clock_ms;
    state.now.state = play_state;
    apple_player_song();
}

void player_toggle(void)
{
    int play = !player_playing();
    transport(play ? TRANSPORT_COMMAND_PLAY : TRANSPORT_COMMAND_PAUSE);
    pressed = play ? PLAY_STATE_PLAYING : PLAY_STATE_PAUSED;
    pressed_ms = clock_ms;
    set_state(pressed);
}

uint8_t player_heeds(uint8_t told)
{
    int plays = told == PLAY_STATE_PLAYING || told == PLAY_STATE_BUFFERING;
    if (!pressed)
        return told;
    if (told != PLAY_STATE_STOPPED && plays != (pressed == PLAY_STATE_PLAYING) &&
        clock_ms - pressed_ms < HEED_MS)
        return pressed;
    pressed = 0;
    return told;
}

void player_pause(void)
{
    if (player_playing())
        player_toggle();
}

void player_resume(void)
{
    if (!player_playing())
        player_toggle();
}

void player_next(void)
{
    transport(TRANSPORT_COMMAND_NEXT);
}

void player_previous(void)
{
    transport(TRANSPORT_COMMAND_PREVIOUS);
}

void player_seek(uint32_t ms)
{
    struct writer w;
    if (!state.now.duration_ms)
        return;
    if (ms > state.now.duration_ms)
        ms = state.now.duration_ms;
    write_begin(&w, MSG_SEEK);
    write_u32(&w, ms);
    poll_faster();
    write_send(&w);
    state.now.position_ms = ms; /* the answer corrects it */
    state.now.stamp_ms = clock_ms;
}

/* Next or Previous held down: the bar runs ahead, and the song follows once
 * the button is let go. */
void player_scan(int direction)
{
    if (direction && state.now.duration_ms) {
        scan_at = now_position();
        scan_ms = clock_ms;
        scan_steps = 0;
        scanning = (int8_t)direction;
    } else if (scanning) {
        scanning = 0;
        player_seek(scan_at);
    }
}

static void scan_on(void)
{
    if (!scanning || clock_ms - scan_ms < SCAN_MS)
        return;
    scan_ms = clock_ms;
    scan_steps += scan_steps < SCAN_STEPS_MOST;
    int32_t at = (int32_t)scan_at + scanning * (int32_t)(SCAN_STEP_MS + scan_steps * SCAN_MS);
    scan_at = at < 0 ? 0 : (uint32_t)at > state.now.duration_ms ? state.now.duration_ms : (uint32_t)at;
    apple_player_time();
}

static void set_mode(void)
{
    struct writer w;
    write_begin(&w, MSG_SET_MODE);
    write_u8(&w, state.now.shuffle);
    write_u8(&w, state.now.repeat);
    poll_faster();
    write_send(&w);
    apple_player_song();
}

void player_shuffle(uint32_t mode)
{
    if (state.now.shuffle == mode)
        return;
    state.now.shuffle = (uint8_t)mode;
    set_mode();
}

void player_repeat(uint32_t mode)
{
    if (state.now.repeat == mode)
        return;
    state.now.repeat = (uint8_t)mode;
    set_mode();
}

static int wished_mode = -1;
static uint32_t wished_mode_ms;

int player_of_spotify(void)
{
    return taken && state.now.service == SERVICE_SPOTIFY;
}

uint32_t player_mode(void)
{
    return state.now.shuffle != SHUFFLE_OFF ? SPOTIFY_SHUFFLE
           : state.now.repeat != REPEAT_OFF ? SPOTIFY_REPEAT
                                            : SPOTIFY_OFF;
}

void player_wish_mode(uint32_t mode)
{
    wished_mode = (int)mode;
    wished_mode_ms = clock_ms;
}

int player_take_wish(void)
{
    int mode = wished_mode;
    wished_mode = -1;
    if (mode < 0 || !player_of_spotify() || (uint32_t)mode == player_mode())
        return 0;
    state.now.shuffle = mode == SPOTIFY_SHUFFLE ? SHUFFLE_SONGS : SHUFFLE_OFF;
    state.now.repeat = mode == SPOTIFY_REPEAT ? REPEAT_ALL : REPEAT_OFF;
    set_mode();
    return 1;
}

void player_view_album(void)
{
    browse_from(state.now.item, ITEM_ACTION_VIEW_ALBUM);
}

void player_view_artist(void)
{
    browse_from(state.now.item, ITEM_ACTION_VIEW_ARTIST);
}

void player_turn_volume(int percent)
{
    wished = percent;
}

static void send_volume(void)
{
    if (wished < 0 || clock_ms - wish_ms < VOLUME_MS)
        return;
    wish_ms = clock_ms;
    if (request_u8(MSG_VOLUME, (uint8_t)wished)) {
        state.output_volume = (uint8_t)wished;
        wished = -1;
    }
}

void player_tick(void)
{
    send_volume();
    if (!taken)
        return;
    scan_on();
    apple_player_power();
    if (wished_mode >= 0 && clock_ms - wished_mode_ms > MODE_MS)
        player_take_wish();
    want_cover(); /* the queue may have been full */
    if (apple_player_stale())
        apple_player_song();
    uint32_t second = player_position() / 1000;
    if (second != shown_second) {
        shown_second = second;
        apple_player_time();
    }
}

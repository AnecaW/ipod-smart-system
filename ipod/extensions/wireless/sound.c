/* SPDX-License-Identifier: GPL-3.0-only */

#include "sound.h"
#include "player.h"
#include "port.h"
#include "state.h"

enum {
    LATENCY_FRAMES = 2048, STOP_MS = 2000,
    SETTLE_MS = 600, /* Apple's player pauses when ours takes over */
};

static uint8_t open;
/* First the Raspberry Pi is still to pause, then it has, and the next time it
 * plays is the listener's wish. */
static enum { OURS, YIELDING, YIELDED } standing;
static uint32_t quiet_since;

static const struct rv_pcm_source source = {
    .struct_size = sizeof source,
    .flags = RV_PCM_FOLLOW,
    .latency_frames = LATENCY_FRAMES,
    .ring = &link_ring,
};

void sound_close(void)
{
    if (!open)
        return;
    open = 0;
    port_sound_close();
}

/* Everything the iPod plays, its own songs too, goes to headphones at the
 * Raspberry Pi. When they go, the iPod's song pauses as with headphones pulled
 * from the jack; the Raspberry Pi pauses its own. */
static uint8_t away;

static void follow_output(int bluetooth)
{
    if (bluetooth == away)
        return;
    if (bluetooth) {
        away = link_sound_ready() && port_sound_send(link_sound) == RV_OK;
        return;
    }
    if (platform_playing())
        platform_pause();
    port_sound_send(NULL);
    away = 0;
}

void sound_output_changed(void)
{
    follow_output(linked() && state.output != OUTPUT_IPOD);
}

/* The headphone jack. Apple's player pauses its own song when the plug goes,
 * and so does the Raspberry Pi's. A plug that comes takes the sound along,
 * which is the Raspberry Pi's to do: it hears of both, and of a song of the
 * iPod itself, for what headphones at its side show and ask. */
static void watch_jack(void)
{
    static uint8_t plug = 2, plays = 2;
    if (!linked()) {
        plug = plays = 2; /* it is told anew */
        return;
    }
    uint8_t now = platform_jack() != 0;
    if (now != plug) {
        if (plug == 1 && !now && state.output == OUTPUT_IPOD && player_shown())
            player_pause();
        if (request_u8(MSG_JACK, now))
            plug = now;
    }
    now = !player_shown() && platform_playing();
    if (now != plays && request_u8(MSG_OWN_PLAYER, now))
        plays = now;
}

void sound_come_home(void)
{
    follow_output(0);
}

void sound_state(uint8_t play_state)
{
    if (standing == YIELDING &&
        (play_state == PLAY_STATE_PAUSED || play_state == PLAY_STATE_STOPPED))
        standing = YIELDED;
    else if (standing == YIELDED &&
             (play_state == PLAY_STATE_PLAYING || play_state == PLAY_STATE_BUFFERING))
        standing = OURS;
}

void sound_yield(void)
{
    if (standing != OURS)
        return;
    sound_close();
    standing = player_playing() ? YIELDING : YIELDED;
    if (standing == YIELDING)
        request_u8(MSG_TRANSPORT, TRANSPORT_COMMAND_PAUSE);
}

int sound_yielded(void)
{
    return standing != OURS;
}

void sound_take_back(void)
{
    standing = OURS;
}

/* The output opens with the stream and closes two seconds after it ends, so
 * a track change keeps it. */
void sound_tick(void)
{
    static uint32_t own_since;
    /* Something started a song of the iPod, by whichever way: that one is the
     * listener's choice now, also while ours is only paused. */
    if (!player_shown() || !platform_playing())
        own_since = clock_ms;
    else if (clock_ms - own_since > SETTLE_MS)
        player_give_back();
    sound_output_changed();
    watch_jack();
    if (link_status.streaming) {
        quiet_since = clock_ms;
        if (!open && standing == OURS) {
            if (port_sound_open(&source) != RV_OK)
                return;
            open = 1;
            port_sound_rate(link_status.rate);
        }
    } else if (open && clock_ms - quiet_since > STOP_MS) {
        sound_close();
    }
}

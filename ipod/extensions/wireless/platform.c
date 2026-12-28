/* SPDX-License-Identifier: GPL-3.0-only */

/* Apple's clock, player, settings and volume. */

#include "player.h"
#include "state.h"

#ifdef __arm__
#include "apple.h"
#include "osos-2.0.5.h"
#include "rv_media.h"

enum {
    HEADPHONE_PLUG = 0x089d3520, /* the SDK has no name for it */
    VOLUME_STEP = 12,            /* of 256 */
};

int platform_playing(void)
{
    return rv_player_playing();
}

void platform_pause(void)
{
    MediaPlayer_Pause(MediaPlayer_GetInstance());
}

/* What Apple's HPhoneDetTask last saw of the jack: it keeps it in a byte. */
int platform_jack(void)
{
    return *(const volatile uint8_t *)HEADPHONE_PLUG;
}

/* Through the player's own table of methods, as the buttons of the iPod go: it
 * answers for whichever song plays. */
void platform_remote(uint8_t button)
{
    typedef uint32_t (*ask)(void *);
    typedef uint32_t (*step)(void *, uint32_t);
    uint8_t *player = MediaPlayer_GetInstance();
    uint8_t *ui = player + PLAYER_UI;
    if (!player)
        return;
    int plays = RV_METHOD(ui, UI_PLAYING, ask)(ui) != 0;
    if (button == REMOTE_NEXT || button == REMOTE_PREVIOUS)
        RV_METHOD(player, button == REMOTE_NEXT ? PLAYER_NEXT : PLAYER_PREVIOUS, step)(player, 1);
    else if (button == REMOTE_TOGGLE || (button == REMOTE_PLAY && !plays) ||
             (button == REMOTE_PAUSE && plays))
        RV_METHOD(ui, UI_TOGGLE, ask)(ui);
    else if (button == REMOTE_LOUDER || button == REMOTE_SOFTER) {
        uint32_t level = platform_volume(), one = VOLUME_STEP;
        platform_set_volume(button == REMOTE_LOUDER ? level + one : level > one ? level - one : 0);
    }
}

uint32_t platform_microseconds(void)
{
    return Clock_GetMicroseconds();
}

uint32_t platform_shuffle(void)
{
    return Preferences_GetShuffleMode(RV_FIELD(App, App_browser, void *));
}

uint32_t platform_repeat(void)
{
    return Preferences_GetRepeatMode(RV_FIELD(App, App_browser, void *));
}

uint32_t platform_volume(void)
{
    typedef uint32_t (*getter)(void *);
    void *volume = Volume_Get();
    return RV_METHOD(volume, Volume_get_method, getter)(volume);
}

void platform_set_volume(uint32_t level)
{
    Volume_Apply(Volume_Get(), level, 1);
}

void platform_go_home(void)
{
    Navigator_PopToMainScreen();
}

void platform_light(void)
{
    if (PowerController_Instance)
        PowerController_PostEvent(PowerController_Get(), PowerEvent_BacklightTimerChanged);
}
#else /* the simulator decides */
extern int simulated_player_playing;
int platform_playing(void)
{
    return simulated_player_playing;
}

void platform_pause(void)
{
    simulated_player_playing = 0;
}

extern int simulated_jack, simulated_remote;
int platform_jack(void)
{
    return simulated_jack;
}

void platform_remote(uint8_t button)
{
    simulated_remote = button;
    if (player_shown() && button == REMOTE_TOGGLE)
        player_toggle();
    else if (player_shown() && button == REMOTE_NEXT)
        player_next();
    else if (player_shown() && button == REMOTE_PREVIOUS)
        player_previous();
    else if (player_shown() && button == REMOTE_PAUSE)
        player_pause();
    else if (player_shown() && button == REMOTE_PLAY)
        player_resume();
    else if (button == REMOTE_TOGGLE || (button == REMOTE_PAUSE && simulated_player_playing))
        simulated_player_playing = !simulated_player_playing;
}

extern uint32_t simulated_microseconds;
uint32_t platform_microseconds(void)
{
    return simulated_microseconds;
}

extern uint32_t simulated_shuffle, simulated_repeat;
uint32_t platform_shuffle(void)
{
    return simulated_shuffle;
}

uint32_t platform_repeat(void)
{
    return simulated_repeat;
}

extern uint32_t simulated_volume;
uint32_t platform_volume(void)
{
    return simulated_volume;
}

void platform_set_volume(uint32_t level)
{
    simulated_volume = level;
}

extern void simulated_go_home(void);
void platform_go_home(void)
{
    simulated_go_home();
}

void platform_light(void)
{
}
#endif

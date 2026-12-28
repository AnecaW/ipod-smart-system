/* SPDX-License-Identifier: GPL-3.0-only */

/* The headphone output. Apple's output device calls its fill callback for
 * every 1024 frames it plays, on MeCCAIOTask. Ours has Apple's fill them
 * first, with the player and the clicks of the menus, and then does two things
 * beside each other:
 *
 * - The ring of the USB endpoint comes in: the Raspberry Pi's music. Apple's
 *   player sends a song through its equaliser and past the audio effects of
 *   other extensions before it gets here, so the ring takes that way too, and
 *   the sound settings count for every song alike. The computer's clock and
 *   the iPod's differ a little, so a block takes a frame more or less while
 *   the ring is off its level.
 * - All of it goes out to whoever wants it, for headphones at the Raspberry
 *   Pi, and the iPod itself is silent. The volume and Sound Check are Apple's
 *   work in the codec chip behind this, so the first is the headphones' own
 *   and the second is done here.
 *
 * See port_own.h for where this comes from. */

#include "osos-2.0.5.h"
#include "port_own.h"
#include "rv_audio.h"
#include "rv_libc.h"
#include "rv_media.h"
#include "rv_sites.h"
#include "state.h"

enum {
    TICK_MS = 50, BAND = 256, /* frames off the level that nobody minds */
    EFFECT_EQ = 1,            /* the second of the three in the chain */
    EFFECT_ENABLED = 0x0c, EFFECT_PROCESS = 0x1c, /* methods of each */
    DEVICE_SOUND_CHECK = 0x14, /* int16_t: whole decibels */
    SOUND_CHECK_MOST = 12,
    FASTEST = 0x40, /* a request to the processor's clock that nobody else makes */
};

typedef void (*filler)(uint32_t frames, void **buffer);

static struct {
    const struct rv_pcm_source *source; /* NULL while it is closed */
    volatile port_taker taker;
    struct rv_timer *timer;
    filler apples_fill; /* NULL while the device has its own */
    void *mixer;
    uint32_t apples_rate, eq;
    volatile uint32_t rate, rate_now;
    volatile uint8_t filling; /* the ring fills up before it plays */
    volatile uint8_t playing;
    volatile uint8_t inside; /* the fill callback runs */
} output;

static int16_t fresh[2 * RV_PCM_BLOCK_FRAMES] __attribute__((aligned(4)));

static uint32_t mixer_rate(void)
{
    return RV_FIELD(output.mixer, AudioMixer_output_rate, uint32_t);
}

/* The sound settings ------------------------------------------------------------- */

static uint8_t *effects(void)
{
    return RV_FIELD(output.mixer, AudioMixer_effects, uint8_t *);
}

/* Where the call leads at which the audio effects are bound. It has the block
 * in r6, its frames in r4 and Apple's effects in r9, and answers with the
 * output queue, which nobody needs here. */
static uint32_t effects_call(void)
{
    uint32_t word = *(volatile uint32_t *)SITE_AudioOutputQueue_Get_call;
    if (word >> 24 != 0xeb)
        return 0;
    uint32_t target = SITE_AudioOutputQueue_Get_call + 8 + (uint32_t)((int32_t)(word << 8) >> 6);
    return target == ADDR_AudioOutputQueue_Get_thunk ? 0 : target; /* nobody is bound */
}

void call_effects(int16_t *pcm, uint32_t frames, void *context, uint32_t target);
__asm__(".text\n"
        ".arm\n"
        ".balign 4\n"
        ".type call_effects, %function\n"
        "call_effects:\n\t"
        "push {r4-r10, lr}\n\t"
        "mov r6, r0\n\t"
        "mov r4, r1\n\t"
        "mov r9, r2\n\t"
        "mov lr, pc\n\t"
        "bx r3\n\t"
        "pop {r4-r10, lr}\n\t"
        "bx lr\n"
        ".size call_effects, . - call_effects\n");

/* What Audio_ProcessEffectsAndOutput does with a song of the iPod, but for the
 * speed of an audiobook. */
static void through_the_settings(int16_t *pcm, uint32_t frames)
{
    typedef int (*enabled)(void *);
    typedef void (*process)(void *, int16_t *, uint32_t, int16_t **, uint32_t *);
    uint8_t *context = effects();
    void *eq = RV_FIELD(context, AudioEffectsContext_effects + 4 * EFFECT_EQ, void *);
    uint32_t target = effects_call(), count = frames;
    int16_t *out = pcm;
    if (RV_METHOD(eq, EFFECT_ENABLED, enabled)(eq))
        RV_METHOD(eq, EFFECT_PROCESS, process)(eq, pcm, frames, &out, &count);
    if (target)
        call_effects(pcm, frames, context, target);
}

/* Apple tells the equaliser its preset when a song of the iPod begins. */
static void follow_preset(void)
{
    uint32_t id = MediaPlayer_GetEQSettingsId(MediaPlayer_GetInstance());
    if (id == output.eq)
        return;
    output.eq = id;
    Audio_SetEQPreset((struct AudioEffectsContext *)effects(), EQ_SettingsIdToDspPreset(id));
}

/* The ring in ---------------------------------------------------------------------- */

static void add_ring(const struct rv_pcm_source *source, int16_t *out, uint32_t frames)
{
    struct rv_pcm_ring *ring = source->ring;
    uint32_t level = rv_pcm_ring_level(ring), wanted = source->latency_frames;
    uint32_t take = frames, block = frames;
    if (output.rate != output.rate_now) {
        ring->tail = ring->head; /* frames for another rate */
        output.filling = 1;
        output.playing = 0;
        return;
    }
    if (level < frames + 1) {
        int played = output.playing;
        output.filling = 1;
        output.playing = 0;
        if (!played)
            return;
        frames = take = level; /* the end of a stream plays out */
    } else {
        if (output.filling) { /* it begins at its level: what is older waited too long */
            if (level < wanted)
                return;
            ring->tail = ring->head - wanted;
            level = wanted;
        }
        output.filling = 0;
        output.playing = 1;
        take += level > wanted + BAND;
        take -= level < wanted - BAND;
    }
    for (uint32_t i = 0; i < frames; i++) {
        /* A block that takes a frame less plays its last one twice. */
        uint32_t at = ring->tail + (i < take ? i : take - 1);
        uint32_t frame = ring->frames[at & (ring->size - 1)];
        fresh[2 * i] = (int16_t)frame;
        fresh[2 * i + 1] = (int16_t)(frame >> 16);
    }
    ring->tail += take;
    memset(fresh + 2 * frames, 0, 4 * (block - frames)); /* the effects still ring out */
    through_the_settings(fresh, block);
    for (uint32_t i = 0; i < 2 * block; i++)
        out[i] = rv_saturate16(out[i] + fresh[i]);
}

/* And out ---------------------------------------------------------------------------- */

/* 10^(dB / 20) in Q12, for -12 to 12. */
static const uint16_t gains[2 * SOUND_CHECK_MOST + 1] = {
    1029, 1154, 1295, 1453, 1631, 1830, 2053, 2303, 2584, 2900, 3254, 3651, 4096,
    4596, 5157, 5786, 6492, 7284, 8173, 9170, 10289, 11544, 12953, 14533, 16306};

static void sound_check(int16_t *pcm, uint32_t frames)
{
    int32_t decibels = RV_FIELD(AudioOutputDevice_Get(), DEVICE_SOUND_CHECK, int16_t);
    if (!decibels || output.source)
        return; /* the Raspberry Pi's songs have none */
    if (decibels > SOUND_CHECK_MOST)
        decibels = SOUND_CHECK_MOST;
    if (decibels < -SOUND_CHECK_MOST)
        decibels = -SOUND_CHECK_MOST;
    int32_t gain = gains[decibels + SOUND_CHECK_MOST];
    for (uint32_t i = 0; i < 2 * frames; i++)
        pcm[i] = rv_saturate16(pcm[i] * gain >> 12);
}

static void fill(uint32_t frames, void **buffer)
{
    output.inside = 1;
    output.apples_fill(frames, buffer);
    if (frames <= RV_PCM_BLOCK_FRAMES) {
        const struct rv_pcm_source *source = output.source;
        sound_report.blocks++;
        if (source) {
            add_ring(source, *buffer, frames);
            sound_report.played += output.playing;
        }
        port_taker taker = output.taker;
        if (taker) {
            sound_check(*buffer, frames);
            taker(*buffer, frames, output.rate_now);
            memset(*buffer, 0, 4 * frames);
        }
    }
    output.inside = 0;
}

/* The device --------------------------------------------------------------------------- */

/* UI task. A song the listener starts sets another rate, and the next tick
 * sets the stream's again. */
static void tick(void *arg)
{
    uint32_t rate = output.rate;
    (void)arg;
    if (output.source) {
        if (rate != mixer_rate())
            AudioMixer_SetOutputRate(output.mixer, &rate);
        follow_preset();
    }
    output.rate_now = mixer_rate();
}

/* The headphones' device. Sound to an accessory leaves by another, which
 * keeps its callback elsewhere. */
static int headphones(void *device)
{
    typedef int (*stopper)(void *);
    return (uint32_t)RV_METHOD(device, AudioOutputDevice_stop_method, stopper) ==
           ADDR_AudioOutputDevice_Stop;
}

static int install(void)
{
    void *device = AudioOutputDevice_Get();
    if (output.apples_fill)
        return RV_OK;
    if (!headphones(device))
        return RV_CONFLICT;
    output.timer = rv_timer_start(self, TICK_MS, 1, tick, NULL);
    if (!output.timer)
        return RV_NO_MEMORY;
    output.mixer = AudioMixer_Get();
    AudioOutputQueue_Get(); /* what the effects' call ends with; it makes its ring the first time */
    output.rate_now = mixer_rate();
    output.apples_fill = RV_FIELD(device, AudioOutputDevice_fill_callback, filler);
    __asm__ volatile("" ::: "memory");
    RV_FIELD(device, AudioOutputDevice_fill_callback, filler) = fill;
    CpuSpeed_SetRequest(1, FASTEST);
    return RV_OK;
}

/* Once nobody needs it. */
static void remove(void)
{
    void *device = AudioOutputDevice_Get();
    if (!output.apples_fill || output.source || output.taker)
        return;
    if (headphones(device)) { /* a switch to an accessory put Apple's back */
        AudioOutputDevice_Stop(device);
        RV_FIELD(device, AudioOutputDevice_fill_callback, filler) = output.apples_fill;
        AudioOutputDevice_Start(device);
    }
    rv_timer_stop(self, output.timer);
    CpuSpeed_SetRequest(0, FASTEST);
    output.apples_fill = NULL;
}

static void outside(void)
{
    __asm__ volatile("" ::: "memory");
    while (output.inside)
        Scheduler_YieldOrDelay(1);
}

int own_sound_open(const struct rv_pcm_source *source)
{
    void *player = MediaPlayer_GetInstance();
    if (output.source)
        return RV_CONFLICT;
    int result = install();
    if (result != RV_OK)
        return result;
    output.apples_rate = output.rate = output.rate_now = mixer_rate();
    output.eq = ~0u;
    output.filling = 1;
    output.playing = 0;
    if (player && platform_playing())
        MediaPlayer_Pause(player);
    AudioMixer_SetSoundCheckGain(output.mixer, 0);
    follow_preset();
    __asm__ volatile("" ::: "memory");
    output.source = source;
    return RV_OK;
}

void own_sound_close(void)
{
    if (!output.source)
        return;
    output.source = NULL;
    outside();
    remove();
    uint32_t rate = output.apples_rate;
    if (mixer_rate() != rate)
        AudioMixer_SetOutputRate(output.mixer, &rate);
}

/* Whether the ring still fills up; asked in the interrupt handler. */
int own_sound_waits(void)
{
    return !output.source || output.filling;
}

void own_sound_rate(uint32_t rate)
{
    output.rate = rate;
}

int own_sound_send(port_taker taker)
{
    if (taker) {
        int result = install();
        if (result == RV_OK)
            output.taker = taker;
        return result;
    }
    output.taker = NULL;
    outside();
    remove();
    return RV_OK;
}

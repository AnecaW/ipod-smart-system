/* SPDX-License-Identifier: GPL-3.0-only */

#include "port.h"
#include "state.h"

static uint8_t refused;
volatile struct port_sound_report sound_report;

int port_watch(void (*event)(enum rv_usb_event event))
{
    int result = RV_OPTIONAL(rv_usb_watch, own_watch(event), self, event);
    refused = event && result != RV_OK;
    return result;
}

int port_taken(void)
{
    return refused || (!rv_usb_watch && own_taken());
}

int port_ejected(void)
{
    return !rv_usb_watch && own_ejected();
}

int port_select(enum rv_usb_mode mode)
{
    return RV_OPTIONAL(rv_usb_select, own_select(mode), self, mode);
}

int port_open(const struct rv_usb_function *function)
{
    return RV_OPTIONAL(rv_usb_open, own_open(function), self, function, NULL);
}

void port_close(void)
{
    RV_OPTIONAL(rv_usb_close, own_close(), self);
}

int port_submit(struct rv_usb_transfer *transfer)
{
    return RV_OPTIONAL(rv_usb_submit, own_submit(transfer), self, transfer);
}

/* The sound is always this extension's own work: rv_pcm.h adds a source
 * behind the sound settings and gives nothing back. */

int port_sound_open(const struct rv_pcm_source *source)
{
    return own_sound_open(source);
}

void port_sound_close(void)
{
    own_sound_close();
}

void port_sound_rate(uint32_t rate)
{
    own_sound_rate(rate);
}

int port_sound_send(port_taker taker)
{
    return own_sound_send(taker);
}

int port_sends(void)
{
#ifdef __arm__
    return !rv_usb_open;
#else
    return 1; /* the simulator's USB has it */
#endif
}

void port_unload(void)
{
    port_watch(NULL);
    port_sound_send(NULL);
    port_sound_close();
    port_close();
    if (!rv_usb_open)
        own_unload();
}

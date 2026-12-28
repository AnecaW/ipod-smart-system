/* SPDX-License-Identifier: GPL-3.0-only */

/* The cable and the headphone output, with the calls of rv_usb.h and rv_pcm.h.
 * A core from API 2.37 on carries them out itself. For an older core
 * port_own.c does it with a driver of its own; a test build for the emulator
 * puts port_mailbox.c in its place. */

#ifndef PORT_H
#define PORT_H
#include "rv_api.h"
#include "rv_pcm.h"
#include "rv_usb.h"

int port_watch(void (*event)(enum rv_usb_event event));
int port_taken(void); /* another extension watches the cable, and this one cannot */
int port_select(enum rv_usb_mode mode);
/* The computer had the disk and ejected it: it does not get it once more. */
int port_ejected(void);
int port_open(const struct rv_usb_function *function);
void port_close(void);
int port_submit(struct rv_usb_transfer *transfer);

int port_sound_open(const struct rv_pcm_source *source);
void port_sound_close(void);
void port_sound_rate(uint32_t rate); /* any task */
/* All that the iPod plays goes to `taker`, on the task of its output, and the
 * iPod itself is silent; NULL ends it. */
typedef void (*port_taker)(const int16_t *pcm, uint32_t frames, uint32_t rate);
int port_sound_send(port_taker taker);
/* Whether the USB function may have the endpoint that carries it. A core with
 * rv_usb.h serves two others alone. */
int port_sends(void);
/* What became of the Raspberry Pi's sound since the start, for its log. */
struct port_sound_report {
    uint32_t packets, frames; /* that came over the cable */
    uint32_t dropped;         /* packets without room in the ring */
    uint32_t restarts;        /* the endpoint heard nothing and began afresh */
    uint32_t blocks, played;  /* that the output asked for, and those with the stream in them */
};
extern volatile struct port_sound_report sound_report;

/* When the module goes. */
void port_unload(void);

/* What takes the core's place. */
int own_watch(void (*event)(enum rv_usb_event event));
int own_taken(void);
int own_ejected(void);
int own_select(enum rv_usb_mode mode);
int own_open(const struct rv_usb_function *function);
void own_close(void);
int own_submit(struct rv_usb_transfer *transfer);
int own_sound_open(const struct rv_pcm_source *source);
void own_sound_close(void);
void own_sound_rate(uint32_t rate);
int own_sound_waits(void);
int own_sound_send(port_taker taker);
void own_unload(void);

#endif

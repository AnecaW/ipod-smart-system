/* SPDX-License-Identifier: GPL-3.0-only */

/* The connection to the Raspberry Pi: one USB function with a vendor
 * interface for messages and a USB Audio 2.0 output for the sound, and the
 * framing of protocol/specification/PROTOCOL.md. link_poll hands complete
 * messages to the UI task; everything else here is the transport. */

#ifndef LINK_H
#define LINK_H
#include "link_protocol.h"
#include "rv_api.h"
#include "rv_pcm.h"
#include "rv_usb.h"

enum { LINK_INBOX_BYTES = 8192, LINK_RING_FRAMES = 4096, LINK_PACKETS = 20 };

/* Reads a payload; every getter answers 0 or "" past the end and sets `bad`. */
struct reader {
    const uint8_t *at, *end;
    int bad;
};
uint8_t read_u8(struct reader *r);
uint16_t read_u16(struct reader *r);
uint32_t read_u32(struct reader *r);
/* A length-prefixed string, cut to `capacity` at a character boundary. */
void read_text(struct reader *r, char *out, uint32_t capacity);

/* Builds one message; the writer ignores what does not fit and sets `bad`. */
struct writer {
    uint8_t data[LINK_MESSAGE_MAX / 2];
    uint32_t used;
    int bad;
};
void write_begin(struct writer *w, uint8_t type);
void write_u8(struct writer *w, uint32_t value);
void write_u16(struct writer *w, uint32_t value);
void write_u32(struct writer *w, uint32_t value);
void write_text(struct writer *w, const char *text);
/* Sends it; the request id, or 0 when the link is down or its queue is full. */
uint16_t write_send(struct writer *w);

uint16_t link_crc(const uint8_t *data, uint32_t bytes);

struct link_status {
    uint8_t open;      /* the function is selected */
    uint8_t active;    /* the host configured it */
    uint8_t streaming; /* the host sends audio */
    uint8_t heard;     /* the host spoke the protocol since the function opened */
    uint8_t reset;     /* the host asked to start afresh; link_poll clears it */
    uint32_t rate;
    uint32_t errors; /* messages dropped for a bad checksum or order */
};
extern volatile struct link_status link_status;
extern struct rv_pcm_ring link_ring;

/* Opens the function and connects it: rv_result. UI task, in answer to
 * RV_USB_COMPUTER. */
int link_open(void);
void link_close(void);
/* The iPod's own sound to the host, for headphones there: a port_taker. It
 * wants link_sound_ready first, on the UI task; 0 when it cannot go. */
int link_sound_ready(void);
void link_sound(const int16_t *pcm, uint32_t frames, uint32_t rate);
/* Calls `receive` for every message that arrived. UI task. */
void link_poll(void (*receive)(uint8_t type, uint16_t id, struct reader *payload));

#endif

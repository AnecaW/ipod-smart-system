/* SPDX-License-Identifier: GPL-3.0-only */

/* For a test build that runs in ipod/emulator: the cable is a mailbox of that
 * machine, and a program on the computer sits at its other end. A frame is a
 * letter, two bytes of length and that many bytes of data.
 *
 *     to the iPod     P plugged   A configured   S interface alternate
 *                     C the eight bytes of a control request, then its data
 *     from the iPod   R the result as two bytes, then the reply
 *                     I an interrupt packet      M the mode it chose
 *
 * Never install a package built with this on an iPod. */

#include "port.h"
#include "rv_libc.h"
#include "state.h"

#define MAILBOX ((volatile uint32_t *)0x3b000000)
enum { WAITING, TAKE, PUT, FLUSH };
enum { POLL_MS = 10, FRAME = 600 };

static void (*watcher)(enum rv_usb_event event);
static const struct rv_usb_function *function;
static struct rv_timer *timer;
static uint8_t frame[FRAME], plugged, configured, selected;
static uint32_t used;

static void send(char kind, const void *head, uint32_t head_bytes, const void *data, uint32_t bytes)
{
    const uint8_t *from = head;
    uint32_t length = head_bytes + bytes;
    MAILBOX[PUT] = (uint8_t)kind;
    MAILBOX[PUT] = length & 255;
    MAILBOX[PUT] = length >> 8;
    for (uint32_t i = 0; i < head_bytes; i++)
        MAILBOX[PUT] = from[i];
    from = data;
    for (uint32_t i = 0; i < bytes; i++)
        MAILBOX[PUT] = from[i];
    MAILBOX[FLUSH] = 1;
}

static void configure(int on)
{
    if (on == configured || !function)
        return;
    configured = (uint8_t)on;
    function->event(NULL, on ? RV_USB_FUNCTION_ACTIVE : RV_USB_FUNCTION_INACTIVE, 1);
}

static void control(const uint8_t *data, uint32_t bytes)
{
    static uint8_t reply[RV_USB_CONTROL_IN_BYTES];
    struct rv_usb_setup setup = {data[0], data[1], (uint16_t)(data[2] | data[3] << 8),
                                 (uint16_t)(data[4] | data[5] << 8),
                                 (uint16_t)(data[6] | data[7] << 8)};
    int result = -1;
    if (function && configured) {
        memcpy(reply, data + 8, bytes - 8);
        result = function->control(NULL, &setup, reply);
    }
    int16_t head = (int16_t)result;
    send('R', &head, 2, reply, (setup.type & 0x80) && result > 0 ? (uint32_t)result : 0);
}

static void plug(int in)
{
    if (in == plugged)
        return;
    plugged = (uint8_t)in;
    if (!in)
        configure(0);
    selected = 0;
    if (watcher)
        watcher(in ? RV_USB_COMPUTER : RV_USB_DISCONNECTED);
}

static void received(char kind, const uint8_t *data, uint32_t bytes)
{
    if (kind == 'P')
        plug(data[0]);
    else if (kind == 'A')
        configure(data[0]);
    else if (kind == 'S' && function && configured)
        function->event(NULL, RV_USB_FUNCTION_ALTERNATE, data[0] | (uint32_t)data[1] << 8);
    else if (kind == 'C' && bytes >= 8)
        control(data, bytes);
}

static void poll(void *arg)
{
    (void)arg;
    /* As many requests as come at once, each with its answer. */
    for (uint32_t waiting = MAILBOX[WAITING]; waiting; waiting = MAILBOX[WAITING]) {
        while (waiting--) {
            frame[used++ % FRAME] = (uint8_t)MAILBOX[TAKE];
            uint32_t length = used >= 3 ? frame[1] | (uint32_t)frame[2] << 8 : FRAME;
            if (used >= 3 && used == 3 + length) {
                used = 0;
                received((char)frame[0], frame + 3, length);
            }
        }
    }
}

int own_taken(void)
{
    return 0;
}

int own_watch(void (*event)(enum rv_usb_event event))
{
    watcher = event;
    if (event && !timer)
        timer = rv_timer_start(self, POLL_MS, 1, poll, NULL);
    return RV_OK;
}

int own_select(enum rv_usb_mode mode)
{
    uint8_t value = (uint8_t)mode;
    if (!plugged)
        return RV_NOT_BOUND;
    selected = 1;
    send('M', &value, 1, NULL, 0);
    return RV_OK;
}

int own_open(const struct rv_usb_function *f)
{
    function = f;
    return RV_OK;
}

static void ask_again(void *arg)
{
    (void)arg;
    if (plugged && !selected && watcher)
        watcher(RV_USB_COMPUTER);
}

void own_close(void)
{
    configure(0);
    if (!function)
        return;
    function = NULL;
    selected = 0;
    rv_timer_start(self, 1, 0, ask_again, NULL);
}

int own_submit(struct rv_usb_transfer *transfer)
{
    if (!configured || transfer->bytes > 64)
        return RV_NOT_BOUND;
    send('I', NULL, 0, transfer->data, transfer->bytes);
    transfer->result = RV_OK;
    transfer->actual = transfer->bytes;
    if (transfer->done)
        transfer->done(transfer);
    return RV_OK;
}

/* The emulated machine has no use for the sound. */
int own_sound_open(const struct rv_pcm_source *source)
{
    (void)source;
    return RV_OK;
}

void own_sound_close(void)
{
}

void own_sound_rate(uint32_t rate)
{
    (void)rate;
}

int own_sound_send(port_taker taker)
{
    (void)taker;
    return RV_OK;
}

void own_unload(void)
{
    timer = NULL;
}

int own_ejected(void)
{
    return 0;
}

/* SPDX-License-Identifier: GPL-3.0-only */

/* The controller has one OUT endpoint beside endpoint 0. The sound takes it,
 * since the core moves isochronous packets in its interrupt handler and polls
 * bulk ones on the scheduler tick. Messages to the iPod therefore come as
 * class requests to interface 0 with up to 64 bytes each, which the host
 * controller acknowledges; a stall tells the host that the inbox is full.
 * Messages to the host leave on the interrupt endpoint, and the iPod's sound
 * for Bluetooth headphones in blocks on the bulk one.
 *
 * The audio interface offers two alternates, each with a fixed clock: 1 is
 * 44.1 kHz and 2 is 48 kHz. The core passes class writes to interface 0 alone,
 * so the host could not set a programmable clock on the audio interface. */

#include "link.h"
#include "glyphs.h"
#include "port.h"
#include "rv_libc.h"
#include "state.h"

enum {
    CONTROL_INTERFACE = 0, AUDIO_INTERFACE = 1, STREAM_INTERFACE = 2,
    CLOCK_44 = 1, CLOCK_48 = 2, INPUT_44 = 3, INPUT_48 = 4, OUTPUT_44 = 5, OUTPUT_48 = 6,
    AUDIO_PACKET = 196, /* 48 frames and one more */
    AUDIO_CONTROL_BYTES = 9 + 2 * 8 + 2 * 17 + 2 * 12,
    UAC_CUR = 1, UAC_RANGE = 2, UAC_CLOCK_FREQUENCY = 1, UAC_CLOCK_VALID = 2,
    TYPE_IN = 0xa1, TYPE_OUT = 0x21,
};

#define CLOCK(id) 8, 0x24, 10, (id), 1, 5, 0, 0
#define INPUT(id, clock) 17, 0x24, 2, (id), 1, 1, 0, (clock), 2, 3, 0, 0, 0, 0, 0, 0, 0
#define OUTPUT(id, input, clock) 12, 0x24, 3, (id), 2, 3, 0, (input), (clock), 0, 0, 0
#define STREAM(alternate, input)                                                                \
    9, 4, STREAM_INTERFACE, (alternate), 1, 1, 2, 0x20, 0,                                      \
    16, 0x24, 1, (input), 0, 1, 1, 0, 0, 0, 2, 3, 0, 0, 0, 0,                                   \
    6, 0x24, 2, 1, 2, 16,                                                                       \
    RV_USB_ENDPOINT(RV_USB_EP_02, 9, AUDIO_PACKET, 4),                                          \
    8, 0x25, 1, 0, 0, 0, 0, 0

enum { EP_81 = 0x81, SOUND_BACK_AT = 9 + 7, ENDPOINT_BYTES = 7, INTERFACE_ENDPOINTS = 4 };

static uint8_t descriptors[] = {
    /* Messages: 64-byte interrupt packets, one a millisecond. The sound that goes back
     * comes last here, so that a port without it leaves it out. */
    9, 4, CONTROL_INTERFACE, 0, 2, LINK_INTERFACE_CLASS, LINK_INTERFACE_SUBCLASS,
    LINK_INTERFACE_PROTOCOL, RV_USB_STRING_FIRST,
    RV_USB_ENDPOINT(RV_USB_EP_83, 3, LINK_PACKET_IN, 4),
    RV_USB_ENDPOINT(EP_81, 2, 512, 0),
    /* The audio function. */
    8, 11, AUDIO_INTERFACE, 2, 1, 0, 0x20, 0,
    9, 4, AUDIO_INTERFACE, 0, 0, 1, 1, 0x20, 0,
    9, 0x24, 1, 0, 2, 8, RV_USB_U16(AUDIO_CONTROL_BYTES), 0,
    CLOCK(CLOCK_44), CLOCK(CLOCK_48),
    INPUT(INPUT_44, CLOCK_44), INPUT(INPUT_48, CLOCK_48),
    OUTPUT(OUTPUT_44, INPUT_44, CLOCK_44), OUTPUT(OUTPUT_48, INPUT_48, CLOCK_48),
    9, 4, STREAM_INTERFACE, 0, 0, 1, 2, 0x20, 0,
    STREAM(1, INPUT_44),
    STREAM(2, INPUT_48),
};
static const char *const strings[] = {"iPod Wireless"};

volatile struct link_status link_status = {.rate = 44100};
struct rv_pcm_ring link_ring;

/* Assembly of the message the host is sending, on Apple's USB task. */
static struct {
    uint8_t data[LINK_MESSAGE_MAX];
    uint16_t used, next;
} partial;

/* Complete messages on their way to the UI task: a two-byte size and the
 * message, one writer and one reader. */
static uint8_t *inbox;
static volatile uint32_t inbox_head, inbox_tail;

static struct packet {
    struct rv_usb_transfer transfer;
    uint8_t data[LINK_PACKET_IN] __attribute__((aligned(4)));
} packets[LINK_PACKETS];
static uint16_t next_id = 1;

#define BARRIER() __asm__ volatile("" ::: "memory")

uint16_t link_crc(const uint8_t *data, uint32_t bytes)
{
    uint32_t crc = 0xffff;
    for (uint32_t i = 0; i < bytes; i++) {
        crc ^= (uint32_t)data[i] << 8;
        for (int bit = 0; bit < 8; bit++)
            crc = crc & 0x8000 ? crc << 1 ^ 0x1021 : crc << 1;
    }
    return (uint16_t)crc;
}

/* The checksum covers the header without its own field, then the payload. */
static uint16_t message_crc(const uint8_t *message, uint32_t payload)
{
    uint32_t crc = link_crc(message, 6);
    for (uint32_t i = 0; i < payload; i++) {
        crc ^= (uint32_t)message[LINK_HEADER_BYTES + i] << 8;
        for (int bit = 0; bit < 8; bit++)
            crc = crc & 0x8000 ? crc << 1 ^ 0x1021 : crc << 1;
        crc &= 0xffff;
    }
    return (uint16_t)crc;
}

static uint32_t inbox_room(void)
{
    return LINK_INBOX_BYTES - (inbox_head - inbox_tail);
}

static void inbox_put(uint32_t at, uint8_t value)
{
    inbox[at & (LINK_INBOX_BYTES - 1)] = value;
}

static uint8_t inbox_get(uint32_t at)
{
    return inbox[at & (LINK_INBOX_BYTES - 1)];
}

/* One segment. -1 stalls: the host tries the segment again for a full
 * inbox and starts the message again for one out of order. */
static int receive_segment(uint32_t value, const uint8_t *data, uint32_t bytes)
{
    uint32_t segment = value & ~(uint32_t)LINK_SEND_LAST;
    if (!segment)
        partial.used = partial.next = 0;
    if (!inbox || segment != partial.next || partial.used + bytes > sizeof partial.data) {
        link_status.errors++;
        return -1;
    }
    int last = (value & LINK_SEND_LAST) != 0;
    if (last && inbox_room() < partial.used + bytes + 2u)
        return -1;
    memcpy(partial.data + partial.used, data, bytes);
    partial.used += bytes;
    partial.next++;
    if (!last)
        return 0;
    uint32_t payload = partial.used < LINK_HEADER_BYTES
                           ? 0xffffffffu : partial.data[4] | (uint32_t)partial.data[5] << 8;
    uint32_t used = partial.used;
    partial.used = partial.next = 0;
    if (payload != used - LINK_HEADER_BYTES || partial.data[0] != LINK_MAJOR ||
        message_crc(partial.data, payload) != (partial.data[6] | partial.data[7] << 8)) {
        link_status.errors++;
        return -1;
    }
    uint32_t head = inbox_head;
    inbox_put(head, used & 255);
    inbox_put(head + 1, used >> 8);
    for (uint32_t i = 0; i < used; i++)
        inbox_put(head + 2 + i, partial.data[i]);
    BARRIER();
    inbox_head = head + 2 + used;
    link_status.heard = 1;
    return 0;
}

static unsigned put32(uint8_t *out, uint32_t value)
{
    for (int i = 0; i < 4; i++)
        out[i] = (uint8_t)(value >> 8 * i);
    return 4;
}

/* The fixed clocks answer their one rate and that they are valid. */
static int audio_get(const struct rv_usb_setup *s, uint8_t *data)
{
    uint32_t entity = s->index >> 8, selector = s->value >> 8;
    uint32_t rate = entity == CLOCK_44 ? 44100 : entity == CLOCK_48 ? 48000 : 0;
    if (!rate)
        return -1;
    if (s->request == UAC_CUR && selector == UAC_CLOCK_VALID) {
        data[0] = 1;
        return 1;
    }
    if (selector != UAC_CLOCK_FREQUENCY)
        return -1;
    if (s->request == UAC_CUR)
        return (int)put32(data, rate);
    if (s->request != UAC_RANGE)
        return -1;
    data[0] = 1;
    data[1] = 0;
    put32(data + 2, rate);
    put32(data + 6, rate);
    put32(data + 10, 0);
    return 14;
}

/* Apple's USB device task. */
static int control(void *arg, const struct rv_usb_setup *s, uint8_t *data)
{
    (void)arg;
    if (s->type == TYPE_IN && (s->index & 255) == AUDIO_INTERFACE)
        return audio_get(s, data);
    if (s->index != CONTROL_INTERFACE)
        return -1;
    if (s->type == TYPE_IN && s->request == LINK_REQUEST_INFO) {
        data[0] = LINK_MAJOR;
        data[1] = LINK_MINOR;
        data[2] = LINK_INBOX_BYTES & 255;
        data[3] = LINK_INBOX_BYTES >> 8;
        put32(data + 4, link_status.errors);
        return 8;
    }
    if (s->type == TYPE_IN && s->request == LINK_REQUEST_SOUND) {
        put32(data, sound_report.packets);
        put32(data + 4, sound_report.frames);
        put32(data + 8, sound_report.dropped);
        put32(data + 12, sound_report.restarts);
        put32(data + 16, sound_report.blocks);
        put32(data + 20, sound_report.played);
        put32(data + 24, rv_pcm_ring_level(&link_ring));
        put32(data + 28, link_status.streaming | link_status.rate << 8);
        return 32;
    }
    if (s->type != TYPE_OUT)
        return -1;
    if (s->request == LINK_REQUEST_SEND && data)
        return receive_segment(s->value, data, s->length);
    if (s->request == LINK_REQUEST_RESET) {
        partial.used = partial.next = 0;
        link_status.reset = 1;
        link_status.heard = 1;
        return 0;
    }
    return -1;
}

static void event(void *arg, enum rv_usb_function_event e, uint32_t value)
{
    (void)arg;
    if (e == RV_USB_FUNCTION_ACTIVE) {
        link_status.active = 1;
    } else if (e == RV_USB_FUNCTION_INACTIVE) {
        link_status.active = link_status.streaming = 0;
        partial.used = partial.next = 0;
    } else if ((value & 255) == STREAM_INTERFACE) {
        uint32_t alternate = value >> 8;
        if (alternate) {
            link_status.rate = alternate == 1 ? 44100 : 48000;
            port_sound_rate(link_status.rate);
        }
        link_status.streaming = alternate != 0;
    }
}

static struct rv_usb_function function = {
    .struct_size = sizeof function,
    .descriptors = descriptors,
    .descriptor_bytes = sizeof descriptors,
    .serial_suffix = LINK_SERIAL_SUFFIX,
    .string_count = 1,
    .strings = strings,
    .product = "iPod",
    .iso_ring = &link_ring,
    .event = event,
    .control = control,
};

/* USB worker task; the core has cleared `busy`. */
static void packet_done(struct rv_usb_transfer *t)
{
    (void)t;
}

/* The iPod's sound on its way out ------------------------------------------------ */

enum {
    BLOCKS = 16, /* 0.37 s, for when a song begins or the disk starts */
    BLOCK_FRAMES = (LINK_SOUND_BACK - LINK_SOUND_BACK_HEAD) / 4,
    QUIET_BLOCKS = 130, /* three seconds of silence, and nothing goes out any more */
};
static struct block {
    struct rv_usb_transfer transfer;
    uint32_t *data;
} blocks[BLOCKS];
static uint32_t *block_memory;
static uint32_t filling, filled, quiet, sequence, block_rate;

static int start_block(uint32_t rate)
{
    struct block *b = blocks + filling;
    uint32_t number = sequence++; /* the host sees which are missing */
    if (b->transfer.busy)
        return 0; /* it does not keep up: these frames are lost */
    b->data[0] = LINK_SOUND_BACK_MAGIC | number << 16;
    b->data[1] = block_rate = rate;
    return 1;
}

/* The task of the iPod's output, every 1024 frames. */
void link_sound(const int16_t *pcm, uint32_t frames, uint32_t rate)
{
    const uint32_t *in = (const uint32_t *)pcm;
    uint32_t loud = 0;
    if (!block_memory || !link_status.active)
        return;
    for (uint32_t i = 0; i < frames; i++)
        loud |= in[i];
    quiet = loud ? 0 : quiet + 1;
    if (quiet > QUIET_BLOCKS)
        return;
    if (rate != block_rate)
        filled = 0;
    while (frames) {
        if (!filled && !start_block(rate))
            return;
        struct block *b = blocks + filling;
        uint32_t take = BLOCK_FRAMES - filled;
        if (take > frames)
            take = frames;
        memcpy((uint8_t *)b->data + LINK_SOUND_BACK_HEAD + 4 * filled, in, 4 * take);
        in += take;
        frames -= take;
        filled += take;
        if (filled < BLOCK_FRAMES)
            return;
        filled = 0;
        b->transfer = (struct rv_usb_transfer){.data = b->data, .bytes = LINK_SOUND_BACK,
                                               .endpoint = EP_81, .done = packet_done};
        if (port_submit(&b->transfer) == RV_OK)
            filling = (filling + 1) % BLOCKS;
    }
}

int link_sound_ready(void)
{
    if (!port_sends() || !link_status.active)
        return 0;
    if (!block_memory) {
        block_memory = rv_alloc(self, BLOCKS * LINK_SOUND_BACK);
        if (!block_memory)
            return 0;
        memset(blocks, 0, sizeof blocks);
        for (uint32_t i = 0; i < BLOCKS; i++)
            blocks[i].data = block_memory + i * LINK_SOUND_BACK / 4;
        filling = filled = 0;
    }
    quiet = 0;
    return 1;
}

static void describe(void)
{
    static uint8_t left_out;
    if (port_sends() || left_out)
        return;
    left_out = 1;
    descriptors[INTERFACE_ENDPOINTS] = 1;
    memmove(descriptors + SOUND_BACK_AT, descriptors + SOUND_BACK_AT + ENDPOINT_BYTES,
            sizeof descriptors - SOUND_BACK_AT - ENDPOINT_BYTES);
    function.descriptor_bytes -= ENDPOINT_BYTES;
}

int link_open(void)
{
    if (link_status.open)
        return RV_OK;
    describe();
    inbox = rv_alloc(self, LINK_INBOX_BYTES);
    link_ring = (struct rv_pcm_ring){.frames = rv_alloc(self, LINK_RING_FRAMES * 4),
                                     .size = LINK_RING_FRAMES};
    inbox_head = inbox_tail = 0;
    partial.used = partial.next = 0;
    memset(packets, 0, sizeof packets);
    link_status.heard = link_status.reset = link_status.streaming = link_status.active = 0;
    int result = inbox && link_ring.frames ? port_open(&function) : RV_NO_MEMORY;
    if (result == RV_OK && (result = port_select(RV_USB_FUNCTION)) != RV_OK)
        port_close();
    if (result != RV_OK) {
        rv_free(self, inbox);
        rv_free(self, link_ring.frames);
        inbox = NULL;
        link_ring.frames = NULL;
        return result;
    }
    link_status.open = 1;
    return RV_OK;
}

/* The caller closes the PCM output first, in and out: it has the memory. */
void link_close(void)
{
    if (!link_status.open)
        return;
    port_close();
    link_status.open = link_status.active = link_status.streaming = link_status.heard = 0;
    rv_free(self, inbox);
    rv_free(self, link_ring.frames);
    rv_free(self, block_memory);
    inbox = NULL;
    link_ring.frames = NULL;
    block_memory = NULL;
}

void link_poll(void (*receive)(uint8_t type, uint16_t id, struct reader *payload))
{
    static uint8_t message[LINK_MESSAGE_MAX];
    while (inbox && inbox_tail != inbox_head) {
        uint32_t tail = inbox_tail;
        uint32_t bytes = inbox_get(tail) | (uint32_t)inbox_get(tail + 1) << 8;
        for (uint32_t i = 0; i < bytes && i < sizeof message; i++)
            message[i] = inbox_get(tail + 2 + i);
        BARRIER();
        inbox_tail = tail + 2 + bytes;
        struct reader payload = {message + LINK_HEADER_BYTES, message + bytes, 0};
        receive(message[1], (uint16_t)(message[2] | message[3] << 8), &payload);
    }
}

static struct packet *free_packet(void)
{
    for (unsigned i = 0; i < LINK_PACKETS; i++)
        if (!packets[i].transfer.busy)
            return packets + i;
    return NULL;
}

void write_begin(struct writer *w, uint8_t type)
{
    w->used = LINK_HEADER_BYTES;
    w->bad = 0;
    w->data[0] = LINK_MAJOR;
    w->data[1] = type;
}

void write_u8(struct writer *w, uint32_t value)
{
    if (w->used >= sizeof w->data) {
        w->bad = 1;
        return;
    }
    w->data[w->used++] = (uint8_t)value;
}

void write_u16(struct writer *w, uint32_t value)
{
    write_u8(w, value & 255);
    write_u8(w, value >> 8 & 255);
}

void write_u32(struct writer *w, uint32_t value)
{
    write_u16(w, value & 0xffff);
    write_u16(w, value >> 16);
}

void write_text(struct writer *w, const char *text)
{
    uint32_t length = strlen(text);
    if (length > 255)
        length = 255;
    write_u8(w, length);
    for (uint32_t i = 0; i < length; i++)
        write_u8(w, (uint8_t)text[i]);
}

uint16_t write_send(struct writer *w)
{
    if (w->bad || !link_status.active)
        return 0;
    uint32_t payload = w->used - LINK_HEADER_BYTES;
    uint32_t room = LINK_PACKET_IN - 1, count = (w->used + room - 1) / room, idle = 0;
    for (unsigned i = 0; i < LINK_PACKETS; i++)
        idle += !packets[i].transfer.busy;
    if (idle < count)
        return 0;
    uint16_t id = next_id;
    next_id = next_id == 0xffff ? 1 : next_id + 1;
    w->data[2] = id & 255;
    w->data[3] = id >> 8;
    w->data[4] = payload & 255;
    w->data[5] = payload >> 8;
    uint32_t crc = message_crc(w->data, payload);
    w->data[6] = crc & 255;
    w->data[7] = crc >> 8;
    for (uint32_t part = 0; part < count; part++) {
        uint32_t at = part * room, bytes = w->used - at;
        if (bytes > room)
            bytes = room;
        struct packet *p = free_packet();
        if (!p)
            return 0;
        p->data[0] = (uint8_t)(part | (part + 1 == count ? LINK_PACKET_LAST : 0));
        memcpy(p->data + 1, w->data + at, bytes);
        p->transfer = (struct rv_usb_transfer){.data = p->data, .bytes = (uint16_t)(bytes + 1),
                                               .endpoint = RV_USB_EP_83, .done = packet_done};
        if (port_submit(&p->transfer) != RV_OK)
            return 0;
    }
    return id;
}

uint8_t read_u8(struct reader *r)
{
    if (r->at >= r->end) {
        r->bad = 1;
        return 0;
    }
    return *r->at++;
}

uint16_t read_u16(struct reader *r)
{
    uint16_t low = read_u8(r);
    return (uint16_t)(low | read_u8(r) << 8);
}

uint32_t read_u32(struct reader *r)
{
    uint32_t low = read_u16(r);
    return low | (uint32_t)read_u16(r) << 16;
}

void read_text(struct reader *r, char *out, uint32_t capacity)
{
    char text[256];
    uint32_t length = read_u8(r);
    if (length > (uint32_t)(r->end - r->at)) {
        length = (uint32_t)(r->end - r->at);
        r->bad = 1;
    }
    memcpy(text, r->at, length);
    text[length] = 0;
    r->at += length;
    rv_copy_utf8(out, capacity, text);
    glyphs_want(out);
}

/* SPDX-License-Identifier: GPL-3.0-only */

/* The function in the place of the iPod's disk. All that a computer reads from
 * the iPod, Apple's USB device loop makes of the objects in its slots, the
 * order they come in, two descriptors and a few strings. Those are lent ours
 * between two rounds of the loop. No hook is needed for it: an older core has
 * room for eight at places it has no name for, which all extensions share.
 *
 * - usb_swap_configs, a debug option of Apple's, has the loop offer one
 *   configuration, that of accessories, and put a letter before the serial
 *   number. The order of its interfaces then names ours, and a computer keeps
 *   their drivers apart from the disk's.
 * - Each interface is an object with the methods of Apple's own. They give the
 *   descriptors, answer SET_INTERFACE and hand the class requests to `control`,
 *   all on Apple's USB device task.
 * - Apple's driver takes one isochronous packet and drops its length. An
 *   interrupt handler that runs before Apple's takes each packet of endpoint
 *   2, copies its frames into the ring and arms the next.
 * - A task of its own sends the messages and the sound that goes back. The same
 *   interrupt wakes it when one has gone. It never waits for a time: Apple's
 *   semaphore loses a post that comes as such a wait runs out, and with it the
 *   next one, so a message lay there until another followed.
 *
 * See port_own.h for where this comes from. */

#include "osos-2.0.5.h"
#include "port_own.h"
#include "rv_libc.h"
#include "rv_ui.h"
#include "state.h"

/* What the SDK has no names for yet. */
enum {
    USBDeviceState_orders = 0x18, /* two pointers: the order of slots for the disk, for accessories */
    USBDevice_interface_string = 0x58, /* string 4 */
    USBInterface_alternate = 0x04,     /* byte: what the loop answers to GET_INTERFACE */
    USBInterface_describe_method = 0x08,       /* (object, length, high speed, number) */
    USBInterface_describe_class_method = 0x0c, /* (object, type, length, high speed) */
    SLOTS = 4, NO_SLOT = 4,                    /* which also ends an order */
    DESCRIPTOR_CLASS = 4, CLASS_BYTES = 3,     /* in the device's and the qualifier */
    INTERFACE_STRING = 4,
};

enum {
    ENDPOINTS = 3, METHODS = 12,
    INTERFACES = 3, /* the fourth slot stays: it tells whether an accessory is there */
    ISO = 1, BULK = 2, INTERRUPT = 3,
    DAINT = USBControllerRegisters_daint,
    OUT_2 = 2 * USBControllerRegisters_endpoint_stride,
    DOEPCTL = USBControllerRegisters_doepctl0 + OUT_2,
    DOEPINT = USBControllerRegisters_doepint0 + OUT_2,
    DOEPTSIZ = USBControllerRegisters_doeptsiz0 + OUT_2,
    DOEPDMA = USBControllerRegisters_doepdma0 + OUT_2,
    DONE = 1, DISABLED = 2, /* bits of DOEPINT */
    GINTSTS = 0x14, OUT_NAK_EFFECTIVE = 1u << 7, /* the SDK has no names for these */
    DCTL = 0x804, SET_OUT_NAK = 1u << 9, CLEAR_OUT_NAK = 1u << 10,
    PATIENCE = 20000, /* looks at a register: a millisecond or two */
    IN_PENDING = 0xffff, /* in DAINT */
    LISTEN_MS = 6, LISTEN_TURNS = 12, /* for the first packet of a stream */
    LINE = 32,
    PACKET_ROOM = 7 * LINE, /* the largest isochronous packet, in whole cache lines */
    WORKER_STACK = 0x1000,
    WORKER_LEVEL = 9, /* below Apple's USB task and above what works in the background */
    STALL_TICKS = 2, /* without a packet before the endpoint starts afresh */
    UNLOAD_MS = 2000,
};
#define ENABLE (1u << 31)
#define DISABLE (1u << 30)
#define ODD_FRAME (1u << 29)
#define EVEN_FRAME (1u << 28)
#define SET_NAK (1u << 27)
#define CLEAR_NAK (1u << 26)
#define OUT_2_PENDING (1u << (16 + 2)) /* in DAINT */
#define REGISTER(offset) (*(volatile uint32_t *)(ADDR_USBController_Registers + (offset)))
#define BARRIER() __asm__ volatile("" ::: "memory")

struct endpoint {
    uint8_t address, type;
    uint16_t packet;
    struct rv_usb_transfer *head, *tail;
    int slot;            /* Apple's slot of the transfer on its way, -1 for none */
    uint32_t generation; /* the configuration it went out on */
};

static const struct rv_usb_function *volatile function;
static struct endpoint endpoints[ENDPOINTS];
static uint8_t endpoint_count, interfaces, has_association;
static uint8_t stream;            /* the interface with the isochronous endpoint */
static uint8_t stream_alternates; /* bit n: alternate n has it */
static uint8_t last_alternate[INTERFACES];

static volatile uint8_t callers; /* inside the function's callbacks */
static uint8_t wanted, lent; /* the computer gets ours: from the next round on, and now */
static volatile uint8_t configured, streaming, high_speed;
static volatile uint32_t generation; /* counts the ends of a configuration */
static uint8_t *device;

static uint8_t packet_block[2 * PACKET_ROOM + LINE];
static uint8_t armed, idle_ticks;
static uint16_t packet_bytes;
static uint32_t parity = EVEN_FRAME; /* or ODD_FRAME, for the next packet */
static volatile uint8_t listening; /* turns left until the first packet has come */
static volatile uint32_t packets_seen, packets_before;

static void *work; /* a semaphore */
static volatile uint8_t working, leaving;

/* Callbacks. own_close takes `function` away and waits for the last to return. */

static const struct rv_usb_function *enter(void)
{
    uint32_t lock = rv_irq_save();
    const struct rv_usb_function *f = function;
    if (f)
        callers++;
    rv_irq_restore(lock);
    return f;
}

static void leave(void)
{
    uint32_t lock = rv_irq_save();
    callers--;
    rv_irq_restore(lock);
}

static int control(const struct rv_usb_setup *setup, uint8_t *data)
{
    const struct rv_usb_function *f = enter();
    if (!f)
        return -1;
    int result = f->control(NULL, setup, data);
    leave();
    return result;
}

static void event(enum rv_usb_function_event e, uint32_t value)
{
    const struct rv_usb_function *f = enter();
    if (!f)
        return;
    f->event(NULL, e, value);
    leave();
}

/* Descriptors */

static struct endpoint *endpoint_of(uint32_t address)
{
    for (uint32_t i = 0; i < endpoint_count; i++)
        if (endpoints[i].address == address)
            return endpoints + i;
    return NULL;
}

/* 0 when there is an endpoint this file cannot serve. */
static int read_descriptors(const struct rv_usb_function *f)
{
    const uint8_t *end = f->descriptors + f->descriptor_bytes;
    uint32_t interface = 0, alternate = 0;
    endpoint_count = interfaces = has_association = stream_alternates = 0;
    stream = 0xff;
    memset(last_alternate, 0, sizeof last_alternate);
    for (const uint8_t *d = f->descriptors; d < end; d += d[0]) {
        if (d[1] == 11) {
            has_association = 1;
        } else if (d[1] == 4) {
            interface = d[2];
            alternate = d[3];
            if (interface >= INTERFACES)
                return 0;
            interfaces = interface >= interfaces ? (uint8_t)(interface + 1) : interfaces;
            last_alternate[interface] = (uint8_t)alternate;
        } else if (d[1] == 5) {
            uint8_t type = d[3] & 3;
            uint16_t packet = (uint16_t)(d[4] | d[5] << 8);
            if (type == ISO) {
                stream = (uint8_t)interface;
                stream_alternates |= (uint8_t)(1u << alternate);
                packet_bytes = packet;
            }
            if (endpoint_of(d[2]))
                continue;
            if (endpoint_count == ENDPOINTS || (type == ISO && packet > PACKET_ROOM))
                return 0;
            endpoints[endpoint_count++] =
                (struct endpoint){.address = d[2], .type = type, .packet = packet, .slot = -1};
        }
    }
    return interfaces && f->descriptor_bytes <= RV_USB_DESCRIPTOR_BYTES;
}

/* An endpoint descriptor at full speed. */
static void slow_down(uint8_t *d)
{
    uint32_t type = d[3] & 3, interval = d[6];
    if (type == BULK) {
        d[4] = 64;
        d[5] = 0;
    } else if (type == INTERRUPT) { /* the same period, in frames */
        uint32_t frames = interval > 4 ? 1u << (interval - 4) : 1;
        d[6] = frames > 255 ? 255 : (uint8_t)frames;
    } else {
        d[6] = interval > 4 ? (uint8_t)(interval - 3) : 1;
    }
}

/* The sound, on the interrupt */

static void invalidate(const void *data, uint32_t bytes)
{
    for (uint32_t at = (uint32_t)data & ~(LINE - 1u); at < (uint32_t)data + bytes; at += LINE)
        __asm__ volatile("mcr p15, 0, %0, c7, c6, 1" ::"r"(at) : "memory");
}

static void clean(const void *data, uint32_t bytes)
{
    for (uint32_t at = (uint32_t)data & ~(LINE - 1u); at < (uint32_t)data + bytes; at += LINE)
        __asm__ volatile("mcr p15, 0, %0, c7, c10, 1" ::"r"(at) : "memory");
    __asm__ volatile("mcr p15, 0, %0, c7, c10, 4" ::"r"(0) : "memory");
}

static uint8_t *packet_at(uint32_t turn)
{
    return (uint8_t *)(((uint32_t)packet_block + LINE - 1) & ~(LINE - 1u)) + turn * PACKET_ROOM;
}

/* At high speed the endpoint is served each eighth microframe, always the even
 * or always the odd ones; at full speed each frame, by turns. own_function_tick
 * tries the other when nothing comes. */
static void arm(void)
{
    armed ^= 1;
    REGISTER(DOEPDMA) = (uint32_t)packet_at(armed) & 0x7fffffff;
    REGISTER(DOEPTSIZ) = 1u << 19 | packet_bytes;
    REGISTER(DOEPCTL) |= ENABLE | CLEAR_NAK | parity;
}

static int comes(uint32_t offset, uint32_t bit)
{
    uint32_t i = 0;
    while (!(REGISTER(offset) & bit) && ++i < PATIENCE)
        ;
    return i < PATIENCE;
}

/* The controller lets an OUT endpoint go only while all of them refuse what
 * comes; without that it stays as it was. */
static void disarm(void)
{
    if (!(REGISTER(DOEPCTL) & ENABLE))
        return;
    if (!(REGISTER(GINTSTS) & OUT_NAK_EFFECTIVE)) {
        REGISTER(DCTL) |= SET_OUT_NAK;
        comes(GINTSTS, OUT_NAK_EFFECTIVE);
    }
    REGISTER(DOEPCTL) |= DISABLE | SET_NAK;
    comes(DOEPINT, DISABLED);
    REGISTER(DOEPINT) = DISABLED;
    REGISTER(DCTL) |= CLEAR_OUT_NAK;
}

/* Nothing came: the computer sends in the other microframes. */
static void turn_around(void)
{
    disarm();
    if ((REGISTER(DOEPCTL) & ENABLE) || (REGISTER(DOEPINT) & DONE))
        return;
    parity ^= EVEN_FRAME | ODD_FRAME;
    sound_report.restarts++;
    arm();
}

/* A packet that finds no room in the ring is dropped whole. While the output
 * has not begun, which takes it up to half a second after a song of the iPod,
 * the oldest frames make room: the song then starts late but has no hole. */
static void take_packet(uint32_t bytes)
{
    const struct rv_usb_function *f = function;
    struct rv_pcm_ring *ring = f ? f->iso_ring : NULL;
    const uint32_t *frames = (const uint32_t *)packet_at(armed);
    if (!ring || bytes > packet_bytes)
        return;
    invalidate(frames, bytes);
    sound_report.packets++;
    sound_report.frames += bytes / 4;
    if (rv_pcm_ring_level(ring) + bytes / 4 > ring->size) {
        if (!own_sound_waits()) {
            sound_report.dropped++;
            return;
        }
        ring->tail = ring->head + bytes / 4 - ring->size;
    }
    rv_pcm_ring_write(ring, frames, bytes / 4);
}

static void (*volatile apples_handler)(void);

static void next_packet(void)
{
    packets_seen++;
    take_packet(packet_bytes - (REGISTER(DOEPTSIZ) & 0x7ffff));
    if (!high_speed)
        parity ^= EVEN_FRAME | ODD_FRAME;
    arm();
}

static volatile uint8_t under_way; /* a message or a block of sound is */

static void on_interrupt(void)
{
    uint32_t sent = under_way && (REGISTER(DAINT) & IN_PENDING);
    if (streaming && (REGISTER(DAINT) & OUT_2_PENDING)) {
        uint32_t status = REGISTER(DOEPINT);
        REGISTER(DOEPINT) = status;
        if (status & DONE)
            next_packet();
    }
    if (apples_handler)
        apples_handler();
    /* Apple's clears the mark of a packet that came while it ran. */
    if (streaming && !((REGISTER(DOEPCTL) & ENABLE) | (REGISTER(DOEPINT) & DONE)))
        next_packet();
    if (sent)
        Semaphore_PostFromInterrupt(work);
}

static void (**interrupt_entry(void))(void)
{
    uint8_t *controller = InterruptController_Get();
    return (void (**)(void))(controller + InterruptController_handlers) + USB_Interrupt;
}

/* Apple's driver enters its handler whenever it starts the controller, which
 * comes before the computer configures the iPod. */
static void go_before_apples_handler(void)
{
    void (**entry)(void) = interrupt_entry();
    uint32_t lock = rv_irq_save();
    if (*entry != on_interrupt) {
        apples_handler = *entry;
        *entry = on_interrupt;
    }
    rv_irq_restore(lock);
}

static void leave_apples_handler(void)
{
    void (**entry)(void) = interrupt_entry();
    uint32_t lock = rv_irq_save();
    if (*entry == on_interrupt)
        *entry = apples_handler;
    rv_irq_restore(lock);
}

void own_function_tick(void)
{
    uint32_t lock = rv_irq_save();
    if (streaming && !(REGISTER(DOEPINT) & DONE)) {
        if (packets_seen != packets_before) {
            packets_before = packets_seen;
            idle_ticks = 0;
        } else if (++idle_ticks >= STALL_TICKS) {
            idle_ticks = 0;
            turn_around();
        }
    }
    rv_irq_restore(lock);
    for (uint32_t i = 0; work && i < endpoint_count; i++)
        if (endpoints[i].head) {
            Semaphore_Post(work); /* should an interrupt ever have been missed */
            break;
        }
}

/* The start of a song is not to be lost while the right microframes are looked
 * for, so the worker does that at a faster pace than the tick. */
static void listen_for_the_first(void)
{
    while (listening && streaming) {
        Scheduler_YieldOrDelay(LISTEN_MS);
        uint32_t lock = rv_irq_save();
        if (packets_seen != packets_before || !--listening || !streaming)
            listening = 0;
        else if (!(REGISTER(DOEPINT) & DONE))
            turn_around();
        rv_irq_restore(lock);
    }
}

/* The messages */

static void finish(struct endpoint *e, int result, uint32_t actual)
{
    uint32_t lock = rv_irq_save();
    struct rv_usb_transfer *t = e->head;
    void (*done)(struct rv_usb_transfer *) = NULL;
    if (t) {
        e->head = t->link;
        if (!e->head)
            e->tail = NULL;
        done = t->done;
        t->result = (int16_t)result;
        t->actual = (uint16_t)actual;
        t->busy = 0; /* from here on it may be gone */
    }
    e->slot = -1;
    rv_irq_restore(lock);
    if (done && enter()) {
        done(t);
        leave();
    }
}

static int slot_busy(int slot)
{
    return USBEndpointSlots[slot * USBEndpointSlot_size + USBEndpointSlot_busy];
}

/* The configuration has ended. A transfer the controller still holds waits for
 * Apple's code to abort it. */
static void end_all(void)
{
    for (uint32_t i = 0; i < endpoint_count; i++) {
        struct endpoint *e = endpoints + i;
        while (e->head || e->slot >= 0) {
            if (configured && e->slot >= 0 && e->generation == generation && slot_busy(e->slot))
                break;
            finish(e, RV_NOT_BOUND, 0);
        }
    }
}

/* 1 when there may be more to do right away. */
static int move_on(struct endpoint *e)
{
    struct rv_usb_transfer *t = e->head;
    uint32_t rest = 0, slot = 0;
    if (!t)
        return 0;
    if (e->slot < 0) {
        uint32_t now = generation;
        clean(t->data, t->bytes);
        under_way = 1;
        if (USB_SubmitTransfer(device, e->address, t->data, t->bytes, &slot, 1) < 0) {
            finish(e, RV_CONFLICT, 0);
            return 1;
        }
        e->generation = now;
        e->slot = (int)slot;
        return 0;
    } else if (e->generation != generation) {
        finish(e, RV_NOT_BOUND, 0);
    } else if (!slot_busy(e->slot)) {
        int status = USB_WaitTransfer(device, (uint32_t)e->slot, &rest);
        finish(e, status < 0 ? RV_CONFLICT : RV_OK, t->bytes > rest ? t->bytes - rest : 0);
    } else {
        return 0;
    }
    return 1;
}

static int worker(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    while (!leaving) {
        Semaphore_Wait(work);
        if (!configured || !function) {
            end_all();
            continue;
        }
        listen_for_the_first();
        int more;
        do {
            more = 0;
            for (uint32_t i = 0; i < endpoint_count; i++)
                more |= move_on(endpoints + i);
        } while (more && configured && function);
        uint8_t left = 0;
        for (uint32_t i = 0; i < endpoint_count; i++)
            left |= endpoints[i].slot >= 0;
        under_way = left;
        /* One that ended before `under_way` was set anew had no interrupt left. */
        for (uint32_t i = 0; left && i < endpoint_count; i++)
            if (endpoints[i].slot >= 0 && !slot_busy(endpoints[i].slot)) {
                Semaphore_Post(work);
                break;
            }
    }
    working = 0;
    return 0;
}

int own_submit(struct rv_usb_transfer *t)
{
    struct endpoint *e = endpoint_of(t->endpoint);
    if (!e || !(e->address & 0x80))
        return RV_BAD_ARGUMENT;
    uint32_t lock = rv_irq_save();
    int result = !configured || !work ? RV_NOT_BOUND : t->busy ? RV_CONFLICT : RV_OK;
    if (result == RV_OK) {
        t->busy = 1;
        t->link = NULL;
        if (e->tail)
            e->tail->link = t;
        else
            e->head = t;
        e->tail = t;
    }
    rv_irq_restore(lock);
    if (result == RV_OK)
        Semaphore_Post(work);
    return result;
}

/* What Apple's device loop has in its slots: an object for each interface */

static struct interface {
    const void *const *methods;
    uint8_t alternate, number; /* `alternate` where USBInterface_alternate says */
} objects[INTERFACES];

static int none(void)
{
    return 0;
}

/* The loop asks each interface for its descriptors, once for their length and
 * once for the bytes. They all come from the first, in one piece. */
static const uint8_t *describe(const struct interface *i, uint32_t *length, int high)
{
    static uint8_t set[RV_USB_DESCRIPTOR_BYTES];
    const struct rv_usb_function *f = enter();
    *length = 0;
    if (!f)
        return set;
    if (!i->number) {
        *length = f->descriptor_bytes;
        memcpy(set, f->descriptors, f->descriptor_bytes);
        for (uint8_t *d = set; d < set + f->descriptor_bytes; d += d[0])
            if (d[1] == 4) /* the loop has room for one string of ours */
                d[8] = d[8] == RV_USB_STRING_FIRST ? INTERFACE_STRING : 0;
            else if (d[1] == 5 && !high)
                slow_down(d);
    }
    leave();
    return set;
}

/* A report map and the like, which these have not got. */
static const void *describe_class(const struct interface *i, uint32_t type, uint32_t *length)
{
    (void)type;
    *length = 0;
    return i;
}

static int activate(struct interface *i, int high)
{
    i->alternate = 0;
    if (i->number)
        return 1;
    high_speed = high != 0;
    for (uint32_t n = 0; n < endpoint_count; n++) {
        const struct endpoint *e = endpoints + n;
        /* Apple's handling of incomplete isochronous packets stays off, since
         * they are taken here: that is what 4 says. */
        USB_ConfigureEndpoint(device, e->address, e->type,
                              !high && e->type == BULK ? 64 : e->packet, 1,
                              e->type == ISO ? 4 : 0);
        USB_EnableEndpoint(device, e->address);
    }
    go_before_apples_handler();
    configured = 1;
    event(RV_USB_FUNCTION_ACTIVE, high_speed);
    return 1;
}

static void deactivate(const struct interface *i)
{
    if (i->number)
        return;
    uint32_t lock = rv_irq_save();
    streaming = 0;
    generation++;
    rv_irq_restore(lock);
    if (configured)
        for (uint32_t n = 0; n < endpoint_count; n++)
            USB_ReleaseEndpoint(device, endpoints[n].address);
    configured = 0;
    Semaphore_Post(work);
    event(RV_USB_FUNCTION_INACTIVE, 0);
}

/* Class requests: what the computer reads ... */
static uint8_t *read_request(const struct interface *i, const struct rv_usb_setup *setup,
                             uint32_t *length)
{
    uint8_t *out = RV_FIELD(device, USBDevice_descriptor_buffer, uint8_t *);
    int32_t bytes = configured && out ? control(setup, out) : -1;
    (void)i;
    if (bytes <= 0)
        return NULL;
    if ((uint32_t)bytes < *length)
        *length = (uint32_t)bytes;
    return out;
}

/* ... and what it sends along with one. */
static uint8_t *write_buffer(const struct interface *i, const struct rv_usb_setup *setup)
{
    (void)i;
    if (!function || !setup->length || setup->length > RV_USB_CONTROL_OUT_BYTES)
        return NULL;
    return RV_FIELD(device, USBDevice_ep0_buffer, uint8_t *);
}

static int written(const struct interface *i, const struct rv_usb_setup *setup, uint32_t bytes)
{
    uint8_t *data = write_buffer(i, setup);
    return data && bytes == setup->length && control(setup, data) >= 0 ? 0 : -1;
}

static void set_interface(struct interface *i, uint32_t alternate)
{
    uint32_t lock = rv_irq_save();
    i->alternate = (uint8_t)alternate;
    if (i->number == stream) {
        int on = stream_alternates >> alternate & 1;
        if (on && !streaming) {
            invalidate(packet_at(0), 2 * PACKET_ROOM);
            packets_before = packets_seen;
            idle_ticks = 0;
            streaming = 1; /* `parity` is the last that was right: the same port, the same microframes */
            listening = LISTEN_TURNS;
            arm();
        } else if (!on && streaming) {
            streaming = 0;
            disarm();
        }
    }
    rv_irq_restore(lock);
    if (listening && work)
        Semaphore_Post(work);
    event(RV_USB_FUNCTION_ALTERNATE, i->number | alternate << 8);
}

/* SET_INTERFACE, and class requests without a data stage. */
static int request_alone(struct interface *i, const struct rv_usb_setup *setup)
{
    if (!configured || !function)
        return 0;
    if (setup->type & 0x60)
        return control(setup, NULL) >= 0;
    if (setup->request != 11 || setup->value > last_alternate[i->number])
        return 0;
    set_interface(i, setup->value);
    return 1;
}

static const void *methods[METHODS];

static void fill_methods(void)
{
    for (uint32_t i = 0; i < METHODS; i++)
        methods[i] = (const void *)none;
    methods[USBInterface_describe_method / 4] = (const void *)describe;
    methods[USBInterface_describe_class_method / 4] = (const void *)describe_class;
    methods[USBInterface_activate_method / 4] = (const void *)activate;
    methods[USBInterface_deactivate_method / 4] = (const void *)deactivate;
    methods[USBInterface_control_read_method / 4] = (const void *)read_request;
    methods[USBInterface_no_data_request_method / 4] = (const void *)request_alone;
    methods[USBInterface_write_buffer_method / 4] = (const void *)write_buffer;
    methods[USBInterface_control_write_method / 4] = (const void *)written;
    for (uint32_t i = 0; i < INTERFACES; i++)
        objects[i] = (struct interface){methods, 0, (uint8_t)i};
}
_Static_assert(offsetof(struct interface, alternate) == USBInterface_alternate,
               "the loop reads it there");

/* Lending */

/* What the loop finds in our round, and Apple's own things while it does. */
static struct {
    const void *slots[INTERFACES];
    const char *string, *product;
    uint8_t order[SLOTS], class[CLASS_BYTES], qualifier[CLASS_BYTES], swap;
} loan;

static uint8_t *accessory_order(void)
{
    return RV_FIELD(USBDeviceState, USBDeviceState_orders + 4, uint8_t *);
}

/* 0 when Apple's things are not as this file knows them. */
static int prepare(void)
{
    static const uint8_t apples[SLOTS] = {1, 2, 3, NO_SLOT};
    static const uint8_t association[CLASS_BYTES] = {0xef, 2, 1};
    device = RV_FIELD(USBDeviceState, USBDeviceState_device, uint8_t *);
    if (!device || memcmp(accessory_order(), apples, SLOTS) ||
        DebugOptions[DebugOptions_usb_swap_configs])
        return 0;
    fill_methods();
    memset(&loan, 0, sizeof loan);
    for (uint8_t i = 0; i < SLOTS; i++)
        loan.order[i] = i < interfaces ? i : NO_SLOT;
    for (uint32_t i = 0; i < INTERFACES; i++)
        loan.slots[i] = &objects[i];
    loan.string = function->string_count ? function->strings[0] : "";
    loan.product = function->product ? function->product
                                     : RV_FIELD(device, USBDevice_product_string, const char *);
    if (has_association) {
        memcpy(loan.class, association, CLASS_BYTES);
        memcpy(loan.qualifier, association, CLASS_BYTES);
    }
    loan.swap = 1;
    return 1;
}

static void exchange(void *apples, void *ours, uint32_t bytes)
{
    uint8_t *a = apples, *b = ours;
    while (bytes--) {
        uint8_t was = *a;
        *a++ = *b;
        *b++ = was;
    }
}

int own_function_loop_runs(void)
{
    return *interrupt_entry() != NULL; /* the loop comes and goes with Apple's handler */
}

void own_function_change(void)
{
    if (lent == wanted)
        return;
    uint32_t lock = rv_irq_save();
    exchange(device + USBDevice_interfaces, loan.slots, sizeof loan.slots);
    exchange(device + USBDevice_interface_string, &loan.string, sizeof loan.string);
    exchange(device + USBDevice_product_string, &loan.product, sizeof loan.product);
    exchange(accessory_order(), loan.order, sizeof loan.order);
    exchange(USB_DeviceDescriptor + DESCRIPTOR_CLASS, loan.class, CLASS_BYTES);
    exchange(USB_DeviceQualifierDescriptor + DESCRIPTOR_CLASS, loan.qualifier, CLASS_BYTES);
    exchange(DebugOptions + DebugOptions_usb_swap_configs, &loan.swap, 1);
    lent = wanted;
    rv_irq_restore(lock);
}

/* Connecting */

void own_function_disconnect(void)
{
    uint32_t lock = rv_irq_save();
    wanted = 0;
    if (streaming)
        disarm();
    streaming = 0;
    rv_irq_restore(lock);
    leave_apples_handler();
}

int own_function_connect(void)
{
    if (!function)
        return RV_NOT_FOUND;
    if (wanted || lent)
        return RV_CONFLICT;
    if (!work && !(work = Semaphore_Create()))
        return RV_NO_MEMORY;
    if (!working) {
        working = 1;
        if (!Process_SpawnLevel("Wireless", worker, WORKER_STACK, WORKER_LEVEL)) {
            working = 0;
            return RV_NO_MEMORY;
        }
    }
    if (!prepare())
        return RV_CONFLICT;
    wanted = 1;
    if (own_restart())
        return RV_OK;
    wanted = 0;
    return RV_CONFLICT;
}

int own_open(const struct rv_usb_function *f)
{
    if (function || wanted || lent)
        return RV_CONFLICT;
    if (!read_descriptors(f))
        return RV_BAD_ARGUMENT;
    function = f;
    return RV_OK;
}

void own_close(void)
{
    if (!function)
        return;
    own_let_go();
    function = NULL;
    while (callers)
        Scheduler_YieldOrDelay(1);
    for (int queued = work != NULL; queued;) { /* the worker ends them */
        Semaphore_Post(work);
        Scheduler_YieldOrDelay(1);
        queued = 0;
        for (uint32_t i = 0; i < endpoint_count; i++)
            queued |= endpoints[i].head || endpoints[i].slot >= 0;
    }
}

/* Nothing of the module may run any more when this returns. Apple's loop has
 * its own things back by now. */
void own_function_unload(void)
{
    leaving = 1;
    for (int ms = 0; working && ms < UNLOAD_MS; ms += 10) {
        Semaphore_Post(work);
        Scheduler_YieldOrDelay(10);
    }
}

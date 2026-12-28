/*
 * S5L8702 USB: the Synopsys DesignWare OTG controller at 0x38400000 as a
 * device, its PHY at 0x3C400000, and the way a cable makes itself known: the
 * power chip's interrupt on GPIO 0x7b, through the external interrupt
 * controller at 0x39A00000.
 *
 * Copyright (c) 2026 iPod Smart System contributors
 *
 * This work is licensed under the terms of the GNU GPL, version 2 or later.
 * See the COPYING file in the top-level directory.
 *
 * What a host does arrives over a character device, a transfer at a time; this
 * file cuts it into the packets the controller sees. Only what a device in
 * DMA mode needs is here. A frame in either direction is
 *
 *     kind, endpoint or status, two zero bytes, tag (32 bits), length (32
 *     bits), and that many bytes
 *
 * from the host   'V' the cable: 1 in, 0 out     'R' bus reset: 0 high, 1 full speed
 *                 'C' a control transfer: the setup packet, then its data
 *                 'I' an IN transfer: its length as 32 bits
 *                 'O' an OUT transfer            'Z' one isochronous OUT packet
 *                 'U' gives the transfer `tag` up
 * to the host     'E' the iPod came to the bus (1) or left it (0)
 *                 'D' the transfer `tag` is done: 0, 1 for a stall, 2 for a
 *                     reset or one that was given up; then its IN data
 */

#include "qemu/osdep.h"
#include "qemu/log.h"
#include "qemu/timer.h"
#include "qapi/error.h"
#include "chardev/char-fe.h"
#include "exec/address-spaces.h"
#include "hw/core/cpu.h"
#include "hw/irq.h"
#include "sysemu/dma.h"
#include "hw/arm/ipod_classic/ipod_classic_usb.h"

#define USB_BASE     0x38400000
#define USB_PHY_BASE 0x3C400000
#define EXTERNAL_INTERRUPTS_BASE 0x39A00000

enum {
    GOTGCTL = 0x000, GOTGINT = 0x004, GAHBCFG = 0x008, GRSTCTL = 0x010,
    GINTSTS = 0x014, GINTMSK = 0x018, GSNPSID = 0x040, GHWCFG1 = 0x044,
    GHWCFG2 = 0x048, GHWCFG3 = 0x04c, GHWCFG4 = 0x050, HPRT = 0x440,
    DCFG = 0x800, DCTL = 0x804, DSTS = 0x808, DIEPMSK = 0x810,
    DOEPMSK = 0x814, DAINT = 0x818, DAINTMSK = 0x81c,
    IN_REGISTERS = 0x900, OUT_REGISTERS = 0xb00, REGISTERS_END = 0xd00,
    PHY_SESSION = 0x28,

    /* A word for each group of 32 GPIOs; the power chip is bit 3 of group 3. */
    EXT_PENDING = 0xa0 + 4 * 3, EXT_ENABLED = 0xc0 + 4 * 3, EXT_POWER = 1 << 3,
    CABLE_IN = 0x10, CABLE_OUT = 0x20, /* in the power chip's register INT2 */
};

#define GINT_GLOBAL_IN_NAK  (1u << 6)
#define GINT_GLOBAL_OUT_NAK (1u << 7)
#define GINT_SUSPEND        (1u << 11)
#define GINT_RESET          (1u << 12)
#define GINT_ENUMERATED     (1u << 13)
#define GINT_IN             (1u << 18)
#define GINT_OUT            (1u << 19)
#define GINT_WRITE_CLEARS   0xf030bc0au

#define DCTL_DISCONNECT     (1u << 1)
#define DCTL_SET_OUT_NAK    (1u << 9)
#define DCTL_CLEAR_OUT_NAK  (1u << 10)

#define CTL_NAK_STATUS      (1u << 17)
#define CTL_STALL           (1u << 21)
#define CTL_ODD_STATUS      (1u << 16) /* the microframes an isochronous one hears */
#define CTL_CLEAR_NAK       (1u << 26)
#define CTL_SET_EVEN        (1u << 28)
#define CTL_SET_ODD         (1u << 29)
#define CTL_SET_NAK         (1u << 27)
#define CTL_DISABLE         (1u << 30)
#define CTL_ENABLE          (1u << 31)
#define CTL_COMMANDS        (0xffu << 24)

#define INT_DONE            (1u << 0)
#define INT_DISABLED        (1u << 1)
#define INT_SETUP           (1u << 3)
#define INT_NAK             (1u << 6)

#define TSIZ_BYTES          0x7ffffu
#define TSIZ_PACKET         (1u << 19)
#define TSIZ_PACKETS        (0x3ffu << 19)
#define TSIZ_SETUP          (1u << 29)
#define TSIZ_SETUPS         (3u << 29)

#define ENDPOINTS           7
#define STEP_NS             15000   /* between two packets */
#define CONTROL_NS          150000  /* between two control transfers ... */
#define CONTROL_MOST_NS     4000000 /* ... for a processor that is behind */
#define LOOK_NS             40000
#define FRAME_NS            1000000 /* an isochronous one comes in each */
#define ISO_WAITING         64      /* the host program is no clock */

typedef struct Endpoint {
    uint32_t ctl, ints, tsiz, dma;
} Endpoint;

typedef struct Transfer {
    struct Transfer *next;
    char kind;
    uint8_t endpoint;
    uint32_t tag;
    enum { SETUP, DATA, STATUS } stage;
    uint8_t setup[8];
    uint32_t wanted, moved;
    uint8_t *data;
} Transfer;

typedef struct UsbState {
    MemoryRegion io, phy_io, external_io;
    CharBackend host;
    qemu_irq irq, external_irq;
    QEMUTimer *step;

    uint32_t regs[0x1000 / 4], phy[0x1000 / 4], external[0x1000 / 4];
    uint8_t cable_change; /* until the firmware reads it from the power chip */
    Endpoint in[ENDPOINTS], out[ENDPOINTS];
    uint32_t gintsts;
    bool cable, connected, trace;
    uint32_t speed;

    Transfer *transfers;
    int64_t next_frame, next_control, wake;
    bool out_nak;      /* no endpoint takes anything from the host */
    uint32_t host_odd; /* the microframes in which it sends the sound */
    uint8_t head[12];
    uint32_t head_used, body_used, body_bytes;
    uint8_t *body;
} UsbState;

static UsbState *the_port;

bool ipod_classic_usb_cable(void)
{
    return the_port && the_port->cable;
}

/* The external interrupts. The firmware masks one in its handler and lets it
 * through again once the power chip has been asked. */

static uint32_t external_pending(UsbState *s, hwaddr offset)
{
    return s->external[offset / 4] |
           (offset == EXT_PENDING && s->cable_change ? EXT_POWER : 0);
}

static void update_external(UsbState *s)
{
    qemu_set_irq(s->external_irq, (external_pending(s, EXT_PENDING) &
                                   s->external[EXT_ENABLED / 4]) != 0);
}

uint8_t ipod_classic_usb_take_change(void)
{
    uint8_t change = the_port ? the_port->cable_change : 0;

    if (change) {
        the_port->cable_change = 0;
        update_external(the_port);
    }
    return change;
}

static uint64_t external_read(void *opaque, hwaddr offset, unsigned size)
{
    return external_pending(opaque, offset & 0xffc);
}

static void external_write(void *opaque, hwaddr offset, uint64_t value, unsigned size)
{
    UsbState *s = opaque;

    offset &= 0xffc;
    if (offset >= 0xa0 && offset < 0xc0) {
        s->external[offset / 4] &= ~value;
    } else {
        s->external[offset / 4] = value;
    }
    update_external(s);
}

static const MemoryRegionOps external_ops = {
    .read = external_read,
    .write = external_write,
    .endianness = DEVICE_NATIVE_ENDIAN,
    .impl.min_access_size = 4,
    .impl.max_access_size = 4,
};

/* The host */

static void tell(UsbState *s, char kind, uint8_t status, uint32_t tag,
                 const uint8_t *data, uint32_t bytes)
{
    uint8_t head[12] = { kind, status };

    stl_le_p(head + 4, tag);
    stl_le_p(head + 8, bytes);
    qemu_chr_fe_write_all(&s->host, head, sizeof(head));
    if (bytes) {
        qemu_chr_fe_write_all(&s->host, data, bytes);
    }
}

static void end(UsbState *s, Transfer *t, uint8_t status)
{
    Transfer **at = &s->transfers;

    while (*at != t) {
        at = &(*at)->next;
    }
    *at = t->next;
    if (t->kind != 'Z') {
        bool reads = t->kind == 'I' || (t->kind == 'C' && (t->setup[0] & 0x80));
        tell(s, 'D', status, t->tag, t->data, reads && !status ? t->moved : 0);
    }
    g_free(t->data);
    g_free(t);
}

static void end_all(UsbState *s)
{
    while (s->transfers) {
        end(s, s->transfers, 2);
    }
}

/* Interrupts */

static uint32_t pending_endpoints(UsbState *s)
{
    uint32_t bits = 0;

    for (int i = 0; i < ENDPOINTS; i++) {
        if (s->in[i].ints & s->regs[DIEPMSK / 4]) {
            bits |= 1u << i;
        }
        if (s->out[i].ints & s->regs[DOEPMSK / 4]) {
            bits |= 1u << (16 + i);
        }
    }
    return bits;
}

static uint32_t interrupts(UsbState *s)
{
    uint32_t bits = pending_endpoints(s) & s->regs[DAINTMSK / 4];

    return s->gintsts | (bits & 0xffff ? GINT_IN : 0) | (bits >> 16 ? GINT_OUT : 0) |
           (s->out_nak ? GINT_GLOBAL_OUT_NAK : 0);
}

static void update(UsbState *s)
{
    qemu_set_irq(s->irq, (s->regs[GAHBCFG / 4] & 1) &&
                         (interrupts(s) & s->regs[GINTMSK / 4]));
}

static void soon(UsbState *s)
{
    if (s->transfers && !timer_pending(s->step)) {
        timer_mod(s->step, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + STEP_NS);
    }
}

/* Packets */

static bool ready(const Endpoint *e)
{
    return (e->ctl & CTL_ENABLE) && !(e->ctl & CTL_NAK_STATUS);
}

static uint32_t packet_size(UsbState *s, const Endpoint *e, int number)
{
    return number ? e->ctl & 0x7ff : 64;
}

/* One packet out of or into the iPod's memory; the endpoint is done with its
 * transfer when it is short or the last. */
static uint32_t move(UsbState *s, Endpoint *e, int number, bool to_host,
                     uint8_t *data, uint32_t room)
{
    uint32_t left = e->tsiz & TSIZ_BYTES, packet = packet_size(s, e, number);
    uint32_t bytes = MIN(MIN(left, packet), room);

    if (bytes && to_host) {
        dma_memory_read(&address_space_memory, e->dma, data, bytes,
                        MEMTXATTRS_UNSPECIFIED);
    } else if (bytes) {
        dma_memory_write(&address_space_memory, e->dma, data, bytes,
                         MEMTXATTRS_UNSPECIFIED);
    }
    e->dma += bytes;
    e->tsiz -= bytes;
    if (e->tsiz & TSIZ_PACKETS) {
        e->tsiz -= TSIZ_PACKET;
    }
    if (!(e->tsiz & TSIZ_PACKETS) || bytes < packet) {
        e->ctl &= ~CTL_ENABLE;
        e->ints |= INT_DONE;
        if (!number) {
            e->ctl |= CTL_NAK_STATUS;
        }
    }
    return bytes;
}

static bool run_control(UsbState *s, Transfer *t)
{
    Endpoint *in = &s->in[0], *out = &s->out[0];
    bool reads = t->setup[0] & 0x80;
    uint32_t length = lduw_le_p(t->setup + 6), bytes;

    if (t->stage == SETUP) {
        int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
        /* Apple's driver has to be through with the last transfer: it loses a
         * setup packet that comes while it still is. A real processor is by the
         * time a host sends the next; this one may not have run since. */
        if (now < s->next_control) {
            s->wake = MIN(s->wake, s->next_control);
            return false;
        }
        if (!first_cpu->halted && now < s->next_control + CONTROL_MOST_NS) {
            s->wake = MIN(s->wake, now + LOOK_NS);
            return false;
        }
        if (!(out->ctl & CTL_ENABLE) || (out->tsiz & TSIZ_BYTES) < 8 ||
            (out->ints & INT_SETUP)) {
            return false;
        }
        in->ctl = (in->ctl & ~CTL_STALL) | CTL_NAK_STATUS;
        out->ctl = (out->ctl & ~CTL_STALL) | CTL_NAK_STATUS;
        dma_memory_write(&address_space_memory, out->dma, t->setup, 8,
                         MEMTXATTRS_UNSPECIFIED);
        out->dma += 8;
        out->tsiz -= 8;
        if (out->tsiz & TSIZ_SETUPS) {
            out->tsiz -= TSIZ_SETUP;
        }
        out->ints |= INT_SETUP;
        t->stage = length ? DATA : STATUS;
        return true;
    }
    s->next_control = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + CONTROL_NS;
    if ((in->ctl | out->ctl) & CTL_STALL) {
        end(s, t, 1);
        return true;
    }
    if (t->stage == DATA && reads) {
        if (!ready(in)) {
            return false;
        }
        bytes = move(s, in, 0, true, t->data + t->moved, length - t->moved);
        t->moved += bytes;
        if (bytes < 64 || t->moved == length) {
            t->stage = STATUS;
        }
        return true;
    }
    if (t->stage == DATA) {
        if (!ready(out) || (out->ints & INT_DONE)) {
            return false;
        }
        t->moved += move(s, out, 0, false, t->data + t->moved,
                         MIN(64, length - t->moved));
        if (t->moved == length) {
            t->stage = STATUS;
        }
        return true;
    }
    /* The empty packet the other way. */
    if (!ready(reads ? out : in) || (reads && (out->ints & INT_DONE))) {
        return false;
    }
    move(s, reads ? out : in, 0, !reads, NULL, 0);
    end(s, t, 0);
    return true;
}

static bool run_data(UsbState *s, Transfer *t)
{
    bool to_host = t->kind == 'I';
    Endpoint *e = to_host ? &s->in[t->endpoint] : &s->out[t->endpoint];
    uint32_t bytes;

    if (e->ctl & CTL_STALL) {
        end(s, t, 1);
        return true;
    }
    if (t->kind == 'Z') {
        int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
        if (now < s->next_frame) {
            s->wake = MIN(s->wake, s->next_frame);
            return false;
        }
        /* A host sends in one of the eight microframes, always the same. An
         * endpoint that listens in the others hears nothing. */
        if (s->speed == 0 && (e->ctl & CTL_ENABLE) &&
            !(e->ctl & CTL_ODD_STATUS) == !!s->host_odd) {
            s->next_frame = MAX(s->next_frame + FRAME_NS, now - 20 * FRAME_NS);
            t->moved = t->wanted;
            end(s, t, 0);
            return true;
        }
        /* A bus would not wait for the iPod, but this machine's processor
         * now and then stands still for longer than a frame. */
        if (!ready(e) || (e->ints & INT_DONE)) {
            return false;
        }
        s->next_frame = MAX(s->next_frame + FRAME_NS, now - 20 * FRAME_NS);
    } else if (!ready(e) || (e->ints & INT_DONE)) {
        return false;
    }
    bytes = move(s, e, t->endpoint, to_host, t->data + t->moved,
                 t->wanted - t->moved);
    t->moved += bytes;
    if (t->moved == t->wanted || bytes < packet_size(s, e, t->endpoint)) {
        end(s, t, 0);
    }
    return true;
}

static void on_step(void *opaque)
{
    UsbState *s = opaque;
    uint32_t seen = 0;
    bool moved = false;
    Transfer *t = s->transfers, *next;

    s->wake = INT64_MAX;
    /* The first transfer of each endpoint, in either direction. */
    for (; t && s->connected; t = next) {
        uint32_t bit = 1u << (t->endpoint + (t->kind == 'I' ? 16 : 0));
        next = t->next;
        if (seen & bit) {
            continue;
        }
        seen |= bit;
        moved |= t->kind == 'C' ? run_control(s, t) : run_data(s, t);
    }
    update(s);
    if (moved) {
        soon(s);
    } else if (s->wake != INT64_MAX && !timer_pending(s->step)) {
        timer_mod(s->step, s->wake);
    }
}

/* The controller */

static void set_connected(UsbState *s)
{
    bool now = s->cable && !(s->regs[DCTL / 4] & DCTL_DISCONNECT) &&
               (s->regs[GAHBCFG / 4] & 1);

    if (now == s->connected) {
        return;
    }
    s->connected = now;
    if (s->trace) {
        fprintf(stderr, "USB: the iPod %s the bus\n", now ? "came to" : "left");
    }
    if (!now) {
        end_all(s);
    }
    tell(s, 'E', now, 0, NULL, 0);
}

static void reset_core(UsbState *s)
{
    memset(s->in, 0, sizeof(s->in));
    memset(s->out, 0, sizeof(s->out));
    s->gintsts = 0;
    s->regs[GAHBCFG / 4] = 0;
    s->regs[GINTMSK / 4] = 0;
    s->regs[DCTL / 4] = DCTL_DISCONNECT;
    s->regs[DCFG / 4] = 0;
}

static void bus_reset(UsbState *s, uint32_t speed)
{
    end_all(s);
    s->speed = speed;
    s->regs[DCFG / 4] &= ~(0x7fu << 4);
    /* What the endpoints had to report stays until it is read. */
    for (int i = 0; i < ENDPOINTS; i++) {
        s->in[i].ctl = (s->in[i].ctl & ~CTL_ENABLE) | CTL_NAK_STATUS;
        if (i) {
            s->out[i].ctl = (s->out[i].ctl & ~CTL_ENABLE) | CTL_NAK_STATUS;
        }
    }
    s->gintsts |= GINT_RESET | GINT_ENUMERATED;
    update(s);
}

static void write_endpoint(UsbState *s, Endpoint *e, unsigned reg, uint32_t value)
{
    switch (reg) {
    case 0x00:
        e->ctl = (value & ~CTL_COMMANDS & ~CTL_NAK_STATUS & ~CTL_ODD_STATUS) |
                 (e->ctl & (CTL_NAK_STATUS | CTL_ENABLE | CTL_ODD_STATUS));
        if (value & CTL_CLEAR_NAK) {
            e->ctl &= ~CTL_NAK_STATUS;
        }
        if (value & CTL_SET_NAK) {
            e->ctl |= CTL_NAK_STATUS;
            e->ints |= INT_NAK;
        }
        if (value & (CTL_SET_EVEN | CTL_SET_ODD)) {
            e->ctl = (e->ctl & ~CTL_ODD_STATUS) |
                     (value & CTL_SET_ODD ? CTL_ODD_STATUS : 0);
        }
        /* The chip in an iPod lets an OUT endpoint go only while all of them
         * refuse; seen on one. */
        if ((value & CTL_DISABLE) && (e->ctl & CTL_ENABLE) &&
            (s->out_nak || (e >= s->in && e < s->in + ENDPOINTS))) {
            e->ctl &= ~CTL_ENABLE;
            e->ints |= INT_DISABLED;
        } else if (value & CTL_ENABLE) {
            e->ctl |= CTL_ENABLE;
        }
        break;
    case 0x08:
        e->ints &= ~value;
        break;
    case 0x10:
        e->tsiz = value;
        break;
    case 0x14:
        e->dma = value;
        break;
    }
    update(s);
    soon(s);
}

static uint32_t read_endpoint(const Endpoint *e, unsigned reg)
{
    switch (reg) {
    case 0x00:
        return e->ctl;
    case 0x08:
        return e->ints;
    case 0x10:
        return e->tsiz;
    case 0x14:
        return e->dma;
    default:
        return 0;
    }
}

static Endpoint *endpoint_at(UsbState *s, hwaddr offset)
{
    static Endpoint none;
    bool out = offset >= OUT_REGISTERS;
    unsigned number = (offset - (out ? OUT_REGISTERS : IN_REGISTERS)) >> 5;

    if (number >= ENDPOINTS) {
        memset(&none, 0, sizeof(none));
        return &none;
    }
    return out ? &s->out[number] : &s->in[number];
}

static uint64_t usb_read(void *opaque, hwaddr offset, unsigned size)
{
    UsbState *s = opaque;

    if (offset >= IN_REGISTERS && offset < REGISTERS_END) {
        return read_endpoint(endpoint_at(s, offset), offset & 0x1f);
    }
    switch (offset) {
    case GOTGCTL:
        return (1u << 16) | (s->cable ? 1u << 19 : 0);
    case GRSTCTL:
        return 1u << 31;
    case GINTSTS:
        return interrupts(s);
    case GSNPSID:
        return 0x4f54272a;
    case GHWCFG1: /* bits for each endpoint: 0 both ways, 1 in, 2 out */
        return 0x00002664;
    case GHWCFG2: /* seven endpoints, its own DMA, FIFOs of any size */
        return 0x22081850;
    case GHWCFG3: /* transfers of 19 bits, 1023 packets, 0x820 words of FIFO */
        return 0x082000e8;
    case GHWCFG4: /* a FIFO for each of three IN endpoints */
        return 0x0e000000;
    case HPRT:
        return 0;
    case DSTS:
        return (s->speed ? 3u << 1 : 0) |
               (((qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) / 125000) & 0x3fff) << 8);
    case DAINT:
        return pending_endpoints(s);
    default:
        return s->regs[(offset & 0xfff) / 4];
    }
}

static void usb_write(void *opaque, hwaddr offset, uint64_t value, unsigned size)
{
    UsbState *s = opaque;

    if (offset >= IN_REGISTERS && offset < REGISTERS_END) {
        write_endpoint(s, endpoint_at(s, offset), offset & 0x1f, value);
        return;
    }
    switch (offset) {
    case GINTSTS:
        s->gintsts &= ~(value & GINT_WRITE_CLEARS);
        break;
    case GRSTCTL:
        if (value & 1) {
            reset_core(s);
        }
        break;
    case DCTL:
        s->regs[DCTL / 4] = value & ~(0xfu << 7);
        if (value & DCTL_SET_OUT_NAK) {
            s->out_nak = true;
        }
        if (value & DCTL_CLEAR_OUT_NAK) {
            s->out_nak = false;
        }
        s->gintsts |= (value & (1u << 9) ? GINT_GLOBAL_OUT_NAK : 0) |
                      (value & (1u << 7) ? GINT_GLOBAL_IN_NAK : 0);
        s->gintsts &= ~((value & (1u << 10) ? GINT_GLOBAL_OUT_NAK : 0) |
                        (value & (1u << 8) ? GINT_GLOBAL_IN_NAK : 0));
        break;
    default:
        s->regs[(offset & 0xfff) / 4] = value;
        break;
    }
    set_connected(s);
    update(s);
}

static const MemoryRegionOps usb_ops = {
    .read = usb_read,
    .write = usb_write,
    .endianness = DEVICE_NATIVE_ENDIAN,
    .impl.min_access_size = 4,
    .impl.max_access_size = 4,
};

static uint64_t phy_read(void *opaque, hwaddr offset, unsigned size)
{
    UsbState *s = opaque;

    return offset == PHY_SESSION ? s->cable : s->phy[(offset & 0xfff) / 4];
}

static void phy_write(void *opaque, hwaddr offset, uint64_t value, unsigned size)
{
    UsbState *s = opaque;

    s->phy[(offset & 0xfff) / 4] = value;
}

static const MemoryRegionOps phy_ops = {
    .read = phy_read,
    .write = phy_write,
    .endianness = DEVICE_NATIVE_ENDIAN,
    .impl.min_access_size = 4,
    .impl.max_access_size = 4,
};

/* What the host asks */

static void add_transfer(UsbState *s, char kind, uint8_t endpoint, uint32_t tag,
                         const uint8_t *body, uint32_t bytes)
{
    Transfer *t = g_new0(Transfer, 1), **at = &s->transfers;
    int waiting = 0;

    t->kind = kind;
    t->endpoint = endpoint < ENDPOINTS ? endpoint : 0;
    t->tag = tag;
    if (kind == 'C') {
        memcpy(t->setup, body, 8);
        t->data = g_malloc0(0x10000);
        memcpy(t->data, body + 8, bytes - 8);
    } else if (kind == 'I') {
        t->wanted = ldl_le_p(body);
        t->data = g_malloc0(t->wanted + 1);
    } else {
        t->wanted = bytes;
        t->data = g_memdup2(body, bytes);
    }
    for (; *at; at = &(*at)->next) {
        waiting += (*at)->kind == 'Z';
    }
    if (kind == 'Z' && waiting >= ISO_WAITING) { /* nobody took them in time */
        g_free(t->data);
        g_free(t);
        return;
    }
    *at = t;
    if (!s->connected) {
        end(s, t, 2);
    }
    soon(s);
}

static void on_frame(UsbState *s)
{
    char kind = s->head[0];
    uint8_t endpoint = s->head[1];
    uint32_t tag = ldl_le_p(s->head + 4), bytes = s->body_bytes;

    switch (kind) {
    case 'V':
        if (s->cable != endpoint) {
            s->cable = endpoint;
            s->cable_change = endpoint ? CABLE_IN : CABLE_OUT;
            update_external(s);
            set_connected(s);
        }
        break;
    case 'R':
        if (s->connected) {
            bus_reset(s, endpoint);
        }
        break;
    case 'U':
        for (Transfer *t = s->transfers; t; t = t->next) {
            if (t->tag == tag) {
                end(s, t, 2);
                break;
            }
        }
        break;
    case 'C':
        if (bytes >= 8 && bytes < 0x10000) {
            add_transfer(s, kind, 0, tag, s->body, bytes);
        }
        break;
    case 'I':
    case 'O':
    case 'Z':
        add_transfer(s, kind, endpoint, tag, s->body, bytes);
        break;
    }
}

static int host_room(void *opaque)
{
    return 4096;
}

static void from_host(void *opaque, const uint8_t *data, int size)
{
    UsbState *s = opaque;

    while (size) {
        int part;
        if (s->head_used < sizeof(s->head)) {
            part = MIN(size, (int)(sizeof(s->head) - s->head_used));
            memcpy(s->head + s->head_used, data, part);
            s->head_used += part;
            if (s->head_used == sizeof(s->head)) {
                s->body_bytes = MIN(ldl_le_p(s->head + 8), 1u << 20);
                s->body_used = 0;
                s->body = g_malloc0(s->body_bytes + 1);
            }
        } else {
            part = MIN(size, (int)(s->body_bytes - s->body_used));
            memcpy(s->body + s->body_used, data, part);
            s->body_used += part;
        }
        data += part;
        size -= part;
        if (s->head_used == sizeof(s->head) && s->body_used == s->body_bytes) {
            on_frame(s);
            g_free(s->body);
            s->body = NULL;
            s->head_used = 0;
        }
    }
}

static void host_event(void *opaque, QEMUChrEvent event)
{
    UsbState *s = opaque;

    if (event == CHR_EVENT_OPENED) {
        s->head_used = 0;
        tell(s, 'E', s->connected, 0, NULL, 0);
    } else if (event == CHR_EVENT_CLOSED) {
        while (s->transfers) { /* nobody listens for their end */
            Transfer *t = s->transfers;
            s->transfers = t->next;
            g_free(t->data);
            g_free(t);
        }
    }
}

void ipod_classic_usb_init(MemoryRegion *sysmem, Chardev *host, qemu_irq irq,
                           qemu_irq external_irq)
{
    UsbState *s = g_new0(UsbState, 1);

    the_port = s;
    s->irq = irq;
    s->external_irq = external_irq;
    s->cable = true;
    s->cable_change = CABLE_IN;
    s->trace = getenv("USBTRACE") != NULL;
    s->host_odd = getenv("USBEVEN") == NULL;
    s->regs[DCTL / 4] = DCTL_DISCONNECT;
    s->step = timer_new_ns(QEMU_CLOCK_VIRTUAL, on_step, s);
    memory_region_init_io(&s->io, NULL, &usb_ops, s, "s5l8702.usb-otg", 0x1000);
    memory_region_add_subregion_overlap(sysmem, USB_BASE, &s->io, 10);
    memory_region_init_io(&s->phy_io, NULL, &phy_ops, s, "s5l8702.usb-phy", 0x1000);
    memory_region_add_subregion_overlap(sysmem, USB_PHY_BASE, &s->phy_io, 10);
    memory_region_init_io(&s->external_io, NULL, &external_ops, s, "s5l8702.eic", 0x1000);
    memory_region_add_subregion_overlap(sysmem, EXTERNAL_INTERRUPTS_BASE, &s->external_io, 10);
    qemu_chr_fe_init(&s->host, host, &error_fatal);
    qemu_chr_fe_set_handlers(&s->host, host_room, from_host, host_event, NULL, s,
                             NULL, true);
}

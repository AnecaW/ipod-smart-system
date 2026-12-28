/* SPDX-License-Identifier: GPL-3.0-only */

/* Turns the Raspberry Pi's events into state, and tells the screens. */

#include "flow.h"
#include "glyphs.h"
#include "lists.h"
#include "phone.h"
#include "player.h"
#include "rv_canvas.h"
#include "rv_libc.h"
#include "sound.h"
#include "state.h"
#include "typing.h"

struct state state;
uint32_t clock_ms;

enum { ART_OWNERS = 8 };
static struct {
    struct art *slots;
    uint32_t count;
} owners[ART_OWNERS];

void model_reset(void)
{
    memset(&state, 0, sizeof state);
    for (unsigned o = 0; o < ART_OWNERS; o++)
        for (uint32_t i = 0; i < owners[o].count; i++) { /* its numbers mean nothing any more */
            struct art *art = owners[o].slots + i;
            art->id = art->ready = art->asked = 0;
        }
    player_lost();
    flow_lost();
    typing_lost();
    glyphs_forget();
    phone_reset(0);
}

int linked(void)
{
    return state.welcome && link_status.active;
}

/* A cable is faster than Wi-Fi and the Raspberry Pi prefers it, so with one
 * in the radio does not count. */
void status_tick(void)
{
    uint8_t icons[STATUS_ICONS] = {0};
    if (linked()) {
        if (state.cable)
            icons[0] = STATUS_ETHERNET;
        else if (state.wifi_on && state.wifi_status == WIFI_STATUS_CONNECTED)
            icons[0] = state.wifi_signal >= 66 ? STATUS_WIFI_STRONG
                       : state.wifi_signal >= 33 ? STATUS_WIFI_GOOD : STATUS_WIFI_WEAK;
        for (uint32_t i = 0; state.bt_on && i < state.device_count; i++)
            if (state.devices[i].flags & ITEM_FLAG_CONNECTED)
                icons[1] = STATUS_BLUETOOTH;
    }
    apple_status(icons);
}

uint16_t request(uint8_t type)
{
    struct writer w;
    write_begin(&w, type);
    poll_faster();
    return write_send(&w);
}

uint16_t request_u8(uint8_t type, uint8_t value)
{
    struct writer w;
    write_begin(&w, type);
    write_u8(&w, value);
    poll_faster();
    return write_send(&w);
}

/* Pictures */

static const uint8_t edges[] = {[ART_SIZE_COVER] = ART_EDGE, [ART_SIZE_ROW] = 55};

static uint32_t art_bytes(const struct art *art)
{
    uint32_t edge = edges[art->size];
    return RV_CANVAS_BMAP_PITCH(edge) * edge * 2;
}

void art_want(struct art *art, uint32_t id)
{
    if ((art->id == id && (art->asked || art->ready || !id)) || !linked())
        return;
    art->id = id;
    art->ready = art->asked = art->used = 0;
    art->received = 0;
    if (!id)
        return;
    if (!art->bmap) {
        int edge = edges[art->size];
        art->bmap = rv_alloc(self, RV_CANVAS_BMAP_BYTES(edge, edge));
        if (!art->bmap)
            return;
        art->pixels = rv_canvas_bmap(art->bmap, edge, edge);
    }
    struct writer w;
    write_begin(&w, MSG_GET_ART);
    write_u32(&w, id);
    write_u8(&w, art->size);
    poll_faster();
    art->asked = write_send(&w) != 0;
}

void art_free(struct art *art)
{
    rv_free(self, art->bmap);
    *art = (struct art){.size = art->size};
}

int art_register(struct art *slots, uint32_t count, uint8_t size)
{
    art_unregister(slots);
    for (unsigned o = 0; o < ART_OWNERS; o++)
        if (!owners[o].slots) {
            owners[o].slots = slots;
            owners[o].count = count;
            for (uint32_t i = 0; i < count; i++)
                slots[i].size = size;
            return 1;
        }
    return 0;
}

void art_unregister(struct art *slots)
{
    for (unsigned o = 0; o < ART_OWNERS; o++)
        if (owners[o].slots == slots) {
            owners[o].slots = NULL;
            owners[o].count = 0;
        }
}

/* The pixels come row after row without padding, RGB565 low byte first, and
 * in order: `received` is the only offset accepted. */
static void art_receive(struct reader *r)
{
    uint32_t id = read_u32(r), size_class = read_u8(r), offset = read_u32(r);
    uint32_t bytes = (uint32_t)(r->end - r->at);
    if (r->bad)
        return;
    for (unsigned o = 0; o < ART_OWNERS; o++)
        for (uint32_t i = 0; i < owners[o].count; i++) {
            struct art *art = owners[o].slots + i;
            if (art->id != id || size_class != art->size || art->ready || !art->bmap ||
                offset != art->received || offset + bytes > art_bytes(art))
                continue;
            memcpy((uint8_t *)art->pixels + offset, r->at, bytes);
            art->received += bytes;
            if (art->received == art_bytes(art)) {
                art->ready = 1;
                player_cover_came();
                flow_cover_came();
                lists_cover_came();
            }
        }
}

/* A picture the Raspberry Pi has not got: `bytes` 0. */
static void art_begin(struct reader *r)
{
    uint32_t id = read_u32(r), size_class = read_u8(r);
    read_u16(r);
    read_u16(r);
    if (read_u32(r) || r->bad)
        return;
    for (unsigned o = 0; o < ART_OWNERS; o++)
        for (uint32_t i = 0; i < owners[o].count; i++)
            if (owners[o].slots[i].id == id && size_class == owners[o].slots[i].size)
                owners[o].slots[i].received = 0;
}

/* Playback */

uint32_t now_position(void)
{
    struct now *n = &state.now;
    uint32_t at = n->position_ms;
    if (n->state == PLAY_STATE_PLAYING)
        at += clock_ms - n->stamp_ms;
    return n->duration_ms && at > n->duration_ms ? n->duration_ms : at;
}

static void now_receive(struct reader *r)
{
    struct now fresh = {.state = read_u8(r)}, *n = &fresh;
    n->service = read_u8(r);
    n->shuffle = read_u8(r);
    n->repeat = read_u8(r);
    n->item = read_u32(r);
    n->position_ms = read_u32(r);
    n->duration_ms = read_u32(r);
    n->art = read_u32(r);
    n->index = read_u16(r);
    n->count = read_u16(r);
    read_text(r, n->title, sizeof n->title);
    read_text(r, n->artist, sizeof n->artist);
    read_text(r, n->album, sizeof n->album);
    read_text(r, n->quality, sizeof n->quality);
    n->stamp_ms = clock_ms;
    if (r->bad || player_awaits(n))
        return;
    n->liking = read_u8(r); /* 0 from an older Raspberry Pi */
    n->mark = read_u8(r);
    sound_state(fresh.state);
    fresh.state = player_heeds(fresh.state);
    state.now = fresh;
    player_follow();
}

static void progress_receive(struct reader *r)
{
    struct now fresh = state.now;
    fresh.state = read_u8(r);
    fresh.position_ms = read_u32(r);
    fresh.duration_ms = read_u32(r);
    fresh.stamp_ms = clock_ms;
    if (r->bad || player_awaits(NULL))
        return;
    sound_state(fresh.state);
    fresh.state = player_heeds(fresh.state);
    state.now = fresh;
    player_follow();
}

/* Lists of networks and devices come in parts; the first one starts over. */

static void networks_receive(struct reader *r)
{
    uint8_t first = read_u8(r), final = read_u8(r), count = read_u8(r);
    if (first)
        state.network_count = 0;
    for (; count && state.network_count < NETWORKS; count--) {
        struct network *n = state.networks + state.network_count;
        n->handle = read_u16(r);
        n->signal = read_u8(r);
        n->security = read_u8(r);
        n->flags = read_u8(r);
        read_text(r, n->name, sizeof n->name);
        if (r->bad)
            break;
        state.network_count++;
    }
    if (final)
        state.wifi_scanning = 0;
}

static void devices_receive(struct reader *r)
{
    uint8_t first = read_u8(r);
    read_u8(r);
    uint8_t count = read_u8(r);
    if (first)
        state.device_count = 0;
    for (; count && state.device_count < DEVICES; count--) {
        struct device *d = state.devices + state.device_count;
        d->handle = read_u16(r);
        d->class = read_u8(r);
        d->flags = read_u8(r);
        d->battery = read_u8(r);
        read_text(r, d->name, sizeof d->name);
        if (r->bad)
            break;
        state.device_count++;
    }
}

void model_receive(uint8_t type, uint16_t id, struct reader *r)
{
    char text[128];
    switch (type) {
    case EVT_WELCOME: {
        static uint32_t session;
        uint32_t last = session;
        state.welcome = 1;
        state.capabilities = read_u8(r);
        read_text(r, state.host, sizeof state.host);
        session = read_u32(r);
        if (last && last != session)
            browse_anew();
        apple_player_prepare();
        wireless_changed();
        break;
    }
    case EVT_RESULT: {
        uint8_t code = read_u8(r);
        read_text(r, text, sizeof text);
        if (code != RESULT_OK)
            level_failed(id, code, text);
        level_answered(id);
        if (!flow_result(id, code, text) && !typing_result(id, code, text))
            wait_result(id, code, text);
        break;
    }
    case EVT_WIFI_STATE: {
        uint8_t was_on = state.wifi_on;
        state.wifi_known = 1;
        state.wifi_on = read_u8(r);
        state.wifi_status = read_u8(r);
        state.wifi_signal = read_u8(r);
        read_text(r, state.wifi_name, sizeof state.wifi_name);
        read_text(r, state.wifi_address, sizeof state.wifi_address);
        state.cable = read_u8(r); /* 0 from an older Raspberry Pi */
        if (!state.wifi_on)
            state.network_count = state.wifi_scanning = 0;
        wireless_changed();
        if (state.wifi_on && !was_on)
            wifi_came_on();
        break;
    }
    case EVT_WIFI_LIST:
        networks_receive(r);
        wireless_changed();
        break;
    case EVT_BT_STATE: {
        uint8_t was_on = state.bt_on;
        state.bt_known = 1;
        state.bt_on = read_u8(r);
        state.bt_scanning = read_u8(r);
        if (!state.bt_on)
            state.device_count = 0;
        wireless_changed();
        if (state.bt_on && !was_on)
            bluetooth_came_on();
        break;
    }
    case EVT_BT_LIST:
        devices_receive(r);
        wireless_changed();
        break;
    case EVT_BT_PROMPT: {
        uint32_t code = read_u32(r);
        read_text(r, text, sizeof text);
        pair_prompt(code, text, read_u8(r));
        break;
    }
    case EVT_SERVER_PIN: {
        uint32_t item = read_u32(r);
        read_text(r, text, sizeof text);
        server_pin(id, item, text);
        break;
    }
    case EVT_SERVICES:
        read_text(r, state.spotify_line, sizeof state.spotify_line);
        read_text(r, state.mornye_line, sizeof state.mornye_line);
        read_text(r, state.library_line, sizeof state.library_line);
        wireless_changed();
        break;
    case EVT_LIST:
        level_receive(r);
        break;
    case EVT_LIST_CHANGED:
        level_changed(read_u32(r));
        break;
    case EVT_NODE: {
        uint32_t node = read_u32(r);
        read_text(r, text, sizeof text);
        if (!flow_node(id, node, text) && !typing_node(id, node, text))
            wait_node(id, node, text, read_u8(r));
        break;
    }
    case EVT_ART_BEGIN:
        art_begin(r);
        break;
    case EVT_ART_DATA:
        art_receive(r);
        break;
    case EVT_NOW_PLAYING:
        now_receive(r);
        break;
    case EVT_PROGRESS:
        progress_receive(r);
        break;
    case EVT_ALERT:
        read_text(r, text, sizeof text);
        alert(0, text);
        break;
    case EVT_LINK_CODE:
        code_receive(r);
        break;
    case EVT_OUTPUT_STATE:
        state.output = read_u8(r);
        state.output_volume = read_u8(r);
        read_text(r, state.output_name, sizeof state.output_name);
        wireless_changed();
        sound_output_changed();
        player_output_changed();
        break;
    case EVT_OUTPUTS:
        state.output_count = 0;
        for (uint8_t left = read_u8(r); left && !r->bad; left--) {
            struct output *o = state.outputs + state.output_count;
            if (state.output_count == OUTPUTS)
                break;
            o->id = read_u32(r);
            o->kind = read_u8(r);
            o->flags = read_u8(r);
            read_text(r, o->name, sizeof o->name);
            state.output_count += !r->bad;
        }
        wireless_changed();
        break;
    case EVT_PHONE_STATE:
        phone_receive(r);
        break;
    case EVT_REMOTE: {
        uint8_t button = read_u8(r);
        if (!r->bad)
            platform_remote(button);
        break;
    }
    default: /* a newer minor version */
        break;
    }
}

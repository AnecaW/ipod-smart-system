/* SPDX-License-Identifier: GPL-3.0-only */

/* Settings > Wireless and what it opens: Wi-Fi, Bluetooth, the module and the
 * form for a new server. All of them are stock lists, dialogs and progress
 * screens; text is typed in typing.c. */

#include "wireless.h"
#include "flow.h"
#include "port.h"
#include "rv_libc.h"
#include "rv_ui.h"
#include "typing.h"

/* Waiting for an answer */

enum { WAIT_MS = 45000, PERSON_MS = 150000 /* somebody walks to the computer */ };
static struct {
    uint16_t id;
    uint32_t limit;
    uint8_t open, pushed; /* one waiting screen, however often Select is pressed */
    uint32_t since;
    rv_text_id message;
    char detail[NAME_BYTES];
} waiting;
static char alert_text[160];
static rv_text_id alert_title;
/* rv_ui_pop closes whatever is on top, so each of these screens knows where
 * it is: a pairing code takes the place of the waiting screen, and an alert
 * that comes over it closes first. */
static uint8_t alert_open, pair_open, node_coming;

struct deferred {
    void (*fn)(void *arg);
    void *arg;
};

static void run_deferred(void *arg)
{
    struct deferred d = *(struct deferred *)arg;
    rv_free(self, arg);
    d.fn(d.arg);
}

int later(void (*fn)(void *arg), void *arg)
{
    struct deferred *d = rv_alloc(self, sizeof *d);
    if (!d)
        return 0;
    *d = (struct deferred){fn, arg};
    if (rv_timer_start(self, 1, 0, run_deferred, d))
        return 1;
    rv_free(self, d);
    return 0;
}

int alert_shown(void)
{
    return alert_open;
}

static void push_alert(void *arg)
{
    (void)arg;
    rv_ui_push(self, "alert", NULL);
}

void alert(rv_text_id title, const char *detail)
{
    alert_title = title ? title : RV_TEXT(problem);
    rv_copy_utf8(alert_text, sizeof alert_text, detail ? detail : "");
    later(push_alert, NULL);
}

/* Why nothing here can work. */
static const char *no_module(void)
{
    return rv_text(self, port_taken() ? RV_TEXT(usb_in_use) : RV_TEXT(no_module));
}

void alert_no_module(void)
{
    if (port_taken())
        alert(RV_TEXT(usb_in_use), rv_text(self, RV_TEXT(usb_in_use_detail)));
    else
        alert(RV_TEXT(no_module), NULL);
}

static void push_wait(void *arg)
{
    (void)arg;
    if (!waiting.id || rv_ui_push(self, "wait", NULL) != RV_OK)
        waiting.pushed = 0;
}

void wait_for(uint16_t id, rv_text_id message, const char *detail)
{
    if (!id) {
        alert_no_module();
        return;
    }
    waiting.id = id;
    waiting.since = clock_ms;
    waiting.limit = WAIT_MS;
    waiting.message = message;
    rv_copy_utf8(waiting.detail, sizeof waiting.detail, detail ? detail : "");
    if (waiting.pushed) {
        rv_ui_refresh(self, "wait");
        return;
    }
    waiting.pushed = (uint8_t)later(push_wait, NULL);
}

static void wait_done(void)
{
    waiting.id = 0;
    if ((waiting.open || pair_open) && !alert_open)
        rv_ui_pop(self);
}

/* Between a Select and the screen it leads to, another Select is a slip. */
int wait_busy(void)
{
    return waiting.pushed || node_coming;
}

static const rv_text_id result_texts[] = {
    [RESULT_FAILED] = RV_TEXT(result, failed),
    [RESULT_UNAVAILABLE] = RV_TEXT(result, unavailable),
    [RESULT_BAD_SECRET] = RV_TEXT(result, bad_secret),
    [RESULT_TIMEOUT] = RV_TEXT(result, timeout),
    [RESULT_NOT_FOUND] = RV_TEXT(result, not_found),
    [RESULT_BUSY] = RV_TEXT(result, busy),
    [RESULT_UNSUPPORTED] = RV_TEXT(result, unsupported),
    [RESULT_LOGIN_REQUIRED] = RV_TEXT(result, login_required),
    [RESULT_OFFLINE] = RV_TEXT(result, offline),
    [RESULT_IN_THE_APP] = RV_TEXT(result, in_the_app),
};

void result_alert(uint8_t code, const char *text)
{
    rv_text_id title = code < RV_COUNT(result_texts) ? result_texts[code] : 0;
    alert(title ? title : RV_TEXT(result, failed), text);
}

void wait_result(uint16_t id, uint8_t code, const char *text)
{
    if (!id || id != waiting.id)
        return;
    wait_done();
    if (code == RESULT_OK) {
        if (*text)
            alert(RV_TEXT(done), text);
        return;
    }
    result_alert(code, text);
}

struct opened {
    uint32_t node;
    uint8_t look;
    char title[NAME_BYTES];
};

/* The pages a new server came from go first: Menu then leads to the list. */
static uint8_t adding;

static void open_node(void *arg)
{
    struct opened *o = arg;
    if (adding) {
        rv_ui_pop(self);
        if (later(open_node, o))
            return;
    }
    node_coming = 0;
    browse_open(o->node, o->title, o->look);
    rv_free(self, o);
}

void wait_node(uint16_t id, uint32_t node, const char *title, uint8_t look)
{
    if (!id || id != waiting.id)
        return;
    wait_done();
    struct opened *o = rv_alloc(self, sizeof *o);
    if (!o)
        return;
    o->node = node;
    o->look = look;
    rv_copy_utf8(o->title, sizeof o->title, title);
    node_coming = (uint8_t)later(open_node, o);
    if (!node_coming)
        rv_free(self, o);
}

void wait_tick(void)
{
    if (waiting.id && clock_ms - waiting.since > waiting.limit)
        wait_result(waiting.id, RESULT_TIMEOUT, "");
    else if (waiting.id && !link_status.active)
        wait_result(waiting.id, RESULT_UNAVAILABLE, "");
}

static const char *wait_message(const struct rv_context *ctx)
{
    (void)ctx;
    return rv_text(self, waiting.message);
}

static const char *wait_detail(const struct rv_context *ctx)
{
    (void)ctx;
    return waiting.detail;
}

static int wait_cancel(const struct rv_context *ctx)
{
    (void)ctx;
    waiting.id = 0;
    return 1;
}

static void wait_opened(const struct rv_context *ctx)
{
    (void)ctx;
    waiting.open = 1;
    if (!waiting.id) /* the answer came during the push */
        rv_ui_pop(self);
}

static void wait_closed(const struct rv_context *ctx)
{
    (void)ctx;
    waiting.open = waiting.pushed = 0;
}

static void alert_opened(const struct rv_context *ctx)
{
    (void)ctx;
    alert_open = 1;
}

static void close_wait(void *arg)
{
    (void)arg;
    if (waiting.open && !waiting.id && !alert_open)
        rv_ui_pop(self);
}

static void alert_closed(const struct rv_context *ctx)
{
    (void)ctx;
    alert_open = 0;
    if (waiting.open && !waiting.id) /* its answer came meanwhile */
        later(close_wait, NULL);
}

/* The bar above a dialog and above a wait names what the listener is in. */
static uint8_t wifi_shown, bt_shown;

static const char *place(const struct rv_context *ctx)
{
    (void)ctx;
    if (wifi_shown || bt_shown)
        return rv_text(self, wifi_shown ? RV_TEXT(wifi) : RV_TEXT(bluetooth));
    if (in_phone())
        return rv_text(self, RV_TEXT(phone, label));
    if (flow_active() || (!in_spotify() && state.now.service == SERVICE_MORNYE))
        return rv_text(self, RV_TEXT(mornye));
    if (in_mornye())
        return rv_text(self, RV_TEXT(mornye));
    if (in_spotify() || state.now.service == SERVICE_SPOTIFY)
        return rv_text(self, RV_TEXT(spotify));
    return rv_text(self, RV_TEXT(wireless));
}

static const char *alert_message(const struct rv_context *ctx)
{
    (void)ctx;
    return rv_text(self, alert_title);
}

static const char *alert_detail(const struct rv_context *ctx)
{
    (void)ctx;
    return alert_text;
}

/* Wi-Fi: the switch, the networks, then the two actions. */

enum { WIFI_HEAD = 1, WIFI_TAIL = 2 };
static struct network chosen_network;
static char line[96];

void wireless_changed(void)
{
    rv_ui_refresh(self, NULL);
}

static uint32_t wifi_count(const struct rv_context *ctx)
{
    (void)ctx;
    if (!linked() || !(state.capabilities & CAPABILITY_WIFI))
        return 0;
    return state.wifi_on ? WIFI_HEAD + state.network_count + WIFI_TAIL : WIFI_HEAD;
}

static const char *security_text(uint8_t security)
{
    static const rv_text_id names[] = {
        [SECURITY_OPEN] = RV_TEXT(security, open), [SECURITY_WEP] = RV_TEXT(security, wep),
        [SECURITY_WPA] = RV_TEXT(security, wpa), [SECURITY_WPA3] = RV_TEXT(security, wpa3),
        [SECURITY_ENTERPRISE] = RV_TEXT(security, enterprise)};
    return rv_text(self, names[security < RV_COUNT(names) ? security : 0]);
}

static const char *signal_text(uint8_t signal)
{
    return rv_text(self, signal >= 66 ? RV_TEXT(signal, strong)
                         : signal >= 33 ? RV_TEXT(signal, good) : RV_TEXT(signal, weak));
}

static const char *network_detail(const struct network *n)
{
    const char *standing = n->flags & ITEM_FLAG_CONNECTED ? rv_text(self, RV_TEXT(connected))
                           : n->flags & ITEM_FLAG_SAVED ? rv_text(self, RV_TEXT(saved)) : "";
    rv_format(line, sizeof line, "%s%s%s, %s", standing, *standing ? ", " : "",
              security_text(n->security), signal_text(n->signal));
    return line;
}

static const char *wifi_summary(void)
{
    if (!linked())
        return no_module();
    if (!state.wifi_on)
        return rv_text(self, RV_TEXT(off));
    switch (state.wifi_status) {
    case WIFI_STATUS_CONNECTED:
        return state.wifi_name;
    case WIFI_STATUS_CONNECTING:
        return rv_text(self, RV_TEXT(connecting));
    default:
        return rv_text(self, RV_TEXT(not_connected));
    }
}

static const char *wifi_row(const struct rv_context *ctx, uint32_t index, const char **detail)
{
    (void)ctx;
    *detail = NULL;
    if (index == 0) {
        *detail = state.wifi_on ? wifi_summary() : rv_text(self, RV_TEXT(select_to_turn_on));
        return rv_text(self, state.wifi_on ? RV_TEXT(wifi_is_on) : RV_TEXT(wifi_is_off));
    }
    index -= WIFI_HEAD;
    if (index < state.network_count) {
        *detail = network_detail(state.networks + index);
        return state.networks[index].name;
    }
    index -= state.network_count;
    if (index == 0) {
        *detail = rv_text(self, RV_TEXT(other_network_detail));
        return rv_text(self, RV_TEXT(other_network));
    }
    if (state.wifi_scanning)
        *detail = rv_text(self, RV_TEXT(searching));
    return rv_text(self, RV_TEXT(scan_networks));
}

static void scan_networks(void)
{
    if (request(MSG_WIFI_SCAN))
        state.wifi_scanning = 1;
    rv_ui_refresh(self, "wifi");
}

static void join(uint16_t handle, uint8_t security, const char *name, const char *secret)
{
    struct writer w;
    write_begin(&w, MSG_WIFI_CONNECT);
    write_u16(&w, handle);
    write_u8(&w, security);
    write_text(&w, handle ? "" : name);
    write_text(&w, secret);
    wait_for(write_send(&w), RV_TEXT(connecting), name);
    memset(&w, 0, sizeof w); /* the password leaves no copy behind */
}

static void network_password(const char *text)
{
    join(chosen_network.handle, chosen_network.security, chosen_network.name, text);
}

static void hidden_password(const char *text)
{
    join(0, *text ? SECURITY_WPA : SECURITY_OPEN, chosen_network.name, text);
}

static void ask_hidden_password(void *arg)
{
    (void)arg;
    typing_open(RV_TEXT(password), TYPING_SECRET, "", hidden_password);
}

static void hidden_name(const char *text)
{
    if (!*text)
        return;
    chosen_network = (struct network){.security = SECURITY_WPA};
    rv_copy_utf8(chosen_network.name, sizeof chosen_network.name, text);
    later(ask_hidden_password, NULL);
}

static int wifi_select(const struct rv_context *ctx, uint32_t index)
{
    (void)ctx;
    if (index == 0) {
        request_u8(MSG_WIFI_POWER, !state.wifi_on);
        return 0;
    }
    index -= WIFI_HEAD;
    if (index < state.network_count) {
        chosen_network = state.networks[index];
        if (chosen_network.flags)
            rv_ui_push(self, "network", NULL);
        else if (chosen_network.security == SECURITY_ENTERPRISE)
            alert(RV_TEXT(result, unsupported), rv_text(self, RV_TEXT(enterprise_detail)));
        else if (chosen_network.security == SECURITY_OPEN)
            join(chosen_network.handle, SECURITY_OPEN, chosen_network.name, "");
        else
            typing_open(RV_TEXT(password), TYPING_SECRET, "", network_password);
        return 0;
    }
    if (index == state.network_count)
        typing_open(RV_TEXT(network_name), TYPING_TEXT, "", hidden_name);
    else
        scan_networks();
    return 0;
}

/* A radio that comes on under its open menu searches at once, whether the
 * listener turned it on or the Raspberry Pi told of it only now. */
void wifi_came_on(void)
{
    if (wifi_shown)
        scan_networks();
}

static void wifi_opened(const struct rv_context *ctx)
{
    (void)ctx;
    wifi_shown = 1;
    if (linked() && state.wifi_on)
        scan_networks();
}

static void wifi_closed(const struct rv_context *ctx)
{
    (void)ctx;
    wifi_shown = 0;
}

/* One saved or connected network */

static int network_is_connected(void)
{
    return state.wifi_status == WIFI_STATUS_CONNECTED &&
           !strcmp(state.wifi_name, chosen_network.name);
}

static uint32_t network_count(const struct rv_context *ctx)
{
    (void)ctx;
    return network_is_connected() ? 5 : 4;
}

static const char *network_row(const struct rv_context *ctx, uint32_t index, const char **detail)
{
    (void)ctx;
    *detail = NULL;
    switch (index) {
    case 0:
        return rv_text(self, network_is_connected() ? RV_TEXT(disconnect) : RV_TEXT(connect));
    case 1:
        return rv_text(self, RV_TEXT(forget));
    case 2:
        *detail = security_text(chosen_network.security);
        return rv_text(self, RV_TEXT(security, label));
    case 3:
        *detail = signal_text(network_is_connected() ? state.wifi_signal : chosen_network.signal);
        return rv_text(self, RV_TEXT(signal, label));
    default:
        *detail = state.wifi_address;
        return rv_text(self, RV_TEXT(ip_address));
    }
}

static const char *network_title(const struct rv_context *ctx)
{
    (void)ctx;
    return chosen_network.name;
}

static uint16_t send_handle(uint8_t type, uint16_t handle)
{
    struct writer w;
    write_begin(&w, type);
    write_u16(&w, handle);
    poll_faster();
    return write_send(&w);
}

static int network_select(const struct rv_context *ctx, uint32_t index)
{
    (void)ctx;
    if (index == 0 && network_is_connected()) {
        request(MSG_WIFI_DISCONNECT);
        return 1;
    }
    if (index == 0) {
        join(chosen_network.handle, chosen_network.security, chosen_network.name, "");
        return 0;
    }
    if (index == 1) {
        wait_for(send_handle(MSG_WIFI_FORGET, chosen_network.handle), RV_TEXT(please_wait),
                 chosen_network.name);
        return 1;
    }
    return 0;
}

/* Bluetooth: the switch, where the sound goes, the devices, then the search. */

enum { BT_HEAD = 1 };
static struct device chosen_device;

static int device_connected(void)
{
    for (uint32_t i = 0; i < state.device_count; i++)
        if (state.devices[i].flags & ITEM_FLAG_CONNECTED)
            return 1;
    return 0;
}

static uint32_t bt_count(const struct rv_context *ctx)
{
    (void)ctx;
    if (!linked() || !(state.capabilities & CAPABILITY_BLUETOOTH))
        return 0;
    return state.bt_on ? BT_HEAD + state.device_count + 1 : BT_HEAD;
}

static const char *class_text(uint8_t class)
{
    static const rv_text_id names[] = {
        [BT_CLASS_OTHER] = RV_TEXT(device, other),
        [BT_CLASS_HEADPHONES] = RV_TEXT(device, headphones),
        [BT_CLASS_SPEAKER] = RV_TEXT(device, speaker), [BT_CLASS_PHONE] = RV_TEXT(device, phone),
        [BT_CLASS_COMPUTER] = RV_TEXT(device, computer), [BT_CLASS_INPUT] = RV_TEXT(device, input),
        [BT_CLASS_CAR] = RV_TEXT(device, car)};
    return rv_text(self, names[class < RV_COUNT(names) ? class : 0]);
}

static const char *bt_row(const struct rv_context *ctx, uint32_t index, const char **detail)
{
    (void)ctx;
    *detail = NULL;
    if (index == 0) {
        *detail = !state.bt_on ? rv_text(self, RV_TEXT(select_to_turn_on))
                  : state.output == OUTPUT_BLUETOOTH ? state.output_name
                  : state.output == OUTPUT_IPOD ? rv_text(self, RV_TEXT(sound_from_ipod))
                                                : "";
        return rv_text(self, state.bt_on ? RV_TEXT(bluetooth_is_on) : RV_TEXT(bluetooth_is_off));
    }
    index -= BT_HEAD;
    if (index < state.device_count) {
        const struct device *d = state.devices + index;
        const char *standing = d->flags & ITEM_FLAG_CONNECTED ? rv_text(self, RV_TEXT(connected))
                               : d->flags & ITEM_FLAG_SAVED ? rv_text(self, RV_TEXT(paired)) : "";
        rv_format(line, sizeof line, "%s%s%s", standing, *standing ? ", " : "",
                  class_text(d->class));
        if (d->flags & ITEM_FLAG_CONNECTED && d->battery <= 100) /* only what the headphones say themselves */
            rv_format(line + strlen(line), sizeof line - strlen(line), ", %u%%", d->battery);
        *detail = line;
        return d->name;
    }
    if (state.bt_scanning)
        *detail = rv_text(self, RV_TEXT(searching));
    return rv_text(self, RV_TEXT(scan_devices));
}

void bluetooth_came_on(void)
{
    if (bt_shown && !state.bt_scanning && !device_connected())
        request_u8(MSG_BT_SCAN, 1);
}

static void bt_opened(const struct rv_context *ctx)
{
    (void)ctx;
    bt_shown = 1;
    if (linked() && state.bt_on && !device_connected())
        request_u8(MSG_BT_SCAN, 1);
}

static void bt_closed(const struct rv_context *ctx)
{
    (void)ctx;
    bt_shown = 0;
    if (linked() && state.bt_scanning)
        request_u8(MSG_BT_SCAN, 0);
}

static int bt_select(const struct rv_context *ctx, uint32_t index)
{
    (void)ctx;
    if (index == 0) {
        request_u8(MSG_BT_POWER, !state.bt_on);
        return 0;
    }
    index -= BT_HEAD;
    if (index >= state.device_count) {
        request_u8(MSG_BT_SCAN, !state.bt_scanning);
        return 0;
    }
    chosen_device = state.devices[index];
    if (chosen_device.flags)
        rv_ui_push(self, "device", NULL);
    else
        wait_for(send_handle(MSG_BT_CONNECT, chosen_device.handle), RV_TEXT(pairing),
                 chosen_device.name);
    return 0;
}

static const struct device *device_now(void)
{
    for (uint32_t i = 0; i < state.device_count; i++)
        if (state.devices[i].handle == chosen_device.handle)
            return state.devices + i;
    return &chosen_device;
}

static uint32_t device_rows(const struct rv_context *ctx)
{
    (void)ctx;
    return device_now()->battery <= 100 ? 4 : 3;
}

static const char *device_row(const struct rv_context *ctx, uint32_t index, const char **detail)
{
    (void)ctx;
    const struct device *d = device_now();
    *detail = NULL;
    switch (index) {
    case 0:
        return rv_text(self, d->flags & ITEM_FLAG_CONNECTED ? RV_TEXT(disconnect)
                                                            : RV_TEXT(connect));
    case 1:
        return rv_text(self, RV_TEXT(forget_device));
    case 2:
        *detail = class_text(d->class);
        return rv_text(self, RV_TEXT(device, label));
    default:
        rv_format_int(line, sizeof line, d->battery, "%");
        *detail = line;
        return rv_text(self, RV_TEXT(battery));
    }
}

static int device_select(const struct rv_context *ctx, uint32_t index)
{
    (void)ctx;
    const struct device *d = device_now();
    if (index == 0) {
        int connected = d->flags & ITEM_FLAG_CONNECTED;
        wait_for(send_handle(connected ? MSG_BT_DISCONNECT : MSG_BT_CONNECT, d->handle),
                 connected ? RV_TEXT(disconnecting) : RV_TEXT(connecting), d->name);
    } else if (index == 1) {
        wait_for(send_handle(MSG_BT_FORGET, d->handle), RV_TEXT(please_wait), d->name);
        return 1;
    }
    return 0;
}

static const char *device_title(const struct rv_context *ctx)
{
    (void)ctx;
    return chosen_device.name;
}

/* Where the sound goes. The speaker of Apple's song lists stands beside the one
 * that has it. */

enum { NO_BATTERY = 255 }; /* the headphones do not say */

static uint8_t battery_of(const char *name)
{
    for (uint32_t i = 0; i < state.device_count; i++)
        if (state.devices[i].flags & ITEM_FLAG_CONNECTED && !strcmp(state.devices[i].name, name))
            return state.devices[i].battery;
    return NO_BATTERY;
}

static uint32_t output_count(const struct rv_context *ctx)
{
    (void)ctx;
    return linked() ? state.output_count : 0;
}

static const char *output_row(const struct rv_context *ctx, uint32_t index, const char **detail)
{
    (void)ctx;
    const struct output *o = state.outputs + index;
    *detail = rv_text(self, o->kind == OUTPUT_BLUETOOTH ? RV_TEXT(bluetooth)
                            : o->kind == OUTPUT_USB     ? RV_TEXT(output_usb)
                                                        : RV_TEXT(output_jack));
    uint8_t battery = o->kind == OUTPUT_BLUETOOTH ? battery_of(o->name) : NO_BATTERY;
    if (battery <= 100) {
        rv_format(line, sizeof line, "%s, %s %u%%", *detail, rv_text(self, RV_TEXT(battery)), battery);
        *detail = line;
    }
    return o->name;
}

static enum rv_row_status output_status(const struct rv_context *ctx, uint32_t index)
{
    (void)ctx;
    return state.outputs[index].flags & ITEM_FLAG_CONNECTED ? RV_ROW_STATUS_PLAYING
                                                            : RV_ROW_STATUS_NONE;
}

static int output_select(const struct rv_context *ctx, uint32_t index)
{
    struct writer w;
    (void)ctx;
    if (index >= state.output_count || state.outputs[index].flags & ITEM_FLAG_CONNECTED)
        return 0;
    write_begin(&w, MSG_OUTPUT);
    write_u8(&w, state.outputs[index].kind);
    write_u32(&w, state.outputs[index].id);
    wait_for(write_send(&w), RV_TEXT(connecting), state.outputs[index].name);
    return 0;
}

static const char *output_caption(const struct rv_context *ctx)
{
    (void)ctx;
    return !linked() ? no_module() : state.output == OUTPUT_IPOD ? "iPod" : state.output_name;
}

/* The pairing code */

static char pair_message[160];
static uint8_t pair_answered, pair_about;

static void push_pair(void *arg)
{
    (void)arg;
    rv_ui_push(self, "pair", NULL);
}

void pair_prompt(uint32_t code, const char *name, uint8_t about)
{
    int computer = about == PROMPT_COMPUTER;
    rv_format(pair_message, sizeof pair_message,
              rv_text(self, computer ? RV_TEXT(pair_computer) : RV_TEXT(pair_detail)), name,
              (unsigned long)code);
    pair_about = about;
    pair_answered = 0;
    if (computer && waiting.id) {
        waiting.limit = PERSON_MS;
        waiting.message = RV_TEXT(allow_there);
        rv_copy_utf8(waiting.detail, sizeof waiting.detail, name);
    }
    if (waiting.open && !alert_open)
        rv_ui_pop(self);
    later(push_pair, NULL);
}

static void pair_opened(const struct rv_context *ctx)
{
    (void)ctx;
    pair_open = 1;
}

static const char *pair_question(const struct rv_context *ctx)
{
    (void)ctx;
    return rv_text(self, pair_about == PROMPT_COMPUTER ? RV_TEXT(same_code) : RV_TEXT(pair_question));
}

static const char *pair_detail(const struct rv_context *ctx)
{
    (void)ctx;
    return pair_message;
}

static int pair_chosen(const struct rv_context *ctx, uint32_t index)
{
    (void)ctx;
    pair_answered = 1;
    request_u8(MSG_BT_CONFIRM, index == 0);
    return 1;
}

static void pair_closed(const struct rv_context *ctx)
{
    (void)ctx;
    pair_open = 0;
    if (waiting.id && !waiting.pushed) /* pairing goes on */
        waiting.pushed = (uint8_t)later(push_wait, NULL);
    if (!pair_answered)
        request_u8(MSG_BT_CONFIRM, 0);
}

/* The servers */

void servers_open(const struct rv_context *ctx)
{
    (void)ctx;
    browse_open(NODE_SERVERS, rv_text(self, RV_TEXT(mornye)), LOOK_COVERS);
}

/* A new server: first what it is. Mornye on a computer needs its address and
 * nothing else, the others have a form. */

static struct {
    uint8_t kind;
    char address[96], user[NAME_BYTES], password[NAME_BYTES];
} form;

static const struct {
    uint8_t kind;
    rv_text_id name, detail;
} kinds[] = {
    {SERVER_KIND_LINK, RV_TEXT(server, computer), RV_TEXT(server, computer_detail)},
    {SERVER_KIND_SUBSONIC, RV_TEXT(server, subsonic), RV_TEXT(server, subsonic_detail)},
    {SERVER_KIND_WEBDAV, RV_TEXT(server, webdav), RV_TEXT(server, webdav_detail)},
    {SERVER_KIND_SMB, RV_TEXT(server, smb), RV_TEXT(server, smb_detail)},
};

void server_form_open(void)
{
    rv_ui_push(self, "kinds", NULL);
}

static uint32_t kind_count(const struct rv_context *ctx)
{
    (void)ctx;
    return RV_COUNT(kinds);
}

static const char *kind_row(const struct rv_context *ctx, uint32_t index, const char **detail)
{
    (void)ctx;
    *detail = rv_text(self, kinds[index].detail);
    return rv_text(self, kinds[index].name);
}

static void add_server(void)
{
    struct writer w;
    write_begin(&w, MSG_SERVER_ADD);
    write_u8(&w, form.kind);
    write_text(&w, form.address);
    write_text(&w, form.user);
    write_text(&w, form.password);
    uint16_t id = write_send(&w);
    memset(&w, 0, sizeof w);
    wait_for(id, RV_TEXT(connecting), form.address);
}

static void computer_typed(const char *text)
{
    rv_copy_utf8(form.address, sizeof form.address, text);
    if (*form.address)
        add_server();
}

/* A computer at home differs from the Raspberry Pi in the last number alone. */
static void own_network(char *out, uint32_t size)
{
    uint32_t end = strlen(state.wifi_address);
    while (end && state.wifi_address[end - 1] != '.')
        end--;
    if (end < size)
        memcpy(out, state.wifi_address, end);
    out[end < size ? end : 0] = 0;
}

static int kind_select(const struct rv_context *ctx, uint32_t index)
{
    static char last[sizeof form.address]; /* a mistake in it is soon mended */
    (void)ctx;
    rv_copy_utf8(last, sizeof last, form.kind == SERVER_KIND_LINK ? form.address : "");
    if (!*last)
        own_network(last, sizeof last);
    memset(&form, 0, sizeof form);
    form.kind = kinds[index].kind;
    if (form.kind == SERVER_KIND_LINK)
        typing_open(RV_TEXT(server, address), TYPING_ADDRESS, last, computer_typed);
    else
        rv_ui_push(self, "server", NULL);
    return 0;
}

static const char *form_title(const struct rv_context *ctx)
{
    (void)ctx;
    for (uint32_t i = 0; i < RV_COUNT(kinds); i++)
        if (kinds[i].kind == form.kind)
            return rv_text(self, kinds[i].name);
    return NULL;
}

/* A dot for each character, as many as a row has room for. */
static const char *hidden(const char *secret)
{
    static const char dot[] = "\xe2\x80\xa2";
    static char dots[20 * (sizeof dot - 1) + 1];
    char *at = dots;
    for (; *secret && at < dots + sizeof dots - 1; secret++, at += sizeof dot - 1)
        memcpy(at, dot, sizeof dot - 1);
    *at = 0;
    return dots;
}

static uint32_t form_count(const struct rv_context *ctx)
{
    (void)ctx;
    return 4;
}

static const char *form_row(const struct rv_context *ctx, uint32_t index, const char **detail)
{
    (void)ctx;
    const char *none = rv_text(self, RV_TEXT(not_set));
    *detail = NULL;
    switch (index) {
    case 0:
        *detail = *form.address ? form.address : none;
        return rv_text(self, RV_TEXT(server, address));
    case 1:
        *detail = *form.user ? form.user : none;
        return rv_text(self, RV_TEXT(server, user));
    case 2:
        *detail = *form.password ? hidden(form.password) : none;
        return rv_text(self, RV_TEXT(password));
    default:
        return rv_text(self, RV_TEXT(connect));
    }
}

static void address_typed(const char *text)
{
    rv_copy_utf8(form.address, sizeof form.address, text);
    rv_ui_refresh(self, "server");
}

static void user_typed(const char *text)
{
    rv_copy_utf8(form.user, sizeof form.user, text);
    rv_ui_refresh(self, "server");
}

static void password_typed(const char *text)
{
    rv_copy_utf8(form.password, sizeof form.password, text);
    rv_ui_refresh(self, "server");
}

static int form_select(const struct rv_context *ctx, uint32_t index)
{
    (void)ctx;
    if (index == 0) {
        typing_open(RV_TEXT(server, address), TYPING_ADDRESS,
                    *form.address ? form.address
                    : form.kind == SERVER_KIND_SMB ? "smb://" : "http://", address_typed);
    } else if (index == 1) {
        typing_open(RV_TEXT(server, user), TYPING_TEXT, form.user, user_typed);
    } else if (index == 2) {
        typing_open(RV_TEXT(password), TYPING_SECRET, "", password_typed);
    } else if (*form.address) {
        add_server();
    }
    return 0;
}

static void page_opened(const struct rv_context *ctx)
{
    (void)ctx;
    adding++;
}

static void kinds_closed(const struct rv_context *ctx)
{
    (void)ctx;
    adding--;
}

static void form_closed(const struct rv_context *ctx)
{
    (void)ctx;
    adding--;
    memset(form.password, 0, sizeof form.password);
}

static uint32_t pin_item;
static char pin_name[NAME_BYTES];

static void pin_typed(const char *text)
{
    struct writer w;
    write_begin(&w, MSG_SERVER_PAIR);
    write_u32(&w, pin_item);
    write_text(&w, text);
    wait_for(write_send(&w), RV_TEXT(pairing), pin_name);
}

static void ask_pin(void *arg)
{
    (void)arg;
    typing_open(RV_TEXT(server, pin), TYPING_PIN, "", pin_typed);
}

void server_pin(uint16_t id, uint32_t item, const char *name)
{
    if (!id || id != waiting.id)
        return; /* the listener has gone on */
    pin_item = item;
    rv_copy_utf8(pin_name, sizeof pin_name, name);
    wait_done();
    later(ask_pin, NULL);
}

/* One that goes */

static uint32_t forget_item;
static char forget_name[NAME_BYTES];

void server_forget(uint32_t item, const char *name)
{
    forget_item = item;
    rv_copy_utf8(forget_name, sizeof forget_name, name);
    rv_ui_push(self, "forget", NULL);
}

void downloads_forget(uint32_t item, const char *size)
{
    forget_item = item;
    rv_copy_utf8(forget_name, sizeof forget_name, size);
    rv_ui_push(self, "clear", NULL);
}

static const char *forget_detail(const struct rv_context *ctx)
{
    (void)ctx;
    return forget_name;
}

static int forget_chosen(const struct rv_context *ctx, uint32_t index)
{
    struct writer w;
    (void)ctx;
    if (index == 0) {
        write_begin(&w, MSG_ACTION);
        write_u8(&w, ITEM_ACTION_REMOVE);
        write_u32(&w, forget_item);
        poll_faster();
        write_send(&w);
    }
    return 1;
}

/* Settings > Wireless */

const char *wifi_caption(const struct rv_context *ctx)
{
    (void)ctx;
    return wifi_summary();
}

/* A cable goes before Wi-Fi, on the Raspberry Pi as well. */
const char *network_caption(const struct rv_context *ctx)
{
    return linked() && state.cable ? rv_text(self, RV_TEXT(ethernet)) : wifi_caption(ctx);
}

static const char *bt_caption(const struct rv_context *ctx)
{
    (void)ctx;
    if (!linked())
        return no_module();
    if (!state.bt_on)
        return rv_text(self, RV_TEXT(off));
    for (uint32_t i = 0; i < state.device_count; i++) {
        const struct device *d = state.devices + i;
        if (!(d->flags & ITEM_FLAG_CONNECTED))
            continue;
        if (d->battery > 100)
            return d->name;
        rv_format(line, sizeof line, "%s, %u%%", d->name, d->battery);
        return line;
    }
    return rv_text(self, RV_TEXT(not_connected));
}

static const char *module_caption(const struct rv_context *ctx)
{
    (void)ctx;
    return linked() ? rv_text(self, RV_TEXT(connected)) : no_module();
}

static const char *line_of(const char *line, rv_text_id name)
{
    return !linked() ? no_module() : *line ? line : rv_text(self, name);
}

const char *spotify_caption(const struct rv_context *ctx)
{
    (void)ctx;
    return line_of(state.spotify_line, RV_TEXT(spotify));
}

const char *mornye_caption(const struct rv_context *ctx)
{
    (void)ctx;
    return line_of(state.mornye_line, RV_TEXT(mornye));
}

static void open_spotify(const struct rv_context *ctx)
{
    (void)ctx;
    browse_open(NODE_SPOTIFY, rv_text(self, RV_TEXT(spotify)), LOOK_MENU);
}

static const struct rv_row wireless_rows[] = {
    RV_ROW_PUSH(RV_TEXT(wifi), "wifi", .id = "wifi"),
    RV_ROW_PUSH(RV_TEXT(bluetooth), "bluetooth", .id = "bluetooth"),
    RV_ROW_PUSH(RV_TEXT(sound_output), "outputs", .id = "outputs"),
    RV_ROW_SETTING(RV_TEXT(module), KEY_MODE, .id = "module"),
};
static const struct rv_pane wireless_panes[] = {
    {.caption_text = wifi_caption, .bitmap = RV_BITMAP("settings-wireless")},
    {.caption_text = bt_caption, .bitmap = RV_BITMAP("settings-bluetooth")},
    {.caption_text = output_caption, .bitmap = RV_BITMAP("settings-services")},
    {.caption_text = module_caption, .bitmap = RV_BITMAP("settings-module")},
};
static const struct rv_row service_rows[] = {
    RV_ROW_ACTION(RV_TEXT(spotify), open_spotify, .id = "spotify"),
    RV_ROW_ACTION(RV_TEXT(mornye), servers_open, .id = "mornye"),
};
static const struct rv_pane service_panes[] = {
    {.caption_text = spotify_caption, .bitmap = RV_BITMAP("settings-spotify")},
    {.caption_text = mornye_caption, .bitmap = RV_BITMAP("settings-mornye")},
};
static const rv_text_id ok_button[] = {RV_TEXT(ok)};
static const rv_text_id pair_buttons[] = {RV_TEXT(pair), RV_TEXT(cancel)};
static const rv_text_id forget_buttons[] = {RV_TEXT(remove), RV_TEXT(cancel)};

const struct rv_screen wireless_screens[WIRELESS_SCREENS] = {
    RV_SCREEN_LIST_PANES("wireless", RV_TEXT(wireless), wireless_rows, wireless_panes),
    RV_SCREEN_LIST_PANES("services", RV_TEXT(services), service_rows, service_panes),
    RV_SCREEN_DYNAMIC_LIST("wifi", RV_TEXT(wifi), wifi_count, wifi_row,
                           .dynamic.select = wifi_select, .dynamic.detail = RV_DETAIL_BELOW,
                           .dynamic.empty = RV_TEXT(no_module), .opened = wifi_opened,
                           .closed = wifi_closed, .layout = RV_LAYOUT_FULL),
    RV_SCREEN_DYNAMIC_LIST("network", RV_TEXT(wifi), network_count, network_row,
                           .title_text = network_title, .dynamic.select = network_select,
                           .layout = RV_LAYOUT_FULL),
    RV_SCREEN_DYNAMIC_LIST("bluetooth", RV_TEXT(bluetooth), bt_count, bt_row,
                           .dynamic.select = bt_select, .dynamic.detail = RV_DETAIL_BELOW,
                           .dynamic.empty = RV_TEXT(no_module), .opened = bt_opened,
                           .closed = bt_closed, .layout = RV_LAYOUT_FULL),
    RV_SCREEN_DYNAMIC_LIST("device", RV_TEXT(bluetooth), device_rows, device_row,
                           .title_text = device_title, .dynamic.select = device_select,
                           .layout = RV_LAYOUT_FULL),
    RV_SCREEN_DYNAMIC_LIST("outputs", RV_TEXT(sound_output), output_count, output_row,
                           .dynamic.select = output_select, .dynamic.detail = RV_DETAIL_BELOW,
                           .dynamic.status = output_status, .dynamic.empty = RV_TEXT(no_module),
                           .layout = RV_LAYOUT_FULL),
    RV_SCREEN_DYNAMIC_LIST("kinds", RV_TEXT(server, add), kind_count, kind_row,
                           .dynamic.select = kind_select, .dynamic.detail = RV_DETAIL_BELOW,
                           .opened = page_opened, .closed = kinds_closed, .layout = RV_LAYOUT_FULL),
    RV_SCREEN_DYNAMIC_LIST("server", RV_TEXT(server, add), form_count, form_row,
                           .title_text = form_title, .dynamic.select = form_select, .dynamic.detail = RV_DETAIL_BELOW,
                           .opened = page_opened, .closed = form_closed, .layout = RV_LAYOUT_FULL),
    RV_SCREEN_PROGRESS("wait", RV_TEXT(wireless), RV_TEXT(please_wait), 0, NULL,
                       .title_text = place, .progress.message_text = wait_message,
                       .progress.detail_text = wait_detail,
                       .progress.cancel = wait_cancel, .opened = wait_opened,
                       .closed = wait_closed),
    RV_SCREEN_DIALOG("alert", RV_TEXT(wireless), RV_TEXT(problem), 0, ok_button, NULL,
                     .title_text = place, .dialog.message_text = alert_message,
                     .dialog.detail_text = alert_detail,
                     .opened = alert_opened, .closed = alert_closed),
    RV_SCREEN_DIALOG("pair", RV_TEXT(bluetooth), RV_TEXT(pair_question), 0, pair_buttons,
                     pair_chosen, .title_text = place, .dialog.message_text = pair_question,
                     .dialog.detail_text = pair_detail, .opened = pair_opened,
                     .closed = pair_closed),
    RV_SCREEN_DIALOG("clear", RV_TEXT(mornye), RV_TEXT(remove_downloads_question), 0, forget_buttons,
                     forget_chosen, .dialog.detail_text = forget_detail),
    RV_SCREEN_DIALOG("forget", RV_TEXT(mornye), RV_TEXT(server, remove_question), 0, forget_buttons,
                     forget_chosen, .dialog.detail_text = forget_detail),
};

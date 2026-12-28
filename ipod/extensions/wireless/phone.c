/* SPDX-License-Identifier: GPL-3.0-only */

/* The phone at the Raspberry Pi: a row in Extras while there is one, and a
 * dialog that comes over everything when it rings, as on a phone. What needs a
 * microphone is offered only while headphones with one are connected. */

#include "phone.h"
#include "port.h"
#include "rv_libc.h"
#include "rv_ui.h"
#include "wireless.h"

static struct {
    uint8_t there, call, can_talk; /* a CALL_STATE_ */
    uint32_t seconds, stamp_ms;    /* how long they talk, at that time */
    char name[NAME_BYTES], who[NAME_BYTES], number[NAME_BYTES];
} phone;

static const char *const screens[] = {NULL, "ringing", "elsewhere", "talking"};
enum { NOTHING, RINGING, ELSEWHERE, TALKING };
static uint8_t open_now, wanted; /* one of them */
static uint8_t left;             /* the listener went back from a call that goes on */
static char message[NAME_BYTES], detail[NAME_BYTES + 48];

static void act(uint8_t command)
{
    struct writer w;
    write_begin(&w, MSG_PHONE);
    write_u8(&w, command);
    poll_faster();
    write_send(&w);
}

static void show(void *arg)
{
    (void)arg;
    if (!wanted || open_now)
        return;
    platform_light();
    if (rv_ui_push(self, screens[wanted], NULL) == RV_OK)
        open_now = wanted;
}

static uint8_t fitting(void)
{
    switch (phone.call) {
    case CALL_STATE_NONE:
        return NOTHING;
    case CALL_STATE_INCOMING:
    case CALL_STATE_WAITING:
        return phone.can_talk ? RINGING : ELSEWHERE;
    default:
        return TALKING;
    }
}

/* One dialog takes the place of the other. An alert over it closes first. */
static void settle(void)
{
    uint8_t fits = fitting();
    if (fits != wanted)
        left = 0;
    wanted = fits;
    if (open_now == wanted || left)
        return;
    if (open_now && !alert_shown()) {
        rv_ui_pop(self);
        open_now = NOTHING;
    }
    if (wanted && !open_now)
        later(show, NULL);
}

void phone_receive(struct reader *r)
{
    uint8_t there = read_u8(r), call = read_u8(r), can_talk = read_u8(r);
    uint32_t seconds = read_u32(r);
    read_text(r, phone.name, sizeof phone.name);
    read_text(r, phone.who, sizeof phone.who);
    read_text(r, phone.number, sizeof phone.number);
    if (r->bad)
        return;
    phone.there = there;
    phone.call = call;
    phone.can_talk = can_talk;
    phone.seconds = seconds;
    phone.stamp_ms = clock_ms;
    if (rv_setting_get_int(self, KEY_PHONE) != there)
        rv_setting_set_int(self, KEY_PHONE, there); /* the row in Extras */
    settle();
    if (open_now)
        rv_ui_refresh(self, screens[open_now]);
}

/* Without the Raspberry Pi there is no phone. One that only starts anew tells
 * of it in a moment: the row stays for that long. */
void phone_reset(int gone)
{
    memset(&phone, 0, sizeof phone);
    if (gone && rv_setting_get_int(self, KEY_PHONE))
        rv_setting_set_int(self, KEY_PHONE, 0);
    settle();
}

/* The seconds of a call go on. */
void phone_tick(void)
{
    static uint32_t shown_ms;
    if (wanted != open_now)
        settle();
    if (open_now != TALKING || phone.call != CALL_STATE_ACTIVE || clock_ms - shown_ms < 1000)
        return;
    shown_ms = clock_ms;
    rv_ui_refresh(self, screens[TALKING]);
}

const char *phone_caption(const struct rv_context *ctx)
{
    (void)ctx;
    return phone.name;
}

void phone_open(const struct rv_context *ctx)
{
    (void)ctx;
    left = 0;
    if (fitting())
        settle(); /* back to the call */
    else
        browse_open(NODE_PHONE, rv_text(self, RV_TEXT(phone, label)), LOOK_MENU);
}

static const char *title(const struct rv_context *ctx)
{
    static const rv_text_id titles[] = {
        [CALL_STATE_NONE] = RV_TEXT(phone, ended), [CALL_STATE_INCOMING] = RV_TEXT(phone, incoming),
        [CALL_STATE_WAITING] = RV_TEXT(phone, waiting), [CALL_STATE_OUTGOING] = RV_TEXT(phone, calling),
        [CALL_STATE_ACTIVE] = RV_TEXT(phone, active), [CALL_STATE_SIRI] = RV_TEXT(phone, siri)};
    (void)ctx;
    return rv_text(self, titles[phone.call < RV_COUNT(titles) ? phone.call : 0]);
}

static const char *who(const struct rv_context *ctx)
{
    (void)ctx;
    rv_copy_utf8(message, sizeof message,
                 phone.call == CALL_STATE_SIRI ? rv_text(self, RV_TEXT(phone, listening))
                 : *phone.who                  ? phone.who
                                               : rv_text(self, RV_TEXT(phone, unknown)));
    return message;
}

static const char *more(const struct rv_context *ctx)
{
    (void)ctx;
    if (phone.call == CALL_STATE_ACTIVE) {
        uint32_t s = phone.seconds + (clock_ms - phone.stamp_ms) / 1000;
        if (s >= 3600)
            rv_format(detail, sizeof detail, "%lu:%02lu:%02lu", (unsigned long)(s / 3600),
                      (unsigned long)(s / 60 % 60), (unsigned long)(s % 60));
        else
            rv_format(detail, sizeof detail, "%lu:%02lu", (unsigned long)(s / 60), (unsigned long)(s % 60));
        return detail;
    }
    return phone.call == CALL_STATE_SIRI ? "" : phone.number;
}

static const char *more_elsewhere(const struct rv_context *ctx)
{
    (void)ctx;
    rv_format(detail, sizeof detail, "%s%s%s", phone.number, *phone.number ? "\n" : "",
              rv_text(self, RV_TEXT(phone, no_microphone)));
    return detail;
}

/* The dialog stays until the phone says what became of it. */
static int ringing_chosen(const struct rv_context *ctx, uint32_t index)
{
    (void)ctx;
    act(index == 0 ? PHONE_COMMAND_ANSWER : PHONE_COMMAND_HANG_UP);
    return 0;
}

static int elsewhere_chosen(const struct rv_context *ctx, uint32_t index)
{
    (void)ctx;
    if (index == 0)
        return 1;
    act(PHONE_COMMAND_HANG_UP);
    return 0;
}

static int talking_chosen(const struct rv_context *ctx, uint32_t index)
{
    (void)ctx;
    (void)index;
    act(PHONE_COMMAND_HANG_UP);
    return 0;
}

static void closed(const struct rv_context *ctx)
{
    (void)ctx;
    if (open_now && open_now == wanted)
        left = 1; /* with Menu: the call goes on, and Extras > Phone leads back */
    open_now = NOTHING;
}

static const rv_text_id ringing_buttons[] = {RV_TEXT(phone, answer), RV_TEXT(phone, decline)};
static const rv_text_id elsewhere_buttons[] = {RV_TEXT(ok), RV_TEXT(phone, decline)};
static const rv_text_id talking_buttons[] = {RV_TEXT(phone, end)};

const struct rv_screen phone_screens[PHONE_SCREENS] = {
    RV_SCREEN_DIALOG("ringing", RV_TEXT(phone, incoming), RV_TEXT(phone, unknown), 0, ringing_buttons,
                     ringing_chosen, .title_text = title, .dialog.message_text = who,
                     .dialog.detail_text = more, .closed = closed),
    RV_SCREEN_DIALOG("elsewhere", RV_TEXT(phone, incoming), RV_TEXT(phone, unknown), 0, elsewhere_buttons,
                     elsewhere_chosen, .title_text = title, .dialog.message_text = who,
                     .dialog.detail_text = more_elsewhere, .closed = closed),
    RV_SCREEN_DIALOG("talking", RV_TEXT(phone, active), RV_TEXT(phone, unknown), 0, talking_buttons,
                     talking_chosen, .title_text = title, .dialog.message_text = who,
                     .dialog.detail_text = more, .closed = closed),
};

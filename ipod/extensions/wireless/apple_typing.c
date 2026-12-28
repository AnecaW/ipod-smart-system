/* SPDX-License-Identifier: GPL-3.0-only */

/* Opens Apple's own Search screen over what typing.c has. The screen, its strip
 * of letters and its list are Apple's. They ask the search service for the text
 * and the results, and tell it what was typed: while our screen is open, a copy
 * of that service's table of methods answers instead. A copy of the
 * controller's table belongs to our screen alone and hears which row was
 * chosen.
 *
 * For a line of text the strip gets another alphabet, with small letters,
 * digits and signs, and typing.c hears its keys. */

#include "apple.h"
#include "rv_libc.h"
#include "rv_media.h"
#include "rv_ui.h"
#include "state.h"
#include "typing.h"

enum { LINGER_MS = 1000 /* the screen still draws while it slides out */ };

static uint32_t service_table[(APPLE_TABLE_HEAD + SEARCH_SERVICE_TABLE_BYTES) / 4];
static uint32_t controller_table[(APPLE_TABLE_HEAD + SEARCH_CONTROLLER_TABLE_BYTES) / 4];
static const uint32_t *apples_service, *apples_controller;
static uint8_t *screen; /* our controller, NULL for none */
static uint8_t apples_opening;
static struct rv_timer *lingering;
static uint8_t *strip;         /* while it has our alphabet */
static void *apples_alphabet;

#define APPLES(table, method, type) ((type)(table)[(method) / 4])

static uint8_t *service(void)
{
    return SearchService_Instance;
}

/* Apple's words, with what they leave open filled in. */
static const char *words(uint32_t id, const char *value)
{
    static char out[160];
    const char *from = ResourceService_GetString(UI_GetResourceService(), id);
    uint32_t at = 0;
    while (*from && at < sizeof out - 1) {
        if (from[0] == '%' && from[1] && value) {
            while (*value && at < sizeof out - 1)
                out[at++] = *value++;
            from += 2;
            value = NULL;
        } else {
            out[at++] = *from++;
        }
    }
    out[at] = 0;
    return out;
}

static const char *title(void)
{
    char number[12];
    uint32_t count = typing_count();
    if (typing_title())
        return typing_title();
    if (!count)
        return words(SEARCH_TITLE_STRING, NULL);
    rv_format_number(number, sizeof number, count);
    return words(SEARCH_COUNT_STRING, number);
}

static const char *results(void)
{
    if (typing_title())
        return typing_text();
    return *typing_text() ? words(SEARCH_RESULTS_STRING, typing_text())
                          : words(SEARCH_NOTHING_STRING, NULL);
}

/* What the service answers ------------------------------------------------------------- */

static uint32_t service_property(void *model, uint32_t type, uint32_t property, uint32_t *out)
{
    typedef uint32_t (*method)(void *, uint32_t, uint32_t, uint32_t *);
    switch (property) {
    case PROPERTY_SEARCH_TITLE:
        *out = (uint32_t)title();
        return 1;
    case PROPERTY_SEARCH_TEXT:
        *out = (uint32_t)typing_text();
        return 1;
    case PROPERTY_SEARCH_RESULTS:
        *out = (uint32_t)results();
        return 1;
    case PROPERTY_SEARCH_ROW:
        *out = typing_count();
        return type == Property_Count;
    default:
        return APPLES(apples_service, SEARCH_SERVICE_PROPERTY, method)(model, type, property, out);
    }
}

static uint32_t service_indexed(void *model, uint32_t type, uint32_t property, uint32_t index,
                                uint32_t *out)
{
    const char *detail, *text = "";
    enum stock_picture picture;
    (void)model;
    if (type == Property_String)
        text = typing_row(index, &detail, &picture);
    switch (property) {
    case PROPERTY_SEARCH_ROW:
        *out = (uint32_t)text;
        return type == Property_String;
    case PROPERTY_SEARCH_DETAIL:
        *out = (uint32_t)detail;
        return type == Property_String;
    case PROPERTY_SEARCH_PICTURE:
        if (type != Property_Bitmap)
            return 0;
        typing_row(index, &detail, &picture);
        *out = apple_stock_picture(picture);
        return *out != 0;
    default:
        return 0;
    }
}

static uint32_t service_set(void *model, uint32_t type, uint32_t property, const char *text,
                            uint32_t bytes)
{
    typedef uint32_t (*method)(void *, uint32_t, uint32_t, const char *, uint32_t);
    if (type != Property_String || property != PROPERTY_SEARCH_TEXT)
        return APPLES(apples_service, SEARCH_SERVICE_SET, method)(model, type, property, text,
                                                                  bytes);
    typing_typed(text);
    return 1;
}

static void put_service_back(void)
{
    if (apples_service)
        RV_FIELD(service(), 0, const uint32_t *) = apples_service;
}

/* The strip ---------------------------------------------------------------------------------- */

static uint32_t alphabet_keys(void *alphabet)
{
    (void)alphabet;
    return typing_keys();
}

/* The strip's two functions that need a key's text ask for the key and look
 * its text up in their next instruction. Apple's list has no text for ours, so
 * the answer to them is the text, and they go on behind that instruction. */
__attribute__((used)) static uint64_t key_or_text(void *alphabet, uint32_t index, uint32_t from)
{
    (void)alphabet;
    uint32_t key = typing_key_at(index);
    if (from != STRIP_MEASURES && from != STRIP_DRAWS)
        return key;
    return (uint32_t)typing_key_text(key) | (uint64_t)4 << 32;
}

__attribute__((naked)) static uint32_t alphabet_key(void *alphabet __attribute__((unused)),
                                                    uint32_t index __attribute__((unused)))
{
    __asm__("push {r4, lr}\n"
            "mov r2, lr\n"
            "bl key_or_text\n"
            "pop {r4, lr}\n"
            "add lr, lr, r1\n"
            "bx lr");
}

/* Apple's table of an alphabet with our two answers; its first word is no
 * method, and the second frees an object, which this one is not. */
static const void *const alphabet_table[] = {NULL, NULL, alphabet_keys, alphabet_key};
static const void *const *alphabet = alphabet_table;

void apple_typing_letters(void)
{
    if (!strip)
        return;
    RV_FIELD(strip, STRIP_FIRST, uint32_t) = 0;
    RV_FIELD(strip, STRIP_LAST, uint32_t) = typing_keys();
    RV_FIELD(strip, STRIP_FROM_LEFT, uint8_t) = 1;
    Keyboard_Select(strip, (int)typing_first_key(), 0);
}

static void give_alphabet(void)
{
    void *view = SelectionModel_FindView(UI_GetSelectionModel(), SEARCH_STRIP_VIEW);
    void *holder = view ? Object_GetInterface(view, STRIP_INTERFACE) : NULL;
    uint8_t *keys = holder ? RV_FIELD(holder, STRIP_KEYBOARD, uint8_t *) : NULL;
    if (strip || !typing_title() || !keys)
        return;
    apples_alphabet = RV_FIELD(keys, STRIP_ALPHABET, void *);
    if (RV_FIELD(apples_alphabet, 0, uint32_t) != ALPHABET_TABLE)
        return;
    RV_FIELD(keys, STRIP_ALPHABET, const void *) = &alphabet;
    strip = keys;
    apple_typing_letters();
}

static void take_alphabet(void)
{
    uint8_t *keys = strip;
    if (!keys)
        return;
    strip = NULL;
    RV_FIELD(keys, STRIP_ALPHABET, void *) = apples_alphabet;
    Keyboard_Select(keys, 0, 0);
}

/* What the controller hears --------------------------------------------------------------- */

static void linger_over(void *arg)
{
    (void)arg;
    lingering = NULL;
    if (screen)
        return;
    put_service_back();
    typing_closed();
}

static uint32_t activate(void *controller, uint32_t opening)
{
    typedef uint32_t (*method)(void *, uint32_t);
    uint32_t result =
        APPLES(apples_controller, SEARCH_CONTROLLER_ACTIVATE, method)(controller, opening);
    give_alphabet();
    return result;
}

/* Keys of our own alphabet: Apple's code knows only its own. */
static uint32_t hear(void *controller, void *event)
{
    typedef uint32_t (*method)(void *, void *);
    const uint8_t *key = typing_title() && RV_FIELD(event, EVENT_KIND, uint32_t) == EVENT_KEY
                             ? Object_GetInterface(event, KEY_INTERFACE)
                             : NULL;
    if (!key)
        return APPLES(apples_controller, SEARCH_CONTROLLER_HEAR, method)(controller, event);
    uint32_t code = RV_FIELD(key, KEY_CODE, uint32_t), what = RV_FIELD(key, KEY_WHAT, uint32_t);
    if (what == KEY_WENT_UP)
        typing_pressed(code);
    else if (what == KEY_IS_HELD)
        typing_held(code, RV_FIELD(key, KEY_BUTTON, uint8_t) == BUTTON_CENTER);
    return 1;
}

static uint32_t hear_named(void *controller, void *event)
{
    typedef uint32_t (*method)(void *, void *);
    const char *name; /* all there is in a CppString */
    ScreenController_NameEvent(&name, controller, event);
    int turns = typing_title() && !strcmp(name, "button.playpause.up");
    CppString_Destroy(&name);
    if (!turns)
        return APPLES(apples_controller, SEARCH_CONTROLLER_EVENT, method)(controller, event);
    typing_turn();
    return 1;
}

static void delete_controller(void *controller)
{
    typedef void (*method)(void *);
    if (controller == screen) {
        screen = NULL;
        take_alphabet();
        typing_left();
        RV_FIELD(service(), SEARCH_SERVICE_OPENING, uint8_t) = apples_opening;
        lingering = rv_timer_start(self, LINGER_MS, 0, linger_over, NULL);
        if (!lingering)
            linger_over(NULL);
    }
    APPLES(apples_controller, SEARCH_CONTROLLER_DELETE, method)(controller);
}

static uint32_t select_row(void *controller, int row, int again)
{
    (void)controller;
    (void)again;
    if (row >= 0)
        typing_chosen((uint32_t)row);
    return 1;
}

static uint32_t play_row(void *controller, int row)
{
    (void)controller;
    if (row >= 0)
        typing_play((uint32_t)row);
    return 1;
}

/* These rows do not fit the On-The-Go playlist. */
static uint32_t add_row(void *controller, int row)
{
    (void)controller;
    (void)row;
    return 1;
}

/* Menu puts the letters away when there is something under them. */
static uint32_t menu_on_letters(void *controller)
{
    uint32_t name;
    if (!*typing_text() || !typing_count()) {
        ScreenController_PopSelf(controller, 0x10);
        return 1;
    }
    CppString_Init(&name, "HideKeyboard");
    UI_EmitControllerEvent(controller, &name);
    CppString_Destroy(&name);
    return 1;
}

/* Opening ------------------------------------------------------------------------------------ */

static void answer(uint32_t *copy, uint32_t method, void *function)
{
    copy[(APPLE_TABLE_HEAD + method) / 4] = (uint32_t)function;
}

/* 0 when another extension has a table of its own there. */
static int build_tables(void *controller)
{
    const uint32_t *ours = service_table + APPLE_TABLE_HEAD / 4;
    if (!service() || RV_FIELD(controller, 0, uint32_t) != SEARCH_CONTROLLER_TABLE ||
        (RV_FIELD(service(), 0, uint32_t) != SEARCH_SERVICE_TABLE &&
         RV_FIELD(service(), 0, const uint32_t *) != ours))
        return 0;
    if (!apples_service) {
        apples_service = (const uint32_t *)SEARCH_SERVICE_TABLE;
        apples_controller = (const uint32_t *)SEARCH_CONTROLLER_TABLE;
        memcpy(service_table, (const uint8_t *)apples_service - APPLE_TABLE_HEAD,
               sizeof service_table);
        memcpy(controller_table, (const uint8_t *)apples_controller - APPLE_TABLE_HEAD,
               sizeof controller_table);
        answer(service_table, SEARCH_SERVICE_PROPERTY, service_property);
        answer(service_table, SEARCH_SERVICE_INDEXED, service_indexed);
        answer(service_table, SEARCH_SERVICE_SET, service_set);
        answer(controller_table, SEARCH_CONTROLLER_DELETE, delete_controller);
        answer(controller_table, SEARCH_CONTROLLER_HEAR, hear);
        answer(controller_table, SEARCH_CONTROLLER_ACTIVATE, activate);
        answer(controller_table, SEARCH_CONTROLLER_EVENT, hear_named);
        answer(controller_table, SEARCH_CONTROLLER_SELECT_ROW, select_row);
        answer(controller_table, SEARCH_CONTROLLER_ADD_ROW, add_row);
        answer(controller_table, SEARCH_CONTROLLER_PLAY_ROW, play_row);
        answer(controller_table, SEARCH_CONTROLLER_MENU_ON_LETTERS, menu_on_letters);
    }
    RV_FIELD(service(), 0, const uint32_t *) = ours;
    return 1;
}

/* The way Music > Search opens it. */
int apple_typing_push(void)
{
    typedef void (*deleter)(void *);
    void *navigator = Navigator_Get();
    void *below = navigator ? RV_FIELD(navigator, Navigator_top_controller, void *) : NULL;
    if (screen || !below)
        return 0;
    void *controller = UI_CreateScreenController(UI_GetControllerRegistry(), SEARCH_SCREEN,
                                                 SEARCH_LAYOUT_LIST, Transition_Standard);
    if (!controller)
        return 0;
    if (!build_tables(controller)) {
        RV_METHOD(controller, SEARCH_CONTROLLER_DELETE, deleter)(controller);
        return 0;
    }
    rv_timer_cancel(self, &lingering);
    take_alphabet();
    RV_FIELD(controller, 0, const uint32_t *) = controller_table + APPLE_TABLE_HEAD / 4;
    screen = controller;
    apples_opening = RV_FIELD(service(), SEARCH_SERVICE_OPENING, uint8_t);
    RV_FIELD(service(), SEARCH_SERVICE_OPENING, uint8_t) = 1; /* with the letters up */
    rv_controller_push(below, controller);
    return 1;
}

void apple_typing_pop(void)
{
    if (screen)
        ScreenController_PopSelf(screen, 0x10);
}

void apple_typing_rows(void)
{
    Model_Notify(service(), Property_Count, PROPERTY_SEARCH_ROW);
    Model_Notify(service(), Property_String, PROPERTY_SEARCH_TITLE);
    Model_Notify(service(), Property_String, PROPERTY_SEARCH_RESULTS);
}

void apple_typing_text(void)
{
    Model_Notify(service(), Property_String, PROPERTY_SEARCH_TEXT);
    Model_Notify(service(), Property_String, PROPERTY_SEARCH_RESULTS);
}

/* What the first row has in the place of "Search" and its picture. */
const char *apple_typing_word(uint32_t id)
{
    return id == SEARCH_ROW_STRING ? typing_title() : NULL;
}

uint32_t apple_typing_picture(uint32_t id)
{
    return id == RES_Media_SearchProxy_Image && typing_title() ? RES_Media_DocumentsProxy_Image
                                                               : 0;
}

/* The module goes: its tables may not stay behind. */
void apple_typing_unload(void)
{
    take_alphabet();
    if (screen)
        RV_FIELD(screen, 0, const uint32_t *) = apples_controller;
    screen = NULL;
    put_service_back();
}

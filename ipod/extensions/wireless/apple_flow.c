/* SPDX-License-Identifier: GPL-3.0-only */

/* Opens Apple's own Cover Flow over a list of the Raspberry Pi. The screen,
 * its controller and the view with the covers are Apple's. They ask one model
 * for the albums of the library, and while one of our screens is open a copy
 * of that model's table of methods answers for the list instead. A second
 * copy, of the controller's table, belongs to our screens alone: it hears
 * their buttons before Apple's code does. A third, of the view's, gives the
 * covers their pictures before a frame is drawn. For Apple's albums a loader
 * reads those off the disk; here it finds no provider and has nothing to do.
 *
 * One Cover Flow is on top at a time, so the model answers for that one. */

#include "apple.h"
#include "flow.h"
#include "rv_libc.h"
#include "rv_media.h"
#include "rv_ui.h"
#include "state.h"

enum { SCREENS = 4 };

static uint32_t model_table[(APPLE_TABLE_HEAD + FLOW_MODEL_TABLE_BYTES) / 4];
static uint32_t controller_table[(APPLE_TABLE_HEAD + FLOW_CONTROLLER_TABLE_BYTES) / 4];
static uint32_t view_table[(APPLE_TABLE_HEAD + FLOW_VIEW_TABLE_BYTES) / 4];
static const uint32_t *apples_model, *apples_controller;

static struct {
    void *controller, *flow;
} screens[SCREENS];
static uint8_t *top; /* the controller of the screen on top, when it is ours */
static uint8_t opens; /* ... and its view does not have its covers yet */
static uint8_t bare;  /* the view made its covers anew, with Apple's picture on them */

#define APPLES(table, method, type) ((type)(table)[(method) / 4])

static void answer(uint32_t *copy, uint32_t method, void *function)
{
    copy[(APPLE_TABLE_HEAD + method) / 4] = (uint32_t)function;
}

static uint8_t *view(void)
{
    return top ? RV_FIELD(top, FLOW_CONTROLLER_VIEW, uint8_t *) : NULL;
}

int apple_flow_index(void)
{
    uint8_t *covers = view();
    return covers ? (int)RV_FIELD(covers, FLOW_VIEW_CURRENT, uint32_t) : -1;
}

/* What the model answers ------------------------------------------------------- */

static uint32_t model_property(void *model, uint32_t type, uint32_t property, uint32_t *out)
{
    typedef uint32_t (*method)(void *, uint32_t, uint32_t, uint32_t *);
    int index = apple_flow_index();
    if (flow_active())
        switch (property) {
        case PROPERTY_FLOW_TITLE:
            /* The view asks right before it makes its covers. It still stands
             * where another screen left it. */
            if (opens && view())
                RV_FIELD(view(), FLOW_VIEW_CURRENT, uint32_t) = flow_place();
            opens = 0;
            bare = 1;
            *out = flow_count();
            return 1;
        case PROPERTY_FLOW_SONG:
        case PROPERTY_FLOW_LENGTH:
            *out = flow_back_count();
            return 1;
        case PROPERTY_FLOW_TITLE_NOW:
            *out = (uint32_t)(index < 0 ? "" : flow_title((uint32_t)index));
            return 1;
        case PROPERTY_FLOW_DETAIL_NOW:
            *out = (uint32_t)(index < 0 ? "" : flow_detail((uint32_t)index));
            return 1;
        default:
            break;
        }
    return APPLES(apples_model, FLOW_MODEL_PROPERTY, method)(model, type, property, out);
}

static uint32_t model_indexed(void *model, uint32_t type, uint32_t property,
                                     uint32_t index, uint32_t *out)
{
    typedef uint32_t (*method)(void *, uint32_t, uint32_t, uint32_t, uint32_t *);
    if (flow_active())
        switch (property) {
        case PROPERTY_FLOW_TITLE:
            *out = (uint32_t)flow_title(index);
            return 1;
        case PROPERTY_FLOW_DETAIL:
            *out = (uint32_t)flow_detail(index);
            return 1;
        case PROPERTY_FLOW_SONG:
            *out = (uint32_t)flow_back_title(index);
            return 1;
        case PROPERTY_FLOW_LENGTH:
            *out = (uint32_t)flow_back_detail(index);
            return 1;
        case PROPERTY_FLOW_MARK:
            *out = 0;
            return 1;
        default:
            return 0;
        }
    return APPLES(apples_model, FLOW_MODEL_INDEXED_PROPERTY,
                  method)(model, type, property, index, out);
}

/* A cover turns: Apple reads the songs of the album here. */
static void model_select(void *model, int album)
{
    typedef void (*method)(void *, int);
    if (flow_active()) {
        apple_flow_back();
        apple_flow_texts();
        return;
    }
    APPLES(apples_model, FLOW_MODEL_SELECT, method)(model, album);
}

static void model_play(void *model, int album, int song, uint32_t select)
{
    typedef void (*method)(void *, int, int, uint32_t);
    if (flow_active()) {
        flow_started((uint32_t)album, (uint32_t)song);
        return;
    }
    APPLES(apples_model, FLOW_MODEL_PLAY, method)(model, album, song, select);
}

/* The pictures of the covers ------------------------------------------------------ */

static uint32_t cover_index(const uint8_t *cover)
{
    return RV_FIELD(cover, FLOW_COVER_INDEX, uint32_t);
}

static uint8_t *first_cover(uint8_t *covers)
{
    return RV_FIELD(covers, FLOW_VIEW_COVERS, uint8_t *);
}

static uint8_t *next_cover(uint8_t *cover)
{
    return RV_FIELD(cover, FLOW_COVER_NEXT, uint8_t *);
}

/* Its own, or Apple's for one without. */
static void give_picture(uint8_t *cover)
{
    const void *pixels = flow_cover(cover_index(cover));
    if (!pixels)
        pixels = (const uint8_t *)ResourceService_GetResource(
                     UI_GetResourceService(), Resource_BMap, RES_CoverFlow_Proxy_Image) +
                 BMAP_HEADER_BYTES;
    CoverFlowPicture_Set(RV_FIELD(cover, FLOW_COVER_PICTURE, void *), pixels, FLOW_COVER_EDGE, 1);
}

/* A frame. Apple's code begins one with the covers that come in at the sides;
 * they have come in and have their pictures when it gets there. */
static void draw(uint8_t *covers)
{
    typedef void (*method)(void *);
    if (flow_active() && RV_FIELD(covers, FLOW_VIEW_CHANGED, uint8_t)) {
        uint8_t *cover;
        if (bare)
            for (cover = first_cover(covers); cover; cover = next_cover(cover))
                give_picture(cover);
        bare = 0;
        if (!RV_FIELD(covers, FLOW_VIEW_HOLDS, uint8_t) && first_cover(covers)) {
            CoverFlowView_Tidy(covers + FLOW_VIEW_COVERS);
            while ((cover = CoverFlowView_NextLeft(covers + FLOW_VIEW_COVERS, 0)))
                give_picture(cover);
            while ((cover = CoverFlowView_NextRight(covers + FLOW_VIEW_COVERS, 0)))
                give_picture(cover);
        }
    }
    RV_FIELD(FLOW_VIEW_TABLE, FLOW_VIEW_DRAW, method)(covers);
}

static void take_view(void)
{
    uint8_t *covers = view();
    if (!covers || RV_FIELD(covers, 0, uint32_t) != FLOW_VIEW_TABLE)
        return;
    memcpy(view_table, (const uint8_t *)FLOW_VIEW_TABLE - APPLE_TABLE_HEAD, sizeof view_table);
    answer(view_table, FLOW_VIEW_DRAW, draw);
    RV_FIELD(covers, 0, const uint32_t *) = view_table + APPLE_TABLE_HEAD / 4;
    /* On the way back to this screen Apple's code reads its covers at once. */
    RV_FIELD(covers, FLOW_VIEW_READS, uint8_t) = 0;
}

static void leave_view(void)
{
    uint8_t *covers = view();
    if (covers && RV_FIELD(covers, 0, const uint32_t *) == view_table + APPLE_TABLE_HEAD / 4)
        RV_FIELD(covers, 0, uint32_t) = FLOW_VIEW_TABLE;
}

/* What the controller hears ----------------------------------------------------- */

static void *flow_of(const void *controller)
{
    for (unsigned i = 0; i < SCREENS; i++)
        if (screens[i].controller == controller)
            return screens[i].flow;
    return NULL;
}

static uint32_t activate(uint8_t *controller, uint32_t opening)
{
    typedef uint32_t (*method)(void *, uint32_t);
    flow_entered(flow_of(controller));
    top = controller;
    opens = opening != 0;
    uint32_t result =
        APPLES(apples_controller, FLOW_CONTROLLER_ACTIVATE, method)(controller, opening);
    take_view();
    apple_flow_texts();
    return result;
}

static uint32_t deactivate(uint8_t *controller, uint32_t closing)
{
    typedef uint32_t (*method)(void *, uint32_t);
    if (top == controller) {
        leave_view();
        top = NULL;
        flow_covered();
    }
    return APPLES(apples_controller, FLOW_CONTROLLER_DEACTIVATE, method)(controller, closing);
}

static void put_model_back(void)
{
    if (!apples_model)
        return;
    for (unsigned i = 0; i < SCREENS; i++)
        if (screens[i].controller)
            return;
    RV_FIELD(CoverFlowModel_Get(), 0, const uint32_t *) = apples_model;
}

static void delete_controller(uint8_t *controller)
{
    typedef void (*method)(void *);
    void *flow = flow_of(controller);
    if (top == controller)
        top = NULL;
    APPLES(apples_controller, FLOW_CONTROLLER_DELETE, method)(controller);
    for (unsigned i = 0; i < SCREENS; i++)
        if (screens[i].controller == controller)
            screens[i].controller = screens[i].flow = NULL;
    if (flow)
        flow_closed(flow);
    put_model_back();
}

static int back_row(void)
{
    typedef int (*method)(void *);
    void *selection = UI_GetSelectionModel();
    return RV_METHOD(selection, SelectionModel_current_index_method, method)(selection);
}

static void emit(void *controller, const char *name)
{
    uint32_t string;
    CppString_Init(&string, name);
    UI_EmitControllerEvent(controller, &string);
    CppString_Destroy(&string);
}

static int begins(const char *text, const char *with)
{
    while (*with)
        if (*text++ != *with++)
            return 0;
    return 1;
}

/* 1 for Apple's code to run what the layout binds to the event. Its action and
 * its change of layout come as one, so a row that is not a song has to be
 * caught before both. */
static int heard(uint8_t *controller, const char *name)
{
    uint32_t layout = RV_FIELD(controller, FLOW_CONTROLLER_LAYOUT, uint32_t);
    int index = apple_flow_index();
    if (index < 0)
        return 1;
    if (!strcmp(name, "controller.LeaveFlowAnimationEnded"))
        return flow_left();
    if (flow_changes() && !begins(name, "controller."))
        return 0;
    if (layout == RES_CoverFlow_Screen_Default) {
        if (!strcmp(name, "button.menu.up"))
            return flow_menu();
        if (!strcmp(name, "button.select.up"))
            return flow_select((uint32_t)index);
        if (!strcmp(name, "button.playpause.up") || !strcmp(name, "remote.playpause.up")) {
            if (flow_play((uint32_t)index))
                emit(controller, "CoverflowPlayAlbum"); /* as Apple's own handler does */
            return 0;
        }
    } else if (layout == RES_CoverFlow_Screen_Backside) {
        int row = back_row();
        if (!strcmp(name, "list.pid.229443050.chosen"))
            return row >= 0 && flow_back_select((uint32_t)row);
        if (!strcmp(name, "button.playpause.up"))
            return row >= 0 && flow_back_play((uint32_t)row);
    }
    return 1;
}

/* The end of a turn and the like, which the view tells of. Swallowed it goes
 * to Apple's code without its name, since that counts those that wait. */
static uint32_t raised(uint8_t *controller, uint8_t *what)
{
    typedef uint32_t (*method)(void *, void *);
    uint8_t *payload = RV_FIELD(what, EVENT_PAYLOAD, uint8_t *);
    const char *name = RV_FIELD(payload, RAISED_NAME, const char *);
    if (!heard(controller, name))
        RV_FIELD(payload, RAISED_NAME, const char *) = "";
    uint32_t result = APPLES(apples_controller, FLOW_CONTROLLER_RAISED, method)(controller, what);
    RV_FIELD(payload, RAISED_NAME, const char *) = name;
    return result;
}

static uint32_t event(uint8_t *controller, void *what)
{
    typedef uint32_t (*method)(void *, void *);
    const char *name; /* all there is in a CppString */
    ScreenController_NameEvent(&name, controller, what);
    int go_on = heard(controller, name);
    CppString_Destroy(&name);
    if (!go_on)
        return 1;
    return APPLES(apples_controller, FLOW_CONTROLLER_EVENT, method)(controller, what);
}

/* Opening ---------------------------------------------------------------------------- */

/* 0 when another extension has a table of its own there. */
static int build_tables(void *controller)
{
    void *model = CoverFlowModel_Get();
    const uint32_t *ours = model_table + APPLE_TABLE_HEAD / 4;
    if (!model || RV_FIELD(controller, 0, uint32_t) != FLOW_CONTROLLER_TABLE ||
        (RV_FIELD(model, 0, uint32_t) != FLOW_MODEL_TABLE &&
         RV_FIELD(model, 0, const uint32_t *) != ours))
        return 0;
    if (!apples_model) {
        apples_model = RV_FIELD(model, 0, const uint32_t *);
        apples_controller = RV_FIELD(controller, 0, const uint32_t *);
        memcpy(model_table, (const uint8_t *)apples_model - APPLE_TABLE_HEAD, sizeof model_table);
        memcpy(controller_table, (const uint8_t *)apples_controller - APPLE_TABLE_HEAD,
               sizeof controller_table);
        answer(model_table, FLOW_MODEL_PROPERTY, model_property);
        answer(model_table, FLOW_MODEL_INDEXED_PROPERTY, model_indexed);
        answer(model_table, FLOW_MODEL_SELECT, model_select);
        answer(model_table, FLOW_MODEL_PLAY, model_play);
        answer(controller_table, FLOW_CONTROLLER_DELETE, delete_controller);
        answer(controller_table, FLOW_CONTROLLER_ACTIVATE, activate);
        answer(controller_table, FLOW_CONTROLLER_DEACTIVATE, deactivate);
        answer(controller_table, FLOW_CONTROLLER_RAISED, raised);
        answer(controller_table, FLOW_CONTROLLER_EVENT, event);
    }
    RV_FIELD(model, 0, const uint32_t *) = ours;
    return 1;
}

/* The way Music > Cover Flow opens it. */
int apple_flow_push(void *flow)
{
    typedef void (*deleter)(void *);
    void *navigator = Navigator_Get();
    void *below = navigator ? RV_FIELD(navigator, Navigator_top_controller, void *) : NULL;
    unsigned place = 0;
    while (place < SCREENS && screens[place].controller)
        place++;
    if (!below || place == SCREENS)
        return 0;
    void *controller = UI_CreateScreenController(UI_GetControllerRegistry(), RES_CoverFlow_Screen,
                                                 RES_CoverFlow_Screen_DefaultNoTextNoStatusBar,
                                                 Transition_Standard);
    if (!controller)
        return 0;
    if (!build_tables(controller)) {
        RV_METHOD(controller, FLOW_CONTROLLER_DELETE, deleter)(controller);
        return 0;
    }
    RV_FIELD(controller, 0, const uint32_t *) = controller_table + APPLE_TABLE_HEAD / 4;
    screens[place].controller = controller;
    screens[place].flow = flow;
    rv_controller_push(below, controller);
    return 1;
}

/* The module goes: its tables may not stay behind. */
void apple_flow_unload(void)
{
    leave_view();
    for (unsigned i = 0; i < SCREENS; i++)
        if (screens[i].controller) {
            RV_FIELD(screens[i].controller, 0, const uint32_t *) = apples_controller;
            screens[i].controller = screens[i].flow = NULL;
        }
    top = NULL;
    put_model_back();
}

/* Changes under an open screen ----------------------------------------------------------- */

static void notify(uint32_t type, uint32_t property)
{
    Model_Notify(CoverFlowModel_Get(), type, property);
}

void apple_flow_texts(void)
{
    notify(Property_String, PROPERTY_FLOW_TITLE_NOW);
    notify(Property_String, PROPERTY_FLOW_DETAIL_NOW);
}

void apple_flow_back(void)
{
    notify(Property_Count, PROPERTY_FLOW_SONG);
}

/* A cover's picture has come. */
void apple_flow_cover(uint32_t index)
{
    uint8_t *covers = view();
    if (!covers)
        return;
    for (uint8_t *cover = first_cover(covers); cover; cover = next_cover(cover))
        if (cover_index(cover) == index)
            give_picture(cover);
    RV_FIELD(covers, FLOW_VIEW_CHANGED, uint8_t) = 1;
}

void apple_flow_covers(void)
{
    uint8_t *covers = view();
    if (!covers)
        return;
    uint32_t count = flow_count(), before = RV_FIELD(covers, FLOW_VIEW_COUNT, uint32_t);
    if (count < before) { /* covers that are drawn may be gone */
        CoverFlowView_Empty(covers + FLOW_VIEW_COVERS);
        CoverFlowView_Fill(covers);
        return;
    }
    RV_FIELD(covers, FLOW_VIEW_COUNT, uint32_t) = count;
    RV_FIELD(covers, FLOW_VIEW_CHANGED, uint8_t) = 1;
}

/* Runs what the layout `in` binds to a button, past our own ears. */
static void press(uint32_t in, const char *button)
{
    uint32_t string;
    if (!top || RV_FIELD(top, FLOW_CONTROLLER_LAYOUT, uint32_t) != in)
        return;
    CppString_Init(&string, button);
    ScreenController_RunNamed(top, &string, 0, NULL);
    CppString_Destroy(&string);
}

void apple_flow_turn(void)
{
    press(RES_CoverFlow_Screen_Default, "button.select.up");
}

void apple_flow_turn_back(void)
{
    press(RES_CoverFlow_Screen_Backside, "button.menu.up");
}

int apple_flow_moves(void)
{
    uint8_t *covers = view();
    return covers && CoverFlowView_Moves(covers + FLOW_VIEW_COVERS);
}

void apple_flow_leave(void)
{
    uint8_t *covers = view();
    if (covers)
        CoverFlowView_Leave(covers);
}

void apple_flow_refill(uint32_t index)
{
    uint8_t *covers = view();
    if (!covers)
        return;
    CoverFlowView_Empty(covers + FLOW_VIEW_COVERS);
    RV_FIELD(covers, FLOW_VIEW_CURRENT, uint32_t) = index;
    CoverFlowView_Fill(covers);
    apple_flow_texts();
    Model_Notify(UI_GetResourceService(), Property_String, FLOW_TITLE_STRING);
}

/* Hooks -------------------------------------------------------------------------------------- */

/* The title of the bar above the covers. */
const char *apple_flow_word(uint32_t id)
{
    return id == FLOW_TITLE_STRING && flow_active() ? flow_name() : NULL;
}

/* The loader gets nothing to read, as for a library without albums: the covers
 * of the library are not on the screen, and the disk stays asleep. */
uint32_t apple_flow_on_provider(uint32_t kind, uint32_t selector, const void *next)
{
    return flow_active() && selector == FLOW_ALBUM_COVERS
               ? 0 : rv_hook_next(next, kind, selector, 0, 0, 0, 0);
}

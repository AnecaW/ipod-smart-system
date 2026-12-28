/* SPDX-License-Identifier: GPL-3.0-only */

/* A computer that takes the iPod's disk configuration makes Apple's code ask
 * the app for disk mode. That request is held here until the extension has
 * chosen; the computer waits for the disk meanwhile. Everything runs on the UI
 * task. See port_own.h for where this comes from. */

#include "apple.h"
#include "port_own.h"
#include "rv_libc.h"
#include "rv_sites.h"
#include "rv_ui.h"
#include "state.h"

enum {
    TICK_MS = 100,
    /* A computer that answers no more while the cable stays in: shorter waits,
     * after a restart or while macOS asks to allow the iPod, keep it. */
    GONE_TICKS = 300,
    /* Apple's loop that does not run while the function should be on it; after
     * a restart it takes a moment to begin. */
    STOPPED_TICKS = 5,
    RESTART_MS = 500, /* how long the computer sees the iPod gone */
    UNLOAD_TRIES = 8,
    USB_ROLE = 1, /* the role of Apple's USB device task */
    HID_INTERFACE = 3,
};

/* LEFT: the computer went, or its cable, and Apple's disk mode goes on without. */
static enum { READY, REQUESTED, ASKING, DISK, CHARGE, FUNCTION, LEFT } stage;
static void (*watcher)(enum rv_usb_event event);
static struct rv_timer *ticking, *changing;
static uint8_t held, taken;
static uint8_t was_disk, ejected; /* the computer had the disk, and gave it back */
static uint16_t missing;

/* Apple's USB */

static void *device(void)
{
    return RV_FIELD(USBDeviceState, USBDeviceState_device, void *);
}

/* A car or another accessory has the connection. */
static int accessory_there(void)
{
    void *usb = device();
    void *hid = usb ? RV_FIELD(usb, USBDevice_interfaces + 4 * HID_INTERFACE, void *) : NULL;
    return hid && RV_FIELD(hid, USBHID_active, uint8_t);
}

static int cable_in(void)
{
    void *manager = USBRoleManager_instance;
    return manager && RV_FIELD(manager, USBRoleManager_role, uint8_t) == USB_ROLE;
}

static int computer_there(void)
{
    void *usb = device();
    return usb && cable_in() &&
           USBController_IsSessionValid(RV_FIELD(usb, USBDevice_controller, void *));
}

static void *device_task(void)
{
    void *manager = USBRoleManager_instance;
    void **clients = manager ? RV_FIELD(manager, USBRoleManager_clients, void **) : NULL;
    void *task = clients ? clients[USB_ROLE] : NULL;
    return task && RV_FIELD(task, 0, uint32_t) == ADDR_USBDeviceTask_vtable ? task : NULL;
}

static int disk_mode(void)
{
    return App && RV_FIELD(App, App_disk_mode_state, uint8_t) != DiskModeState_Idle;
}

/* Apple's loop runs from the cable that comes in until it goes, which it may
 * notice two seconds late, or until it is told to stop. What the computer gets
 * changes hands in between. A cable that came out and in again meanwhile has
 * started it once more. */
static void change(void *arg)
{
    void *task = device_task();
    (void)arg;
    if (own_function_loop_runs()) {
        if (task)
            USBDeviceTask_RequestStop(task);
        return; /* until the timer comes again */
    }
    rv_timer_cancel(self, &changing);
    own_function_change();
    if (!task || !cable_in())
        return;
    /* A stop asked of a loop that had ended by then would end this one. */
    RV_FIELD(USBDeviceState, USBDeviceState_stop_requested, volatile uint8_t) = 0;
    USBDeviceTask_Start(task);
}

static int begin_change(void)
{
    void *task = device_task();
    if (changing)
        return 1;
    changing = rv_timer_start(self, RESTART_MS, 1, change, NULL);
    if (changing && task && own_function_loop_runs())
        USBDeviceTask_RequestStop(task);
    return changing != NULL;
}

int own_restart(void)
{
    if (!App || disk_mode() || accessory_there() || !device_task() || !cable_in() || changing)
        return 0;
    return begin_change();
}

/* The request for the disk */

static void tick(void *arg);

static void run_request(void)
{
    held = 0;
    App_HandleDiskModeRequest(App);
}

/* A request that is not run leaves a mark that keeps Apple from asking for
 * the next computer. */
static void drop_request(void)
{
    if (held)
        RV_FIELD(DiskClient, DiskClient_request_posted, uint8_t) = 0;
    held = 0;
}

/* While Apple's disk mode still runs, as after a cable pulled without eject,
 * the request is Apple's. */
static int hold_request(void)
{
    if (watcher && (stage == READY || stage == LEFT)) {
        if (!ticking)
            ticking = rv_timer_start(self, TICK_MS, 1, tick, NULL);
        if (ticking) {
            stage = disk_mode() ? LEFT : REQUESTED;
            missing = 0;
        }
    }
    if (disk_mode() || !watcher || stage == READY || stage == DISK)
        return 0;
    held = 1;
    return 1;
}

/* It is one of the events the app hears. The app has a copy of its table of
 * methods while somebody watches. It is not there yet when extensions start,
 * but it is when the first message comes, and the cable may be in by then. */

static uint32_t app_table[(APPLE_TABLE_HEAD + APP_TABLE_BYTES) / 4];

static int hear(void *app, void *event)
{
    typedef int (*method)(void *, void *);
    if (RV_FIELD(event, EVENT_KIND, uint32_t) == EVENT_POSTED) {
        const uint8_t *posted = Object_GetInterface(event, POSTED_INTERFACE);
        const uint8_t *what = posted ? RV_FIELD(posted, EVENT_PAYLOAD, const uint8_t *) : NULL;
        if (what && RV_FIELD(what, POSTED_NAME, uint32_t) == SYSTEM_WANTS_DISK && hold_request())
            return 1;
    }
    return RV_FIELD(APP_TABLE, APP_HEAR, method)(app, event);
}

static void listen(void)
{
    taken = RV_FIELD(App, 0, uint32_t) != APP_TABLE; /* by another extension */
    if (taken)
        return;
    memcpy(app_table, (const uint8_t *)APP_TABLE - APPLE_TABLE_HEAD, sizeof app_table);
    app_table[(APPLE_TABLE_HEAD + APP_HEAR) / 4] = (uint32_t)hear;
    RV_FIELD(App, 0, const uint32_t *) = app_table + APPLE_TABLE_HEAD / 4;
}

static uint32_t on_message(uint32_t wait, uint32_t quit, const void *next);
static const struct rv_hook message_hook =
    RV_HOOK_FILTER(RV_SITE_UI_ProcessMessage_call, on_message);

static uint32_t on_message(uint32_t wait, uint32_t quit, const void *next)
{
    int there = App != NULL;
    if (there && watcher)
        listen();
    uint32_t result = rv_hook_next(next, wait, quit, 0, 0, 0, 0);
    if (there)
        rv_hook_unbind(self, &message_hook);
    return result;
}

static void stop_listening(void)
{
    rv_hook_unbind(self, &message_hook);
    if (App && RV_FIELD(App, 0, const uint32_t *) == app_table + APPLE_TABLE_HEAD / 4)
        RV_FIELD(App, 0, uint32_t) = APP_TABLE;
}

static void stop_ticking(void)
{
    if (ticking)
        rv_timer_stop(self, ticking);
    ticking = NULL;
}

/* The computer has gone, or may look again. */
static void end_function(void)
{
    own_function_disconnect();
    begin_change();
}

/* A Raspberry Pi that restarts while the iPod is its disk takes the power off
 * the cable for a moment. Apple then gives the disk to the next computer without
 * asking the app, and that one may eject it: somebody has to see it happen. */
static void look_after_disk(void)
{
    if (!disk_mode()) {
        stage = READY;
        stop_ticking();
    } else if (computer_there()) {
        stage = DISK;
        was_disk = 1;
        missing = 0;
    }
}

static void tick(void *arg)
{
    (void)arg;
    if (stage == READY || changing)
        return;
    if (stage == LEFT) {
        look_after_disk();
        return;
    }
    int there = stage == FUNCTION ? own_function_loop_runs() : computer_there();
    missing = there ? 0 : missing + 1;
    /* One that asks for the disk first and then for the accessory is a car. */
    int car = stage != FUNCTION && stage != DISK && accessory_there();
    if (!cable_in() || car || missing >= (stage == FUNCTION ? STOPPED_TICKS : GONE_TICKS)) {
        int told = stage != REQUESTED;
        missing = 0;
        was_disk = ejected = 0;
        if (stage == FUNCTION)
            end_function();
        drop_request();
        stage = disk_mode() ? LEFT : READY;
        if (stage == READY)
            stop_ticking();
        if (told)
            watcher(RV_USB_DISCONNECTED);
    } else if (stage == REQUESTED && !missing) {
        stage = ASKING;
        watcher(RV_USB_COMPUTER);
    } else if (stage == FUNCTION) {
        own_function_tick();
    } else if (stage == DISK && disk_mode()) {
        was_disk = 1;
    } else if (stage == DISK && was_disk && !missing) {
        /* Ejected with the cable in: a Raspberry Pi does that when it comes up
         * after the iPod became a disk. It is asked for once more. */
        was_disk = 0;
        ejected = 1;
        stage = ASKING;
        watcher(RV_USB_COMPUTER);
    }
}

int own_ejected(void)
{
    return ejected;
}

int own_watch(void (*event)(enum rv_usb_event event))
{
    if (event) {
        if (watcher)
            return RV_CONFLICT;
        int result = rv_hook_bind(self, &message_hook);
        if (result == RV_OK)
            watcher = event;
        return result;
    }
    if (!watcher)
        return RV_OK;
    int asks = held && App && (stage == REQUESTED || stage == ASKING);
    if (stage == FUNCTION)
        end_function();
    stop_ticking();
    watcher = NULL;
    stage = READY;
    if (asks)
        run_request();
    drop_request();
    stop_listening();
    return RV_OK;
}

int own_taken(void)
{
    return taken;
}

int own_select(enum rv_usb_mode mode)
{
    if (!watcher || stage != ASKING || !computer_there())
        return RV_NOT_BOUND;
    if (mode == RV_USB_FUNCTION) {
        int result = own_function_connect();
        if (result == RV_OK) {
            stage = FUNCTION;
            missing = 0;
            drop_request();
        }
        return result;
    }
    stage = mode == RV_USB_DISK ? DISK : CHARGE;
    if (mode == RV_USB_DISK && held && App)
        run_request();
    return RV_OK;
}

void own_let_go(void)
{
    if (stage != FUNCTION)
        return;
    end_function();
    stage = READY;
    drop_request();
    stop_ticking();
}

/* The timers stand still in here. */
void own_unload(void)
{
    for (int left = UNLOAD_TRIES; changing && left; left--) {
        Scheduler_YieldOrDelay(RESTART_MS);
        change(NULL);
    }
    rv_timer_cancel(self, &changing);
    own_function_unload();
}

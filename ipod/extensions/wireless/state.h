/* SPDX-License-Identifier: GPL-3.0-only */

/* What the extension knows of the Raspberry Pi and the screens over it.
 * Everything here is touched on the UI task alone. */

#ifndef STATE_H
#define STATE_H
#include "link.h"
#include "rv_api.h"
#include "rv_canvas.h"

extern rv_extension_handle self;

enum { KEY_MODE = 1, KEY_IN_MAIN_SPOTIFY = 3, KEY_IN_MAIN_MORNYE = 4, KEY_PHONE = 5 };
enum { MODE_AUTO, MODE_ALWAYS, MODE_OFF };

enum {
    NAME_BYTES = 64, NETWORKS = 24, DEVICES = 24, OUTPUTS = 8,
    PAGE = LINK_PAGE_ROWS, PAGES = 5,
    ART_EDGE = 128, /* what Apple's Cover Flow and Now Playing take */
};

struct network {
    uint16_t handle;
    uint8_t signal, security, flags;
    char name[34];
};
struct device {
    uint16_t handle;
    uint8_t class, flags, battery;
    char name[NAME_BYTES];
};

struct row {
    uint32_t item, art;
    uint8_t kind, flags, look, known, mark; /* a ROW_MARK_ */
    char title[NAME_BYTES], detail[NAME_BYTES];
};
struct page {
    int32_t index; /* the page of the list this holds, -1 for none */
    uint32_t used; /* for the least recently used */
    uint32_t asked_ms;
    struct row rows[PAGE];
};
/* One open list of the Raspberry Pi. */
struct level {
    uint32_t node, total, clock;
    uint8_t known, flags, failed, look;
    uint8_t screen; /* of browse_screens */
    uint32_t order; /* among the open lists, 0 when no list shows it */
    char title[NAME_BYTES];
    struct page pages[PAGES];
};

struct now {
    uint8_t state, service, repeat, shuffle, liking, mark; /* a LIKING_, a ROW_MARK_ */
    uint32_t item, art, position_ms, duration_ms, stamp_ms; /* position at stamp */
    uint16_t index, count;
    char title[128], artist[NAME_BYTES], album[NAME_BYTES], quality[40];
};

/* A place the sound can go to. */
struct output {
    uint32_t id;
    uint8_t kind, flags; /* an OUTPUT_ and ITEM_FLAG_CONNECTED for the one that has it */
    char name[NAME_BYTES];
};

struct state {
    uint8_t welcome; /* the versions agree and `capabilities` counts */
    uint8_t capabilities;
    char host[NAME_BYTES];
    uint8_t wifi_on, wifi_status, wifi_signal, wifi_scanning, wifi_known;
    uint8_t cable; /* the Raspberry Pi has the network by cable */
    char wifi_name[34], wifi_address[40];
    struct network networks[NETWORKS];
    uint8_t network_count;
    uint8_t bt_on, bt_scanning, bt_known;
    struct device devices[DEVICES];
    uint8_t device_count;
    uint8_t output, output_volume;
    struct output outputs[OUTPUTS];
    uint8_t output_count;
    char output_name[NAME_BYTES];
    char spotify_line[NAME_BYTES], mornye_line[NAME_BYTES], library_line[NAME_BYTES];
    struct now now;
};
extern struct state state;

/* model.c */
void model_reset(void);
void model_receive(uint8_t type, uint16_t id, struct reader *r);
/* Sends a request without a payload, or with one byte. */
uint16_t request(uint8_t type);
uint16_t request_u8(uint8_t type, uint8_t value);
uint32_t now_position(void);
/* The connections in the status bar: the network, and Bluetooth headphones. */
enum status_icon {
    STATUS_NONE, STATUS_WIFI_WEAK, STATUS_WIFI_GOOD, STATUS_WIFI_STRONG, STATUS_ETHERNET, STATUS_BLUETOOTH,
};
enum { STATUS_ICONS = 2 };
void status_tick(void);
void apple_status(const uint8_t wanted[STATUS_ICONS]); /* apple_status.c */
int linked(void); /* the Raspberry Pi answered */
/* Milliseconds since the extension started, read again by every poll. */
extern uint32_t clock_ms;

/* A picture on its way in or complete: a square BMap, its rows one after
 * another. */
struct art {
    uint32_t id;
    uint32_t received;
    uint8_t size; /* an ART_SIZE_ */
    uint8_t ready, asked;
    uint8_t used; /* the screen has taken it over */
    uint32_t *bmap;
    uint16_t *pixels;
};
/* Prepares `art` for `id`; a change drops what it held. Memory comes on the
 * first use. */
void art_want(struct art *art, uint32_t id);
void art_free(struct art *art);
/* The pictures EVT_ART_DATA fills, all of one ART_SIZE_; screens register
 * theirs while open. 0 when there are too many. */
int art_register(struct art *slots, uint32_t count, uint8_t size);
void art_unregister(struct art *slots);

/* browse.c */
struct level *level_open(uint32_t node, const char *title);
void level_free(struct level *level);
void level_receive(struct reader *r);
void level_failed(uint16_t id, uint8_t code, const char *text);
void level_changed(uint32_t node);
void browse_anew(void); /* the Raspberry Pi has numbered everything anew */
int in_spotify(void);   /* its menu is open, on top or below another list */
int in_mornye(void);    /* the servers are */
int in_phone(void);
struct row *level_row(struct level *level, uint32_t index);
/* Opens a node as a list that looks like one of Apple's, a LOOK_. */
void browse_open(uint32_t node, const char *title, uint8_t look);
void browse_refresh(void);
/* Opens the album or the artist of a song: an ITEM_ACTION_VIEW_. */
void browse_from(uint32_t song, uint8_t action);
/* An ITEM_ACTION_ that changes no screen; a failure is told. */
void item_act(uint32_t item, uint8_t action);
/* Has the Raspberry Pi keep a song or a list, or no longer: by its ROW_MARK_. */
void item_keep(uint32_t item, uint8_t mark, const char *title);
void level_answered(uint16_t id);
/* What Select does on a row, for the list and Cover Flow. */
void row_choose(struct level *level, uint32_t index);
/* Sends a MSG_SELECT or the like for a row: the request's id. */
uint16_t row_send(uint8_t type, struct level *level, uint32_t index);
/* Plays the song of a row; `album` is the row of its album when there is one.
 * 0 when the Raspberry Pi cannot be asked. */
int row_play(struct level *level, uint32_t index, const struct row *album);
enum { LOOKS = LOOK_VALUES + 1, SPOTIFY_MENU = 2 * LOOKS, PHONE_MENU, BROWSE_SCREENS };
extern const struct rv_screen browse_screens[BROWSE_SCREENS]; /* by LOOK_, twice, and those with a picture of their own */

/* wireless.c: the waiting screen, dialogs and the settings lists. */
void wait_for(uint16_t id, rv_text_id message, const char *detail);
void wait_result(uint16_t id, uint8_t code, const char *text);
void result_alert(uint8_t code, const char *text); /* what a RESULT_* means, in words */
void wait_node(uint16_t id, uint32_t node, const char *title, uint8_t look);
void wait_tick(void);
int wait_busy(void); /* a Select is still on its way */
void alert(rv_text_id title, const char *detail);
void alert_no_module(void); /* and why, when that is known */
int alert_shown(void);
/* Runs `fn` once the screen that is closing has gone. */
int later(void (*fn)(void *arg), void *arg); /* 0 without the memory for it */
void wireless_changed(void);
void wifi_came_on(void);
void bluetooth_came_on(void);
void pair_prompt(uint32_t code, const char *name, uint8_t about); /* a PROMPT_ */
void servers_open(const struct rv_context *ctx); /* Mornye: its servers, one below the other */
void server_form_open(void);
void server_pin(uint16_t id, uint32_t item, const char *name); /* the answer to request `id` */
void server_forget(uint32_t item, const char *name);
void downloads_forget(uint32_t item, const char *size);

/* code.c */
void code_receive(struct reader *r);
extern const struct rv_screen code_screen;

/* main.c */
void poll_faster(void); /* something is awaited: poll every 40 ms for a while */

/* platform.c: Apple's clock, player, settings and volume. */
uint32_t platform_microseconds(void); /* wraps after 71 minutes */
int platform_playing(void); /* a song of the iPod itself */
void platform_pause(void);
int platform_jack(void);           /* there is a plug in the headphone jack */
void platform_remote(uint8_t button); /* a REMOTE_: what the iPod's own button does */
uint32_t platform_shuffle(void); /* Settings > Shuffle, a SHUFFLE_ */
uint32_t platform_repeat(void);  /* Settings > Repeat, a REPEAT_ */
uint32_t platform_volume(void);
void platform_set_volume(uint32_t level);
void platform_go_home(void); /* to the Main Menu */
void platform_light(void);   /* the light goes on, as when somebody touches the wheel */

#endif

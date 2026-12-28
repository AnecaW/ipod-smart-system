/* SPDX-License-Identifier: GPL-3.0-only */

/* Functions, tables and offsets of Apple's 2.0.5 that apple_player.c, the other
 * apple_ files and port_own.c use and the SDK has no name for yet. An extension
 * runs on one firmware alone, and each table is compared before it is touched.
 *
 * The part about the player was found by the Extended_USB project, which has
 * it on an iPod. The part about Cover Flow was read from the code at the
 * addresses given, with the names of github.com/RepriseOS/reversing. */

#ifndef APPLE_H
#define APPLE_H
#include "osos-2.0.5.h"
#include "rv_api.h"

/* What C++ keeps before a table of methods. */
enum { APPLE_TABLE_HEAD = 16 };

/* Events -------------------------------------------------------------------- */

enum {
    EVENT_KIND = 0x4,
    EVENT_PAYLOAD = 0x8,
    EVENT_POSTED = 0x16,       /* a kind: something the system or a screen says */
    POSTED_INTERFACE = 0xf00,  /* of such an event */
    POSTED_NAME = 0x4,         /* in its payload */
    SYSTEM_WANTS_DISK = 0x63800003,

    /* The app, SystemUI: one for the life of the iPod. */
    APP_TABLE = 0x0898961c,
    APP_TABLE_BYTES = 0xd8,
    APP_HEAR = 0x30, /* (app, event): 1 when it was for the app */
};

/* The bounds of the picture behind BitmapView_context. */
#define Picture_GetBounds ((void (*)(void *, int32_t *))0x082987cc)

/* The media player ---------------------------------------------------------- */

enum {
    PLAYER_TABLE = 0x08990da4,

    /* The player itself: what Settings, a remote and the power controller ask.
     * The callers were found by a search through the whole firmware. */
    PLAYER_SET_REPEAT = 0x68, /* 0 off, 1 one, 2 all, 3 what Settings says */
    PLAYER_GET_REPEAT = 0x6c,
    PLAYER_SET_ORDER = 0x78, /* 0 in order, 1 songs, 2 albums, 3 what Settings says */
    PLAYER_GET_ORDER = 0x7c,
    PLAYER_REORDER = 0x88,
    PLAYER_PAUSE = 0xe4,
    PLAYER_RESUME = 0xe8,
    PLAYER_TOGGLE = 0xf0,
    PLAYER_FORWARD = 0xf4,
    PLAYER_REWIND = 0xf8,
    PLAYER_STOP_SCAN = 0xfc,
    PLAYER_NEXT = 0x108,
    PLAYER_PREVIOUS = 0x10c,
    /* (player, picture, whether there is one, format): the first is ten words,
     * of which these count. */
    PICTURE_PIXELS = 0, PICTURE_WIDTH = 2, PICTURE_HEIGHT = 3, PICTURE_ROW = 4, PICTURE_FORMAT = 9,
    PICTURE_WORDS = 10,
    RECORD_PERSISTENT_ID = 0x110, /* of a song's record, 64 bits; extensions tell songs apart by it */
    PLAYER_POSITION = 0x17c,
    PLAYER_REMAINING = 0x180,
    PLAYER_PLAYING = 0x190, /* also keeps the iPod awake */
    PLAYER_PAUSED = 0x194,
    PLAYER_FORWARDING = 0x198,
    PLAYER_REWINDING = 0x19c,
    PLAYER_SCANNING = 0x1a0,
    PLAYER_STOPPED = 0x1a4,
    PLAYER_SHUFFLED = 0x1a8,
    PLAYER_REPEATS_ONE = 0x1ac,
    PLAYER_REPEATS_ALL = 0x1b0,
    PLAYER_ON_THE_GO = 0x1b8, /* the list that plays is On-The-Go itself */
    AS_SETTINGS_SAY = 3,
    THE_CURRENT = -1, /* the place in the queue that Now Playing asks to play as it opens */

    PLAYER_UI_TABLE = 0x1e0, /* behind it: the interface the screens ask */
    PLAYER_TABLE_BYTES = 0x1e0 + 0x190,
    PLAYER_UI = 0x14, /* that interface in the player */

    UI_SET_ORDER = 0x44,
    UI_GET_ORDER = 0x48,
    UI_REORDER = 0x54,
    UI_PLAY_INDEX = 0xa4,
    UI_STOP = 0xa8,
    UI_TOGGLE = 0xac,
    UI_FORWARD = 0xb0,
    UI_REWIND = 0xb4,
    UI_STOP_SCAN = 0xb8,
    UI_SEEK = 0xbc,
    UI_NEXT = 0xc0,
    UI_PREVIOUS = 0xc4,
    UI_LYRICS = 0xdc,
    UI_INDEX = 0xe0,
    UI_COPY_ITEM = 0xe4,
    UI_NEW_ITEM = 0xe8,
    UI_COUNT = 0xec,
    UI_NEW_ITEM_AT = 0xf4,
    UI_POSITION = 0xf8,
    UI_REMAINING = 0xfc,
    UI_STATE = 0x108, /* 1 plays, 2 paused */
    UI_PLAYING = 0x10c,
    UI_PAUSED = 0x110,
    UI_FORWARDING = 0x114,
    UI_REWINDING = 0x118,
    UI_SCANNING = 0x11c,
    UI_STOPPED = 0x120,
    UI_SHUFFLED = 0x124,
    UI_REPEATS_ONE = 0x128,
    UI_REPEATS_ALL = 0x12c,

    KIND_UNBROWSED = 0x200000, /* a media kind without Genius, album and artist rows */
    ACTION_ASKED = 0xdeadbeef, /* an action's argument: does it exist? */

    VOLUME_TABLE_BYTES = 0x90,
    VOLUME_MOST = 0x64, /* the method that answers the loudest level */

    ITEM_REFERENCE_BYTES = 16,
    PROPERTY_ARTWORK = 0x7f05,
    PROPERTY_TIMES = 0x7f0a,
    PROPERTY_REMAINING = 0x7f0b,
    PROPERTY_PROGRESS = 0x7f0f,
    PROPERTY_PLACE = 0x7f11, /* "1 of 16" */
    PROPERTY_MODES = 0x7f14, /* and the two symbols after it */
};
#define ItemReference_FromItem ((void (*)(void *, const void *))0x08266bd8)
#define ItemReference_Assign ((void (*)(void *, const void *))0x0824f6ec)
/* Looks at the player's state again: the symbols and the Main Menu's row. */
#define NowPlayingModel_FollowState ((void (*)(void *))0x081ef0f0)
/* Has the time, what is left and the bar drawn anew. */
#define NowPlayingModel_TimeChanged ((void (*)(void *))0x081efb0c)

/* The bar for Shuffle in Now Playing: Off, Songs, Albums. */
enum {
    NOW_BAR_MOVED = 0xd9, /* in the screen's controller: Apple's code is to store the choice */
};
#define OptionBar_GetSelected ((uint32_t (*)(void *))0x081e0680)

/* The power controller, a machine of states with a table of its own. Apple's
 * player tells it when music starts and stops; without that it pauses the
 * player after two minutes and puts the battery on the screen. */
enum {
    POWER_STATE = 0x4, /* in the controller */
    POWER_LIT = 0, POWER_DARK = 1,         /* nothing plays, the light is on or off */
    POWER_PLAYS_LIT = 2, POWER_PLAYS_DARK = 3,
    POWER_PLAYS_LOCKED = 4,                /* the screen that is left on over the music */
    POWER_NOTICE_DARK = 0x22,
    POWER_EVENT_TIMEOUT = 0, POWER_EVENT_PLAYS = 1, POWER_EVENT_STOPS = 2,
};

/* Lists --------------------------------------------------------------------------- */

enum {
    LIST_STYLE_ICON = 18,           /* the style Playlists has: a small icon, two lines, an arrow */
    LIST_PLACE_ICON = 0x11,         /* what SORC 0x459 binds that icon to */
    LIST_PLACE_ICON_SELECTED = 0x12,
};

/* Search -------------------------------------------------------------------------- */

enum {
    SEARCH_SCREEN = 0x0dad0ddf,
    SEARCH_LAYOUT_LIST = 0x0dad0de1, /* Search_Main_Screen_NoKeyboard */

    SEARCH_SERVICE_TABLE = 0x0898c044,
    SEARCH_SERVICE_TABLE_BYTES = 0x88,
    SEARCH_SERVICE_PROPERTY = 0x64, /* (service, type, property, out) */
    SEARCH_SERVICE_SET = 0x68,      /* (service, type, property, data, bytes) */
    SEARCH_SERVICE_INDEXED = 0x80,  /* (service, type, property, index, out) */
    SEARCH_SERVICE_OPENING = 0x18,  /* byte: the screen opens with the letters up */

    /* The controller of the screen. */
    SEARCH_CONTROLLER_TABLE = 0x0899d298,
    SEARCH_CONTROLLER_TABLE_BYTES = 0x15c,
    SEARCH_CONTROLLER_DELETE = 0x04,
    SEARCH_CONTROLLER_HEAR = 0x30,      /* (controller, event) */
    SEARCH_CONTROLLER_ACTIVATE = 0xec,  /* (controller, 1 when it opens) */
    SEARCH_CONTROLLER_EVENT = 0x110,    /* (controller, event): one with a name */
    SEARCH_CONTROLLER_SELECT_ROW = 0x134, /* (controller, row, chosen last time) */
    SEARCH_CONTROLLER_ADD_ROW = 0x13c,    /* (controller, row): to On-The-Go */
    SEARCH_CONTROLLER_PLAY_ROW = 0x140,   /* (controller, row) */
    SEARCH_CONTROLLER_MENU_ON_LETTERS = 0x150,

    /* The strip of letters. It asks an alphabet, an object with a table of
     * methods, for the key at a place. Two functions of its own do so for the
     * key's text, and look that up in the instruction they go on with. */
    SEARCH_STRIP_VIEW = 0x0dad0ddd,
    STRIP_INTERFACE = 0x7000, /* of the view, which holds the keyboard ... */
    STRIP_KEYBOARD = 0xe8,    /* ... here */
    STRIP_ALPHABET = 0xc0,
    STRIP_FIRST = 0x1dc,      /* the key at the left edge */
    STRIP_LAST = 0x1e0,       /* ... and at the right */
    STRIP_FROM_LEFT = 0x1e4,  /* byte: draws from the first on, else up to the last */
    ALPHABET_TABLE = 0x089a7198,
    STRIP_MEASURES = 0x0820382c,
    STRIP_DRAWS = 0x08203ec0,

    EVENT_KEY = 0x27,
    KEY_INTERFACE = 0x7100, /* of that event */
    KEY_CODE = 0xc,
    KEY_WHAT = 0x10,
    KEY_BUTTON = 0x14,
    KEY_WENT_UP = 0x4b425550, /* 'KBUP' */
    KEY_IS_HELD = 0x4b42484c, /* 'KBHL' */
    BUTTON_CENTER = 0x6f,

    PROPERTY_SEARCH_TITLE = 0x7683,
    PROPERTY_SEARCH_TEXT = 0x7684,
    PROPERTY_SEARCH_RESULTS = 0x7691, /* under the first row */
    PROPERTY_SEARCH_ROW = 0x7694,
    PROPERTY_SEARCH_DETAIL = 0x7695,
    PROPERTY_SEARCH_PICTURE = 0x7697,

    SEARCH_TITLE_STRING = 0x0dad0dd1,   /* "Search" */
    SEARCH_ROW_STRING = 0x0dad0dd2,     /* "Search", the first row */
    SEARCH_RESULTS_STRING = 0x0dad0dd4, /* "Results for: %s" */
    SEARCH_NOTHING_STRING = 0x0dad0dd5, /* "No Search Results" */
    SEARCH_COUNT_STRING = 0x0dad0dd6,   /* "Search Results: %d" */
};

#define Keyboard_Select ((void (*)(void *, int, int))0x08203c7c)

/* Cover Flow ------------------------------------------------------------------ */

enum {
    /* CoverFlowModel: one for the life of the iPod. */
    FLOW_MODEL_TABLE = 0x089ae118,
    FLOW_MODEL_TABLE_BYTES = 0xec,
    FLOW_MODEL_PROPERTY = 0x64,         /* (model, type, property, out) */
    FLOW_MODEL_INDEXED_PROPERTY = 0x80, /* (model, type, property, index, out) */
    FLOW_MODEL_SELECT = 0xdc,           /* (model, album), -1 for the front */
    FLOW_MODEL_PLAY = 0xe0,             /* (model, album, song, select the album first) */

    /* The controller of the screen. */
    FLOW_CONTROLLER_TABLE = 0x0899e4e4,
    FLOW_CONTROLLER_TABLE_BYTES = 0x130,
    FLOW_CONTROLLER_DELETE = 0x04,
    FLOW_CONTROLLER_ACTIVATE = 0xec,   /* (controller, 1 when it opens) */
    FLOW_CONTROLLER_DEACTIVATE = 0xf0, /* (controller, 1 when it closes) */
    FLOW_CONTROLLER_RAISED = 0x10c,    /* (controller, event): one the screen raised itself */
    FLOW_CONTROLLER_EVENT = 0x110,     /* (controller, event): runs what the layout binds to it */
    FLOW_CONTROLLER_VIEW = 0xb0,       /* while the screen is on top */
    FLOW_CONTROLLER_LAYOUT = 0x118,

    /* The view that draws the covers. */
    FLOW_VIEW_TABLE = 0x0898d750,
    FLOW_VIEW_TABLE_BYTES = 0x124,
    FLOW_VIEW_DRAW = 0x118,    /* (view): a frame, when something changed */
    FLOW_VIEW_CHANGED = 0xa8,  /* byte: the next frame is drawn */
    FLOW_VIEW_COVERS = 0xac,
    FLOW_VIEW_COUNT = 0xbc,    /* covers in all */
    FLOW_VIEW_CURRENT = 0xc0,  /* the one in the middle */
    FLOW_VIEW_HOLDS = 0xc8,    /* byte: no covers come in at the sides for now */
    FLOW_VIEW_SESSION = 0xe0,  /* its ArtworkSession is part of it */
    FLOW_VIEW_READS = 0x98c,   /* byte: covers that are not loaded are read at once */
    FLOW_COVER_EDGE = 128,
    FLOW_COVER_PICTURE = 0x128, /* in a cover: what draws it */
    FLOW_COVER_INDEX = 0x12c,
    FLOW_COVER_NEXT = 0x134, /* the one to its right */
    FLOW_ALBUM_COVERS = 0x2711, /* what the session asks a provider for */

    PROPERTY_FLOW_TITLE = 0x7a06,  /* of a cover; without an index how many there are */
    PROPERTY_FLOW_MARK = 0x7a07,
    PROPERTY_FLOW_DETAIL = 0x7a08,
    PROPERTY_FLOW_TITLE_NOW = 0x7a09, /* of the cover in the middle */
    PROPERTY_FLOW_DETAIL_NOW = 0x7a0a,
    PROPERTY_FLOW_SONG = 0x7a0b,   /* of a row on the back; without an index how many */
    PROPERTY_FLOW_LENGTH = 0x7a0c,

    RAISED_NAME = 0xc, /* in the payload of an event a screen raised */

    FLOW_TITLE_STRING = 0x0dad05db, /* "Cover Flow", in the bar above it */
    BMAP_HEADER_BYTES = 0x1c, /* before the pixels of a picture of Apple's */
};
#define CoverFlowModel_Get ((void *(*)(void))0x08274e84)
/* Reads the number of covers and makes the view's covers anew. */
#define CoverFlowView_Fill ((void (*)(void *))0x08137ecc)
#define CoverFlowView_Empty ((void (*)(void *))0x080ec958) /* of view + FLOW_VIEW_COVERS */
#define CoverFlowView_Moves ((int (*)(const void *))0x080ec6b4) /* the same */
/* What a frame begins with, on the same: covers that went out of sight are put
 * away, and new ones come in on both sides, one a call until it is NULL. The
 * view then gives them their pictures. */
#define CoverFlowView_Tidy ((void (*)(void *))0x080ecdc4)
#define CoverFlowView_NextLeft ((uint8_t *(*)(void *, int))0x080ec9ec)
#define CoverFlowView_NextRight ((uint8_t *(*)(void *, int))0x080ecbb8)
/* (a cover's picture, pixels, edge, with its reflection) */
#define CoverFlowPicture_Set ((void (*)(void *, const void *, int, int))0x08272584)
/* The covers fly off. The screen then hears "controller.LeaveFlowAnimationEnded",
 * which its layout answers with a pop. */
#define CoverFlowView_Leave ((void (*)(void *))0x08137f50)

/* The name of an event, such as "button.select.up", into a CppString. */
#define ScreenController_NameEvent                                                             \
    ((void *(*)(void *, void *, const void *))0x08291974)
/* Runs what the layout binds to an event of that name. */
#define ScreenController_RunNamed                                                              \
    ((int (*)(void *, void *, uint32_t, const void *))0x08129df4)

#endif

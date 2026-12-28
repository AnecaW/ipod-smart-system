/* SPDX-License-Identifier: GPL-3.0-only */

/* The lists of Spotify and Mornye: one stock dynamic list per node of the
 * Raspberry Pi, with rows fetched twelve at a time as they come into view.
 * A level keeps five pages, so the longest library costs the same memory.
 * Each list looks like the one Apple has for the same thing. */

#include "flow.h"
#include "lists.h"
#include "phone.h"
#include "player.h"
#include "rv_libc.h"
#include "rv_ui.h"
#include "state.h"
#include "typing.h"

enum { ASK_AGAIN_MS = 6000 };

/* Lists that are open, newest first; EVT_LIST finds its level by node. */
enum { OPEN = 12 };
static struct level *open_levels[OPEN];
/* A closed list still draws while it slides out, without its argument. */
static struct level *leaving;
static struct {
    uint16_t id;
    struct level *level;
    int32_t page;
} asked[8];
static unsigned next_asked;
static uint16_t chosen_track; /* the request that plays it */
static uint16_t acted; /* the last request of item_act */
static uint32_t turned; /* the song whose mark was changed ahead of the answer */
static uint16_t kept; /* the last request of item_keep */
static uint32_t kept_item;

struct level *level_open(uint32_t node, const char *title)
{
    struct level *level = rv_alloc(self, sizeof *level);
    if (!level)
        return NULL;
    level->node = node;
    rv_copy_utf8(level->title, sizeof level->title, title ? title : "");
    for (unsigned i = 0; i < PAGES; i++)
        level->pages[i].index = -1;
    for (unsigned i = 0; i < OPEN; i++)
        if (!open_levels[i]) {
            open_levels[i] = level;
            level_row(level, 0);
            return level;
        }
    rv_free(self, level);
    return NULL;
}

void level_free(struct level *level)
{
    for (unsigned i = 0; i < OPEN; i++)
        if (open_levels[i] == level)
            open_levels[i] = NULL;
    for (unsigned i = 0; i < RV_COUNT(asked); i++)
        if (asked[i].level == level)
            asked[i].level = NULL;
    if (leaving == level)
        leaving = NULL;
    rv_free(self, level);
    for (unsigned i = 0; i < OPEN; i++)
        if (open_levels[i] && (open_levels[i]->look == LOOK_COVERS || open_levels[i]->look == LOOK_SONGS))
            return;
    lists_unload(); /* no list has covers any more */
}

static struct page *find_page(struct level *level, int32_t index)
{
    for (unsigned i = 0; i < PAGES; i++)
        if (level->pages[i].index == index)
            return level->pages + i;
    return NULL;
}

static void ask(struct level *level, struct page *page)
{
    struct writer w;
    write_begin(&w, MSG_BROWSE);
    write_u32(&w, level->node);
    write_u32(&w, (uint32_t)page->index * PAGE);
    write_u8(&w, PAGE);
    poll_faster();
    uint16_t id = write_send(&w);
    /* A full queue leaves the page to the next draw. */
    page->asked_ms = id ? clock_ms : clock_ms - ASK_AGAIN_MS;
    if (id) {
        asked[next_asked].id = id;
        asked[next_asked].level = level;
        asked[next_asked].page = page->index;
        next_asked = (next_asked + 1) % RV_COUNT(asked);
    }
}

/* Row `index`, or NULL while it is on its way. */
struct row *level_row(struct level *level, uint32_t index)
{
    int32_t wanted = (int32_t)(index / PAGE);
    struct page *page = find_page(level, wanted);
    if (!page) {
        page = level->pages;
        for (unsigned i = 1; i < PAGES; i++)
            if (level->pages[i].used < page->used)
                page = level->pages + i;
        memset(page, 0, sizeof *page);
        page->index = wanted;
        ask(level, page);
    }
    page->used = ++level->clock;
    struct row *row = page->rows + index % PAGE;
    if (row->known)
        return row;
    if (!level->failed && clock_ms - page->asked_ms >= ASK_AGAIN_MS)
        ask(level, page);
    return NULL;
}

void browse_refresh(void)
{
    for (unsigned i = 0; i < BROWSE_SCREENS; i++)
        rv_ui_refresh(self, browse_screens[i].id);
}

void level_receive(struct reader *r)
{
    uint32_t node = read_u32(r), total = read_u32(r), offset = read_u32(r);
    uint8_t count = read_u8(r), flags = read_u8(r);
    char title[NAME_BYTES];
    read_text(r, title, sizeof title);
    if (r->bad)
        return;
    const uint8_t *rows = r->at;
    int menus = 0;
    for (unsigned i = 0; i < OPEN; i++) {
        struct level *level = open_levels[i];
        if (!level || level->node != node)
            continue;
        level->total = total;
        level->flags = flags;
        level->known = 1;
        level->failed = 0;
        menus |= level->look == LOOK_MENU;
        if (*title)
            rv_copy_utf8(level->title, sizeof level->title, title);
        struct reader each = {rows, r->end, 0};
        for (uint32_t n = 0; n < count; n++) {
            struct row row = {.known = 1};
            row.item = read_u32(&each);
            row.kind = read_u8(&each);
            row.flags = read_u8(&each);
            row.mark = read_u8(&each);
            row.look = row.mark & (ROW_MARK_DOWNLOADABLE - 1);
            row.mark &= (uint8_t)~(ROW_MARK_DOWNLOADABLE - 1);
            row.art = read_u32(&each);
            read_text(&each, row.title, sizeof row.title);
            read_text(&each, row.detail, sizeof row.detail);
            struct page *page = find_page(level, (int32_t)((offset + n) / PAGE));
            if (!each.bad && page)
                page->rows[(offset + n) % PAGE] = row;
        }
        flow_changed(level);
        typing_changed(level);
    }
    if (menus)
        wireless_changed(); /* the panes too */
    else
        browse_refresh();
}

/* A song or a list that does not come says why; a page further on only stays
 * empty. */
void level_failed(uint16_t id, uint8_t code, const char *text)
{
    if (id && id == chosen_track) {
        player_expect_failed();
        result_alert(code, text);
    }
    if (id && id == acted) {
        for (unsigned i = 0; i < OPEN && turned; i++)
            for (unsigned n = 0; open_levels[i] && n < PAGES * PAGE; n++) {
                struct row *row = open_levels[i]->pages[n / PAGE].rows + n % PAGE;
                if (row->known && row->item == turned)
                    row->flags ^= ROW_FLAG_FAVOURITE;
            }
        turned = 0;
        result_alert(code, text);
    }
    for (unsigned i = 0; i < RV_COUNT(asked); i++)
        if (asked[i].id == id && asked[i].level) {
            struct level *level = asked[i].level;
            asked[i].level = NULL;
            if (!level->known)
                result_alert(code, text);
            level->failed = level->known = 1;
            flow_changed(level);
            typing_changed(level);
            browse_refresh();
        }
}

/* A changed server list or queue: the open levels of the node read the pages
 * they hold again. The old rows stay on screen until the new ones land. */
void level_changed(uint32_t node)
{
    for (unsigned i = 0; i < OPEN; i++)
        if (open_levels[i] && open_levels[i]->node == node)
            for (unsigned p = 0; p < PAGES; p++)
                if (open_levels[i]->pages[p].index >= 0)
                    ask(open_levels[i], open_levels[i]->pages + p);
}

/* The lists that show what was kept or not read their rows again. */
void level_answered(uint16_t id)
{
    if (!id || id != kept)
        return;
    kept = 0;
    for (unsigned i = 0; i < OPEN; i++)
        for (unsigned n = 0; open_levels[i] && n < PAGES * PAGE; n++) {
            const struct row *row = open_levels[i]->pages[n / PAGE].rows + n % PAGE;
            if (row->known && row->item == kept_item) {
                level_changed(open_levels[i]->node);
                break;
            }
        }
}

static int is_open(uint32_t node)
{
    for (unsigned i = 0; i < OPEN; i++)
        if (open_levels[i] && open_levels[i]->node == node)
            return 1;
    return 0;
}

int in_spotify(void)
{
    return is_open(NODE_SPOTIFY);
}

int in_phone(void)
{
    return is_open(NODE_PHONE);
}

int in_mornye(void)
{
    return is_open(NODE_SERVERS);
}

static void go_home(void *arg)
{
    (void)arg;
    platform_go_home();
}

/* The lists that are open lead nowhere, but for those whose number is fixed:
 * it goes back to the Main Menu, as after a sync. */
void browse_anew(void)
{
    int lost = 0;
    for (unsigned i = 0; i < OPEN; i++) {
        struct level *level = open_levels[i];
        if (!level || level == leaving)
            continue;
        if (level->node >= NODE_GIVEN) {
            lost = 1;
            continue;
        }
        for (unsigned p = 0; p < PAGES; p++)
            for (unsigned n = 0; n < PAGE; n++)
                level->pages[p].rows[n].art = 0; /* it names another picture now */
        level_changed(level->node);
    }
    if (lost)
        later(go_home, NULL);
}

static struct level *of(const struct rv_context *ctx)
{
    return ctx->arg ? ctx->arg : leaving;
}

static uint32_t count(const struct rv_context *ctx)
{
    struct level *level = of(ctx);
    if (!level)
        return 0;
    return level->known ? level->total : 1;
}

static const char *row_text(const struct rv_context *ctx, uint32_t index, const char **detail)
{
    struct level *level = of(ctx);
    *detail = NULL;
    list_drawn(level);
    if (!level)
        return "";
    struct row *row = level_row(level, index);
    if (!row)
        return rv_text(self, RV_TEXT(loading));
    if (*row->detail)
        *detail = row->detail;
    return row->title;
}

/* Apple's list of an album has the titles alone, and the speaker at the song
 * of Now Playing. The lengths are on the back of a cover. */
static const char *song_text(const struct rv_context *ctx, uint32_t index, const char **detail)
{
    const char *text = row_text(ctx, index, detail);
    *detail = NULL;
    return text;
}

static enum rv_row_status status(const struct rv_context *ctx, uint32_t index)
{
    struct level *level = of(ctx);
    struct row *row = level && level->known ? level_row(level, index) : NULL;
    return row && row->kind == ROW_KIND_TRACK && row->item == state.now.item &&
                   state.now.state != PLAY_STATE_STOPPED && player_shown()
               ? RV_ROW_STATUS_PLAYING : RV_ROW_STATUS_NONE;
}

static const char *title(const struct rv_context *ctx)
{
    struct level *level = of(ctx);
    return level ? level->title : NULL;
}

void browse_open(uint32_t node, const char *name, uint8_t look)
{
    if (!linked()) {
        alert_no_module();
        return;
    }
    struct level *level = level_open(node, name);
    if (!level)
        return;
    level->look = look < LOOKS ? look : LOOK_LINES;
    const struct level *under = NULL; /* the list that is open now */
    for (unsigned i = 0; i < OPEN; i++)
        if (open_levels[i] && open_levels[i] != leaving &&
            open_levels[i]->order > (under ? under->order : 0))
            under = open_levels[i];
    level->order = under ? under->order + 1 : 1;
    level->screen = (uint8_t)(node == NODE_SPOTIFY                      ? SPOTIFY_MENU
                              : node == NODE_PHONE                      ? PHONE_MENU
                              : under && under->screen == level->look ? LOOKS + level->look
                                                                      : level->look);
    if (rv_ui_push(self, browse_screens[level->screen].id, level) != RV_OK)
        level_free(level);
}

void browse_from(uint32_t song, uint8_t action)
{
    struct writer w;
    write_begin(&w, MSG_ACTION);
    write_u8(&w, action);
    write_u32(&w, song);
    wait_for(write_send(&w), RV_TEXT(please_wait), NULL);
}

void item_act(uint32_t item, uint8_t action)
{
    struct writer w;
    write_begin(&w, MSG_ACTION);
    write_u8(&w, action);
    write_u32(&w, item);
    poll_faster();
    acted = write_send(&w);
    turned = 0;
}

void item_keep(uint32_t item, uint8_t mark, const char *title)
{
    struct writer w;
    write_begin(&w, MSG_ACTION);
    write_u8(&w, mark == ROW_MARK_DOWNLOADED ? ITEM_ACTION_REMOVE_DOWNLOAD : ITEM_ACTION_DOWNLOAD);
    write_u32(&w, item);
    kept = write_send(&w);
    kept_item = item;
    wait_for(kept, RV_TEXT(please_wait), title);
}

uint16_t row_send(uint8_t type, struct level *level, uint32_t index)
{
    struct row *row = level_row(level, index);
    struct writer w;
    if (!row)
        return 0;
    write_begin(&w, type);
    write_u32(&w, level->node);
    write_u32(&w, index);
    write_u32(&w, row->item);
    if (type == MSG_SELECT) {
        write_u8(&w, (uint8_t)platform_shuffle());
        write_u8(&w, (uint8_t)platform_repeat());
    }
    poll_faster();
    return write_send(&w);
}

/* As in Apple's lists, the song that plays goes on when it is chosen again in
 * the list it was started from. */
int row_play(struct level *level, uint32_t index, const struct row *album)
{
    static uint32_t started_from;
    const struct row *row = level_row(level, index);
    if (row && row->item == state.now.item && player_shown() &&
        (level->node == started_from || level->node == NODE_QUEUE))
        return 1;
    chosen_track = row_send(MSG_SELECT, level, index);
    if (!chosen_track)
        return 0;
    if (level->node != NODE_QUEUE)
        started_from = level->node;
    player_expect(level, index, album);
    return 1;
}

void row_choose(struct level *level, uint32_t index)
{
    struct row *row = level_row(level, index);
    if (!row || wait_busy())
        return;
    switch (row->kind) {
    case ROW_KIND_NODE:
        browse_open(row->item, row->title, row->look);
        break;
    case ROW_KIND_COVER_FLOW:
        flow_open(row->item, row->title);
        break;
    case ROW_KIND_TRACK:
        if (row->flags & ROW_FLAG_UNAVAILABLE) {
            alert(RV_TEXT(unavailable), row->title);
            break;
        }
        if (row_play(level, index, NULL))
            player_show();
        break;
    case ROW_KIND_ACTION:
        wait_for(row_send(MSG_SELECT, level, index), RV_TEXT(please_wait), row->title);
        break;
    case ROW_KIND_SETTING: /* the list comes back with the new value */
        row_send(MSG_SELECT, level, index);
        break;
    case ROW_KIND_SEARCH:
        search_open((uint8_t)row->item);
        break;
    case ROW_KIND_SERVER:
        wait_for(row_send(MSG_SELECT, level, index), RV_TEXT(connecting), row->title);
        break;
    case ROW_KIND_FORGET:
        server_forget(row->item, row->title);
        break;
    case ROW_KIND_CLEAR:
        downloads_forget(row->item, row->detail);
        break;
    case ROW_KIND_LOGIN:
        if (row_send(MSG_SELECT, level, index))
            rv_ui_push(self, "code", NULL);
        break;
    case ROW_KIND_ADD_SERVER:
        server_form_open();
        break;
    default:
        break;
    }
}

static int choose(const struct rv_context *ctx, uint32_t index)
{
    if (ctx->arg)
        row_choose(ctx->arg, index);
    return 0;
}

static void free_leaving(void *arg)
{
    if (arg == leaving)
        level_free(arg);
}

static void closed(const struct rv_context *ctx)
{
    struct level *level = ctx->arg;
    if (!level)
        return;
    if (leaving)
        level_free(leaving);
    leaving = level;
    if (!rv_timer_start(self, 1500, 0, free_leaving, level))
        level_free(level);
}

/* The long press of Select. */

static struct row *context_row(const struct rv_context *ctx)
{
    return ctx->arg && ctx->row >= 0 ? level_row(ctx->arg, (uint32_t)ctx->row) : NULL;
}

static int on_track(const struct rv_context *ctx)
{
    struct row *row = context_row(ctx);
    return row && row->kind == ROW_KIND_TRACK && !(row->flags & ROW_FLAG_UNAVAILABLE);
}

static void view_album(const struct rv_context *ctx)
{
    struct row *row = context_row(ctx);
    if (row)
        browse_from(row->item, ITEM_ACTION_VIEW_ALBUM);
}

static void view_artist(const struct rv_context *ctx)
{
    struct row *row = context_row(ctx);
    if (row)
        browse_from(row->item, ITEM_ACTION_VIEW_ARTIST);
}

static int on_removable(const struct rv_context *ctx)
{
    struct row *row = context_row(ctx);
    return row && (row->flags & ROW_FLAG_REMOVABLE);
}

static void act(const struct rv_context *ctx, uint8_t action)
{
    struct row *row = context_row(ctx);
    if (row)
        item_act(row->item, action);
}

/* A song of Spotify is liked, one of a server is a favourite: each its own
 * word. The files of a shared folder know neither. */
static int can_be_added(const struct rv_context *ctx)
{
    struct row *row = context_row(ctx);
    return on_track(ctx) && row->flags & ROW_FLAG_LIKABLE;
}

static int may_like(const struct rv_context *ctx, int spotify, int liked)
{
    struct row *row = context_row(ctx);
    int here = in_spotify() || (!in_mornye() && state.now.service == SERVICE_SPOTIFY);
    return can_be_added(ctx) && here == spotify && !(row->flags & ROW_FLAG_FAVOURITE) == !liked;
}

static int can_like(const struct rv_context *ctx) { return may_like(ctx, 1, 0); }
static int can_unlike(const struct rv_context *ctx) { return may_like(ctx, 1, 1); }
static int can_favour(const struct rv_context *ctx) { return may_like(ctx, 0, 0); }
static int can_forsake(const struct rv_context *ctx) { return may_like(ctx, 0, 1); }

static void like(const struct rv_context *ctx)
{
    struct row *row = context_row(ctx);
    act(ctx, ITEM_ACTION_FAVOURITE);
    if (row) {
        row->flags ^= ROW_FLAG_FAVOURITE;
        turned = row->item;
    }
}

static void add_to_playlist(const struct rv_context *ctx)
{
    struct row *row = context_row(ctx);
    if (row)
        browse_from(row->item, ITEM_ACTION_PLAYLISTS);
}

static int marked(const struct rv_context *ctx, uint8_t mark)
{
    const struct row *row = context_row(ctx);
    return row && row->mark == mark;
}

static int can_download(const struct rv_context *ctx) { return marked(ctx, ROW_MARK_DOWNLOADABLE); }
static int is_downloaded(const struct rv_context *ctx) { return marked(ctx, ROW_MARK_DOWNLOADED); }

static void keep(const struct rv_context *ctx)
{
    const struct row *row = context_row(ctx);
    if (row)
        item_keep(row->item, row->mark, row->title);
}

static int can_sort(const struct rv_context *ctx)
{
    const struct level *level = ctx->arg;
    return level && level->flags & LIST_FLAG_SORTABLE;
}

static void sort(const struct rv_context *ctx)
{
    const struct level *level = ctx->arg;
    if (level)
        browse_from(level->node, ITEM_ACTION_SORT);
}

static void play_next(const struct rv_context *ctx) { act(ctx, ITEM_ACTION_PLAY_NEXT); }
static void play_last(const struct rv_context *ctx) { act(ctx, ITEM_ACTION_PLAY_LAST); }
static void remove_row(const struct rv_context *ctx) { act(ctx, ITEM_ACTION_REMOVE); }

static const struct rv_context_row context_rows[] = {
    RV_CONTEXT_ROW(RV_ROW_ACTION(RV_TEXT(play_next), play_next), .available = on_track),
    RV_CONTEXT_ROW(RV_ROW_ACTION(RV_TEXT(play_last), play_last), .available = on_track),
    RV_CONTEXT_ROW(RV_ROW_ACTION(RV_TEXT(like), like), .available = can_like),
    RV_CONTEXT_ROW(RV_ROW_ACTION(RV_TEXT(unlike), like), .available = can_unlike),
    RV_CONTEXT_ROW(RV_ROW_ACTION(RV_TEXT(favour), like), .available = can_favour),
    RV_CONTEXT_ROW(RV_ROW_ACTION(RV_TEXT(forsake), like), .available = can_forsake),
    RV_CONTEXT_ROW(RV_ROW_ACTION(RV_TEXT(add_to_playlist), add_to_playlist), .available = can_be_added),
    RV_CONTEXT_ROW(RV_ROW_ACTION(RV_TEXT(download), keep), .available = can_download),
    RV_CONTEXT_ROW(RV_ROW_ACTION(RV_TEXT(remove_download), keep), .available = is_downloaded),
    RV_CONTEXT_ROW(RV_ROW_ACTION(RV_TEXT(browse_album), view_album), .available = on_track),
    RV_CONTEXT_ROW(RV_ROW_ACTION(RV_TEXT(browse_artist), view_artist), .available = on_track),
    RV_CONTEXT_ROW(RV_ROW_ACTION(RV_TEXT(sort_by), sort), .available = can_sort),
    RV_CONTEXT_ROW(RV_ROW_ACTION(RV_TEXT(remove), remove_row), .available = on_removable),
};

/* The core asks for the first row between building a list and opening it. */
static uint32_t dress(const struct rv_context *ctx)
{
    const struct level *level = ctx->arg;
    if (level)
        apple_list_open(ctx->controller, level->look);
    return 0;
}

/* A menu has no room for the detail of its first row, such as what Spotify
 * still needs to play here: the pane beside it has. */
static const char *menu_caption(const struct rv_context *ctx)
{
    struct level *level = of(ctx);
    const struct row *first = level && level->known && level->total ? level_row(level, 0) : NULL;
    if (first && *first->detail)
        return first->detail;
    return level && level->screen == SPOTIFY_MENU ? state.spotify_line : state.library_line;
}

#define BROWSE_SCREEN(id_, text_, detail_, ...)                                                 \
    RV_SCREEN_DYNAMIC_LIST(id_, RV_TEXT(loading), count, text_, .title_text = title,            \
                           .dynamic.select = choose, .dynamic.detail = (detail_),               \
                           .dynamic.empty = RV_TEXT(nothing_here), .closed = closed,            \
                           RV_SCREEN_CONTEXT(context_rows), __VA_ARGS__)

/* Every look twice, for a list over a list of the same look, such as a folder
 * in a folder: the core has one title and one count for a screen, and the two
 * would show each other's. */
#define TWICE(look_, id_, ...)                                                                  \
    [look_] = BROWSE_SCREEN(id_, __VA_ARGS__),                                                  \
    [LOOKS + look_] = BROWSE_SCREEN(id_ "2", __VA_ARGS__)

const struct rv_screen browse_screens[BROWSE_SCREENS] = {
    TWICE(LOOK_LINES, "lines", row_text, RV_DETAIL_BELOW, .dynamic.status = status,
          .layout = RV_LAYOUT_FULL),
    TWICE(LOOK_TITLES, "titles", song_text, RV_DETAIL_BESIDE, .dynamic.status = status,
          .dynamic.initial = dress, .layout = RV_LAYOUT_FULL),
    TWICE(LOOK_COVERS, "covers", row_text, RV_DETAIL_BELOW, .dynamic.initial = dress,
          .layout = RV_LAYOUT_FULL),
    TWICE(LOOK_NAMES, "names", song_text, RV_DETAIL_BESIDE, .dynamic.initial = dress,
          .layout = RV_LAYOUT_FULL),
    TWICE(LOOK_ICONS, "icons", row_text, RV_DETAIL_BELOW, .dynamic.initial = dress,
          .layout = RV_LAYOUT_FULL),
    TWICE(LOOK_MENU, "menu", song_text, RV_DETAIL_BESIDE, .dynamic.initial = dress,
          .layout = RV_LAYOUT_SPLIT, .caption_text = menu_caption,
          .bitmap = RV_BITMAP("settings-mornye")),
    TWICE(LOOK_SONGS, "songs", row_text, RV_DETAIL_BELOW, .dynamic.status = status,
          .dynamic.initial = dress, .layout = RV_LAYOUT_FULL),
    TWICE(LOOK_VALUES, "values", row_text, RV_DETAIL_BESIDE, .layout = RV_LAYOUT_FULL),
    [SPOTIFY_MENU] = BROWSE_SCREEN("spotify", song_text, RV_DETAIL_BESIDE, .dynamic.initial = dress,
                                   .layout = RV_LAYOUT_SPLIT, .caption_text = menu_caption,
                                   .bitmap = RV_BITMAP("settings-spotify")),
    [PHONE_MENU] = BROWSE_SCREEN("phone", song_text, RV_DETAIL_BESIDE, .dynamic.initial = dress,
                                 .layout = RV_LAYOUT_SPLIT, .caption_text = phone_caption,
                                 .bitmap = RV_BITMAP("settings-phone")),
};

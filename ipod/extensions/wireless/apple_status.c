/* SPDX-License-Identifier: GPL-3.0-only */

/* The connections in Apple's status bar. Its parts are chained to one another:
 * the battery, the play symbol, the lock of the Hold switch and the title,
 * each at the left edge of the one before. The view of the lock is a picture
 * as wide as what it shows, and empty most of the time. Here it is made wider
 * and shows the connections left of the lock, so Apple's own layout moves the
 * title out of the way.
 *
 * The title goes first: beside a menu the bar is half as wide, and an icon that
 * would cut it short is left out there. The black bar of Lock Screen and the
 * clock has its title in the middle and the lock at the left end: there the
 * connections come after it.
 *
 * Those views and the titles get a copy of their class's table with answers of
 * its own. Battery Percentage and others work on the battery's view and are
 * left alone. */

#include "apple.h"
#include "rv_libc.h"
#include "rv_ui.h"
#include "state.h"
#include "status_icons.h"

enum {
    LOCK_VIEW = 0x0dad01a5, TITLE_VIEW = RES_StatusBarWhite_Text,
    BLACK_LOCK_VIEW = 0x0dad08d2, BLACK_ROOM = 50,
    BLACK_BAR_TEXT = 0xffd3d3d3u, /* what Apple's symbols there have */
    TABLE_BYTES = 0x124, /* up to the last method of both classes */
    TITLE_GAP = 6, /* what the title leaves free at its right */
    ICON_GAP = 4,
    ICON_TOP = 1, /* the view begins a row above the battery, on black two */
    LOOK_MS = 500, /* the bars of a screen may be made anew */
    ATLAS_WIDTH = 72,
};

struct icon {
    const uint8_t *mask;
    uint8_t width;
};
static const struct icon icons[] = {
    [STATUS_WIFI_WEAK] = {icon_wifi_weak, 15},     [STATUS_WIFI_GOOD] = {icon_wifi_good, 15},
    [STATUS_WIFI_STRONG] = {icon_wifi_strong, 15}, [STATUS_ETHERNET] = {icon_ethernet, 17},
    [STATUS_BLUETOOTH] = {icon_bluetooth, 8},
};

static uint32_t lock_table[(APPLE_TABLE_HEAD + TABLE_BYTES) / 4], title_table[(APPLE_TABLE_HEAD + TABLE_BYTES) / 4];
static _Alignas(4) uint8_t atlas[BMap_payload + ATLAS_WIDTH * ICON_HEIGHT];
static uint8_t atlas_x[RV_COUNT(icons)];
static uint8_t shown[STATUS_ICONS]; /* each an enum status_icon, 0 for none */

typedef void (*size_fn)(void *view);
typedef void (*draw_fn)(void *view, void *argument, const int32_t *clip);

static uint32_t apples(uint32_t method)
{
    return ((const uint32_t *)BitmapView_vtable)[method / 4];
}

/* As many as go into `room`, the network first. */
static int icons_width(int room)
{
    int width = 0;
    for (unsigned i = 0; i < STATUS_ICONS; i++) {
        int more = shown[i] ? icons[shown[i]].width + (width ? ICON_GAP : 0) : 0;
        if (width + more <= room)
            width += more;
    }
    return width;
}

/* Of the same set in the same bar: each has two of every view, one of them for
 * the screen that slides in. */
static void *partner(void *view, uint32_t id)
{
    void *bar = RV_FIELD(view, View_parent, void *);
    int32_t children = RV_FIELD(bar, View_child_count, int32_t), before = 0;
    void *const *child = RV_FIELD(bar, View_child_items, void *const *);
    uint32_t own = RV_FIELD(view, View_id, uint32_t);
    for (int32_t n = 0; n < children && child[n] != view; n++)
        before += RV_FIELD(child[n], View_id, uint32_t) == own;
    for (int32_t n = 0; n < children; n++)
        if (RV_FIELD(child[n], View_id, uint32_t) == id && !before--)
            return child[n];
    return NULL;
}

/* The lock's own, 0 while the Hold switch is off. */
static int lock_width(void *view)
{
    int32_t bounds[4] = {0};
    void *picture = RV_FIELD(view, BitmapView_context, void *);
    if (picture)
        Picture_GetBounds(picture, bounds);
    return bounds[3] - bounds[1];
}

static int on_black(void *view)
{
    return RV_FIELD(view, View_id, uint32_t) == BLACK_LOCK_VIEW;
}

/* What the title of the bar leaves. */
static int room_beside_title(void *view, int lock)
{
    if (on_black(view))
        return BLACK_ROOM - (lock ? lock + ICON_GAP : 0);
    uint8_t *title = partner(view, TITLE_VIEW);
    const char *text = title ? RV_FIELD(title, TextView_text, const char *) : NULL;
    if (!text || !*text)
        return ATLAS_WIDTH;
    return RV_FIELD(view, View_bounds + 12, int32_t) - (lock ? lock + ICON_GAP : 0) - TITLE_GAP -
           GraphicsContext_MeasureUtf8(title + TextView_context, text) -
           RV_FIELD(title, View_bounds + 4, int32_t);
}

static void size_to_icons(void *view)
{
    ((size_fn)apples(BitmapView_size_to_bitmap_method))(view);
    int lock = lock_width(view), width = icons_width(room_beside_title(view, lock));
    if (!width)
        return;
    View_SetWidth(view, width + (lock ? lock + ICON_GAP : 0));
    if (!lock)
        View_SetHeight(view, ICON_TOP + on_black(view) + ICON_HEIGHT);
}

static void build_atlas(void)
{
    int x = 0;
    RV_FIELD(atlas, BMap_format, uint16_t) = BMapFormat_Mask8;
    RV_FIELD(atlas, BMap_stride, uint16_t) = ATLAS_WIDTH;
    RV_FIELD(atlas, BMap_depth, uint8_t) = 8;
    RV_FIELD(atlas, BMap_bounds + 8, uint32_t) = ICON_HEIGHT;
    RV_FIELD(atlas, BMap_bounds + 12, uint32_t) = ATLAS_WIDTH;
    RV_FIELD(atlas, BMap_payload_bytes, uint32_t) = ATLAS_WIDTH * ICON_HEIGHT;
    for (unsigned i = 1; i < RV_COUNT(icons); i++) {
        atlas_x[i] = (uint8_t)x;
        for (int y = 0; y < ICON_HEIGHT; y++)
            memcpy(atlas + BMap_payload + y * ATLAS_WIDTH + x, icons[i].mask + y * icons[i].width, icons[i].width);
        x += icons[i].width;
    }
}

static void clip_to(void *context, const int32_t *clip)
{
    int32_t *own = &RV_FIELD(context, GraphicsContext_clip_top, int32_t);
    for (int edge = 0; clip && edge < 2; edge++) {
        if (own[edge] < clip[edge])
            own[edge] = clip[edge];
        if (own[2 + edge] > clip[2 + edge])
            own[2 + edge] = clip[2 + edge];
    }
}

static void draw_icons(void *view, int begin, int room, const int32_t *clip)
{
    uint32_t context[GraphicsContext_bytes / 4], source[GraphicsContext_bytes / 4], bitmap[Bitmap_bytes / 4];
    int top = ICON_TOP + on_black(view);
    rv_color ink = on_black(view) ? BLACK_BAR_TEXT : rv_gfx_stock_text(0xff000000u); /* as the title */
    const uint8_t rgba[4] = {(uint8_t)(ink >> 16), (uint8_t)(ink >> 8), (uint8_t)ink, (uint8_t)(ink >> 24)};

    GraphicsContext_ConstructDefault(context);
    View_BindGraphicsContext(view, context);
    clip_to(context, clip);
    const int32_t *left = &RV_FIELD(context, GraphicsContext_clip_top, int32_t);
    if (left[0] < left[2] && left[1] < left[3]) {
        Bitmap_Construct(bitmap);
        GraphicsContext_InitFromBitmapResource(source, bitmap, atlas);
        GraphicsContext_SetColor(context, rgba);
        GraphicsContext_SetDrawMode(context, GraphicsDrawMode_Text);
        for (int i = 0, x = 0; i < STATUS_ICONS; i++) {
            int width = icons[shown[i]].width, at = atlas_x[shown[i]];
            if (!shown[i] || x + width > room)
                continue;
            int32_t from[] = {0, at, ICON_HEIGHT, at + width};
            int32_t to[] = {top, begin + x, top + ICON_HEIGHT, begin + x + width};
            GraphicsContext_CopyRect(context, source, from, to, 255, 0);
            x += width + ICON_GAP;
        }
        GraphicsContext_Destroy(source);
        Bitmap_Destroy(bitmap);
    }
    GraphicsContext_Destroy(context);
}

static void draw(void *view, void *argument, const int32_t *clip)
{
    int32_t *bounds = &RV_FIELD(view, View_bounds, int32_t);
    int lock = lock_width(view), beside = lock ? lock + ICON_GAP : 0, room = bounds[3] - bounds[1] - beside;
    if (lock) { /* Apple's fills its view: it gets one end of it */
        int32_t left = bounds[1], right = bounds[3];
        if (on_black(view))
            bounds[3] = left + lock;
        else
            bounds[1] = right - lock;
        ((draw_fn)apples(View_draw_method))(view, argument, clip);
        bounds[1] = left;
        bounds[3] = right;
    }
    if (room > 0)
        draw_icons(view, on_black(view) ? beside : 0, room, clip);
}

static void fit(void *view)
{
    View_InvalidateBounds(view);
    RV_METHOD(view, BitmapView_size_to_bitmap_method, size_fn)(view);
    View_InvalidateBounds(view);
}

/* Whether the icons still are those that go beside the title. */
static int fits(void *view)
{
    int lock = lock_width(view), width = icons_width(room_beside_title(view, lock));
    int32_t *bounds = &RV_FIELD(view, View_bounds, int32_t);
    return bounds[3] - bounds[1] == (width ? width + (lock ? lock + ICON_GAP : 0) : lock);
}

/* Another title: another room. Apple asks a title for its size as it draws a
 * new text. */
static void size_title(void *view)
{
    ((size_fn)((const uint32_t *)TextView_vtable)[TextView_size_to_text_method / 4])(view);
    void *lock = partner(view, LOCK_VIEW);
    if (!lock || RV_FIELD(lock, 0, const uint32_t *) != lock_table + APPLE_TABLE_HEAD / 4 || fits(lock))
        return;
    fit(lock);
    View_UpdatePendingBounds(lock); /* before it is drawn, and not a frame later */
    View_UpdatePendingBounds(view);
}

static void build_tables(void)
{
    build_atlas();
    memcpy(lock_table, (const uint8_t *)BitmapView_vtable - APPLE_TABLE_HEAD, sizeof lock_table);
    lock_table[(APPLE_TABLE_HEAD + BitmapView_size_to_bitmap_method) / 4] = (uint32_t)size_to_icons;
    lock_table[(APPLE_TABLE_HEAD + View_draw_method) / 4] = (uint32_t)draw;
    memcpy(title_table, (const uint8_t *)TextView_vtable - APPLE_TABLE_HEAD, sizeof title_table);
    title_table[(APPLE_TABLE_HEAD + TextView_size_to_text_method) / 4] = (uint32_t)size_title;
}

/* 1 when the view has our table now, and had not before or the other way round. */
static int dress(void *view, const void *apples_table, const uint32_t *ours, int on)
{
    const void **its = &RV_FIELD(view, 0, const void *);
    const void *wanted = on ? (const void *)(ours + APPLE_TABLE_HEAD / 4) : apples_table;
    const void *other = on ? apples_table : (const void *)(ours + APPLE_TABLE_HEAD / 4);
    if (*its != other)
        return 0; /* it has it, or somebody else's */
    *its = wanted;
    return 1;
}

/* The bars are found by the battery that each has. */
static void dress_all(int changed)
{
    int32_t count = RV_FIELD(PowerStatusView_Instances, Array_count, int32_t);
    void *const *batteries = RV_FIELD(PowerStatusView_Instances, Array_storage, void *const *);
    const void *last = NULL;
    int on = icons_width(ATLAS_WIDTH) != 0;
    for (int32_t i = 0; batteries && i < count; i++) {
        void *bar = batteries[i] ? RV_FIELD(batteries[i], View_parent, void *) : NULL;
        if (!bar || bar == last)
            continue;
        last = bar;
        int32_t children = RV_FIELD(bar, View_child_count, int32_t);
        void *const *child = RV_FIELD(bar, View_child_items, void *const *);
        for (int32_t n = 0; child && n < children; n++) {
            uint32_t id = child[n] ? RV_FIELD(child[n], View_id, uint32_t) : 0;
            if (id == TITLE_VIEW)
                dress(child[n], TextView_vtable, title_table, on);
            else if ((id == LOCK_VIEW || id == BLACK_LOCK_VIEW) && (dress(child[n], BitmapView_vtable, lock_table, on) ||
                                         (on && (changed || (View_IsVisible(child[n]) && !fits(child[n]))))))
                fit(child[n]);
        }
    }
}

void apple_status(const uint8_t wanted[STATUS_ICONS])
{
    static uint32_t looked_ms;
    int changed = memcmp(shown, wanted, sizeof shown) != 0;
    if (!changed && (!icons_width(ATLAS_WIDTH) || clock_ms - looked_ms < LOOK_MS))
        return;
    looked_ms = clock_ms;
    if (!RV_FIELD(atlas, BMap_format, uint16_t))
        build_tables();
    memcpy(shown, wanted, sizeof shown);
    dress_all(changed);
}

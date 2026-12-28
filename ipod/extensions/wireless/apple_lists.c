/* SPDX-License-Identifier: GPL-3.0-only */

/* Gives a list of this extension the rows of one of Apple's own: the covers of
 * Music > Albums, the arrows of Artists, the icons of Playlists. The core
 * builds a list out of Apple's resources and Apple's list view draws it, so
 * another style of row is another number in the table of rows, and a picture
 * beside a row one more source of it. Both are changed once, after the core
 * has built them and before the list opens for the first time. */

#include "apple.h"
#include "lists.h"
#include "rv_libc.h"
#include "rv_sites.h"
#include "rv_ui.h"
#include "state.h"

enum { LISTS = BROWSE_SCREENS, SOURCE_WORDS = 5 /* its length, its type, service, property, place */ };

/* What the rows of a list ask for. The core has two properties for a row, one
 * for the label and one for the detail, and answers no picture for the detail. */
static struct {
    uint32_t label, detail;
} lists[LISTS];

static uint32_t *resource(uint32_t type, uint32_t id, uint32_t *bytes)
{
    return ResourceBank_GetResource(UI_GetResourceBank(), type, id, bytes);
}

/* The row of a screen, which its list repeats: a table of one, found through
 * the list's binding or, on a full screen, three numbers on. */
static uint32_t *row_of(uint32_t screen)
{
    uint32_t bytes = 0, *slots = resource(Resource_VSlt, screen, &bytes);
    uint32_t table = slots && bytes >= 20 && slots[2] == ViewBinding_ItemTable ? slots[4]
                                                                              : screen + 3;
    uint32_t *items = resource(Resource_ITEM, table, &bytes);
    if (!items || bytes < 12 + MenuRow_bytes || items[0] != 1 || items[1] != MenuRow_bytes)
        return NULL;
    return items + 3;
}

static uint32_t *source(uint32_t *at, uint32_t property, uint32_t place)
{
    const uint32_t words[SOURCE_WORDS] = {12, Resource_SORC, Service_Settings, property, place};
    memcpy(at, words, sizeof words);
    return at + SOURCE_WORDS;
}

/* The styles and places are those of ITEM 0x1e (the songs of an album), 0x21
 * (Albums), 0x23 (Artists) and 0x2e (Playlists) in the firmware. */
static void dress(uint32_t *row, uint32_t label, uint32_t detail, uint8_t look)
{
    uint32_t words[1 + 5 * SOURCE_WORDS], *at = source(words + 1, label, SourceDestination_Title);
    uint32_t style = MenuRowStyle_Submenu;
    if (look == LOOK_COVERS) {
        style = MenuRowStyle_ArtworkSubmenu;
        at = source(at, detail, SourceDestination_InlineValue);
        at = source(at, detail, SourceDestination_RowBitmap);
    } else if (look == LOOK_SONGS) { /* the same without the arrow; the core answers the speaker */
        style = MenuRowStyle_Artwork;
        at = source(at, detail, SourceDestination_InlineValue);
        at = source(at, detail, SourceDestination_RowBitmap);
        at = source(at, label, SourceDestination_RowStatusBitmap);
        at = source(at, label, SourceDestination_RowStatusSelectedBitmap);
    } else if (look == LOOK_ICONS) {
        style = LIST_STYLE_ICON;
        at = source(at, detail, SourceDestination_InlineValue);
        at = source(at, detail, LIST_PLACE_ICON);
        at = source(at, detail, LIST_PLACE_ICON_SELECTED);
    } else if (look == LOOK_TITLES) { /* the core answers the speaker there */
        style = MenuRowStyle_Text;
        at = source(at, label, SourceDestination_RowStatusBitmap);
        at = source(at, label, SourceDestination_RowStatusSelectedBitmap);
    }
    words[0] = (uint32_t)(at - words) / SOURCE_WORDS;
    ResourceBank_SetResource(UI_GetResourceBank(), Resource_SORC, detail, words,
                             (uint32_t)(at - words) * 4);
    row[MenuRow_style / 4] = style;
}

void apple_list_open(void *controller, uint8_t look)
{
    /* The core opens its lists as Apple's Settings. */
    uint32_t *row = row_of(RV_FIELD(controller,
                                    SettingsMenuListScreenController_screen_definition +
                                        ScreenDefinition_screen,
                                    uint32_t));
    if (!row)
        return;
    uint32_t label = row[MenuRow_id / 4], detail = row[MenuRow_title / 4];
    unsigned i = 0;
    while (i < LISTS && lists[i].label && lists[i].label != label)
        i++;
    if (i == LISTS || lists[i].label == label)
        return;
    lists[i].label = label;
    lists[i].detail = detail;
    dress(row, label, detail, look);
}

uint32_t apple_stock_picture(enum stock_picture picture)
{
    static const uint32_t ids[] = {
        [PICTURE_ALBUM] = RES_Media_AlbumsProxy_Image,
        [PICTURE_ARTIST] = RES_Media_ArtistsProxy_Image,
        [PICTURE_SONG] = RES_Media_AudioProxy_Image,
        [PICTURE_PLAYLIST] = RES_Media_PlaylistsProxy_Image,
        [PICTURE_ALL_SONGS] = RES_Media_AllAlbumsProxy_Image,
        [ICON_PLAYLIST] = RES_Playlist_Regular_Icon,
        [ICON_FOLDER] = RES_Playlist_Folder_Icon,
    };
    return picture ? (uint32_t)ResourceService_GetBitmap(UI_GetResourceService(), ids[picture])
                   : 0;
}

/* Which list is asked about is known to the core alone: it hands the list to
 * the callback for the texts, and that tells lists.c. */
uint32_t apple_list_on_indexed(uint32_t model, uint32_t type, uint32_t property, uint32_t index,
                               const void *next, uint32_t out)
{
    unsigned i = type == Property_Bitmap ? 0 : LISTS;
    while (i < LISTS && (!lists[i].detail || lists[i].detail != property))
        i++;
    if (i == LISTS)
        return rv_hook_next(next, model, type, property, index, out, 0);
    uint32_t text;
    enum stock_picture instead;
    if (!rv_hook_next(next, model, Property_String, property, index, (uint32_t)&text, 0))
        return 0;
    const void *cover = list_picture(index, &instead);
    *(uint32_t *)out = cover ? (uint32_t)cover : apple_stock_picture(instead);
    return *(uint32_t *)out != 0;
}

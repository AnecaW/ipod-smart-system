/* SPDX-License-Identifier: GPL-3.0-only */

/* Has Apple's own Now Playing show and control the Raspberry Pi's song. The
 * screen, the symbol beside the battery and the row in the Main Menu ask
 * Apple's player through one table of methods; while the Raspberry Pi plays,
 * a copy of that table answers for it. The song is a record of the library
 * over a tiny file, since records are what Apple's code can show.
 *
 * After host.c of Extended_USB (GPL-3.0-only), which found the way and ran it
 * on an iPod. */

#include "apple.h"
#include "player.h"
#include "rv_libc.h"
#include "rv_media.h"
#include "rv_sites.h"
#include "rv_ui.h"
#include "state.h"

#define FILE_NAME "stream.mp3"
#define FILE_PATH "Reprise\\Data\\Extensions\\wireless\\" FILE_NAME

enum { TITLE_UNITS = 128 };

static uint32_t table[(APPLE_TABLE_HEAD + PLAYER_TABLE_BYTES) / 4];
static uint32_t volume_table[(APPLE_TABLE_HEAD + VOLUME_TABLE_BYTES) / 4];
static const uint32_t *apples_player, *apples_ui, *apples_volume;
static uint8_t ours;
static void *record, *record_list;
static char last[3][sizeof state.now.title]; /* the texts the record has */

/* The record ---------------------------------------------------------------- */

/* UTF-8 as Apple's string caches take it: a count, then UTF-16. */
static uint32_t counted_utf16(uint16_t *out, const char *text)
{
    uint32_t units = 0;
    while (*text && units + 2 < TITLE_UNITS) {
        uint8_t first = (uint8_t)*text++;
        uint32_t code = first, more = first >= 0xf0 ? 3 : first >= 0xe0 ? 2 : first >= 0xc0;
        if (more)
            code &= 0x3fu >> more;
        for (; more && ((uint8_t)*text & 0xc0) == 0x80; more--)
            code = code << 6 | ((uint8_t)*text++ & 0x3f);
        if (code >= 0x10000) {
            code -= 0x10000;
            out[1 + units++] = (uint16_t)(0xd800 | code >> 10);
            code = 0xdc00 | (code & 0x3ff);
        }
        out[1 + units++] = (uint16_t)code;
    }
    out[0] = (uint16_t)units;
    return units;
}

/* The library closes its caches of artists and albums once it has loaded. For
 * the moment of one text they are open again. */
static void set_text(uint32_t cache, uint32_t field, const char *text)
{
    static uint16_t counted[1 + TITLE_UNITS];
    uint8_t *data = RV_FIELD(record, MediaRecord_track_data, uint8_t *);
    uint32_t *flags = &RV_FIELD(data + cache, StringCache_flags, uint32_t);
    uint32_t units = counted_utf16(counted, *text ? text : " ");
    uint32_t closed = *flags & StringCacheFlags_ReadOnly;

    *flags &= ~closed;
    StringCache_ReplaceToken(data + cache, counted + 1, units * 2,
                             &RV_FIELD(record, field, uint32_t));
    *flags |= closed;
}

static void *browser(void)
{
    return RV_FIELD(App, App_browser, void *);
}

static void *game_files(void)
{
    return RV_FIELD(browser(), MediaBrowser_game_audio_files, void *);
}

static int have_file(void)
{
    static const uint8_t frame[4] = {0xff, 0xfb, 0x90, 0x00};
    struct rv_file *file;
    if (rv_file_open(self, FILE_NAME, RV_FILE_READ, &file) == RV_OK) {
        rv_file_close(self, file);
        return 1;
    }
    if (rv_file_open(self, FILE_NAME, RV_FILE_WRITE, &file) != RV_OK)
        return 0;
    rv_file_write(self, file, frame, sizeof frame);
    rv_file_close(self, file);
    return 1;
}

static void make_record(void)
{
    struct {
        uint16_t volume;
        char name[62];
    } path = {.volume = 0, .name = FILE_PATH};
    record = GameAudio_AddFile(browser(), &path, 0, 1000);
    record_list = game_files();
    memset(last, 1, sizeof last);
}

/* The disk still turns after a cable came in, and sleeps by the time the first
 * song is chosen. */
void apple_player_prepare(void)
{
    if (record && record_list != game_files())
        record = NULL;
    if (!record && have_file())
        make_record();
}

/* A library that loads anew takes the record with it. */
int apple_player_stale(void)
{
    return ours && record_list != game_files();
}

static int update_record(void)
{
    static const struct {
        uint16_t cache, field;
    } places[] = {
        {TrackData_title_cache, MediaRecord_title},
        {TrackData_artist_cache, MediaRecord_artist},
        {TrackData_album_cache, MediaRecord_album},
    };
    const char *texts[] = {state.now.title, state.now.artist, state.now.album};

    apple_player_prepare();
    if (!record)
        return 0;
    for (int i = 0; i < 3; i++) {
        if (!strcmp(last[i], texts[i]))
            continue;
        rv_copy_utf8(last[i], sizeof last[i], texts[i]);
        set_text(places[i].cache, places[i].field, texts[i]);
        if (places[i].field == MediaRecord_artist)
            set_text(TrackData_display_artist_cache, MediaRecord_display_artist, texts[i]);
    }
    RV_FIELD(record, MediaRecord_length_ms, uint32_t) = state.now.duration_ms;
    /* It is one record for every song: an extension such as Lock Screen sees by
     * its ID that there is something else to show. */
    uint32_t told = state.now.duration_ms;
    for (int i = 0; i < 2; i++)
        for (const char *c = texts[i]; *c; c++)
            told = told * 31 + (uint8_t)*c;
    RV_FIELD(record, RECORD_PERSISTENT_ID, uint32_t) = state.now.item;
    RV_FIELD(record, RECORD_PERSISTENT_ID + 4, uint32_t) = told;
    return 1;
}

/* What the table answers ------------------------------------------------------- */

static uint32_t answer_0(void) { return 0; }
static uint32_t answer_1(void) { return 1; }
static uint32_t is_playing(void) { return player_playing() != 0; }
static uint32_t is_paused(void) { return !player_playing(); }
static uint32_t play_state(void) { return player_playing() ? 1 : 2; }
static uint32_t get_order(void)
{
    return state.now.shuffle == SHUFFLE_SMART ? SHUFFLE_SONGS : state.now.shuffle;
}

/* Which of the three words of the bar is chosen. */
static uint32_t get_bar(void) { return player_of_spotify() ? player_mode() : get_order(); }
static uint32_t is_shuffled(void) { return state.now.shuffle != SHUFFLE_OFF; }
static uint32_t get_repeat(void) { return state.now.repeat; }
static uint32_t repeats_one(void) { return state.now.repeat == REPEAT_ONE; }
static uint32_t repeats_all(void) { return state.now.repeat == REPEAT_ALL; }
static uint32_t is_forwarding(void) { return player_scanning() > 0; }
static uint32_t is_rewinding(void) { return player_scanning() < 0; }
static uint32_t is_scanning(void) { return player_scanning() != 0; }
static uint32_t position(void) { return player_position(); }

static uint32_t remaining(void)
{
    uint32_t at = player_position(), length = player_length();
    return length > at ? length - at : 0;
}

/* "3 of 12" is Apple's own text over these two. */
static uint32_t place(void)
{
    return state.now.index ? state.now.index - 1u : 0;
}

static uint32_t places(void)
{
    return state.now.count ? state.now.count : 1;
}

static uint32_t copy_item(void *player, void *out)
{
    uint32_t item[MediaItem_bytes / 4], reference[ITEM_REFERENCE_BYTES / 4] = {0};
    (void)player;
    if (!record)
        return 0;
    MediaItem_InitFromRecord((struct MediaItem *)item, record, 0);
    ItemReference_FromItem(reference, item);
    ItemReference_Assign(out, reference);
    MediaItem_Destroy((struct MediaItem *)item);
    return 1;
}

static uint32_t give_item(void *player, struct MediaItem *out)
{
    uint32_t item[MediaItem_bytes / 4];
    (void)player;
    if (!record)
        return 0;
    MediaItem_InitFromRecord((struct MediaItem *)item, record, 0);
    MediaItem_Assign(out, (struct MediaItem *)item);
    MediaItem_Destroy((struct MediaItem *)item);
    return 1;
}

/* The cover as Apple's own code hands it out, the same one for every size that
 * is asked for. Without one Apple shows its note, and never the cover of the
 * iPod's own song that waits behind ours. */
static void give_cover(void *player, uint32_t *out, uint8_t *there, int format)
{
    const uint8_t *cover = player_cover();
    (void)player;
    (void)format;
    *there = 0;
    memset(out, 0, PICTURE_WORDS * sizeof *out);
    if (!cover)
        return;
    out[PICTURE_PIXELS] = (uint32_t)(cover + BMap_payload);
    out[PICTURE_WIDTH] = out[PICTURE_HEIGHT] = ART_EDGE;
    out[PICTURE_ROW] = 2 * RV_CANVAS_BMAP_PITCH(ART_EDGE);
    out[PICTURE_FORMAT] = BMapFormat_RGB565;
    *there = 1;
}

/* The song that plays, whichever place of the queue is asked for: Apple's code
 * does not look whether it got something. */
static void *new_item(void *player)
{
    (void)player;
    void *item = record ? Runtime_OperatorNew(MediaItem_bytes) : NULL;
    if (item)
        MediaItem_InitFromRecord(item, record, 0);
    return item;
}

static uint32_t toggle(void) { player_toggle(); return 1; }
static uint32_t pause(void) { player_pause(); return 1; }
static uint32_t resume(void) { player_resume(); return 1; }
static uint32_t next(void) { player_next(); return 1; }
static uint32_t previous(void) { player_previous(); return 1; }
static uint32_t forward(void) { player_scan(1); return 1; }
static uint32_t rewind(void) { player_scan(-1); return 1; }
static uint32_t stop_scan(void) { player_scan(0); return 1; }

static uint32_t seek(void *player, uint32_t ms)
{
    (void)player;
    player_seek(ms);
    return 1;
}

static uint32_t set_order(void *player, uint32_t mode)
{
    (void)player;
    player_shuffle(mode == AS_SETTINGS_SAY ? platform_shuffle() : mode);
    return 1;
}

static uint32_t set_repeat(void *player, uint32_t mode)
{
    (void)player;
    player_repeat(mode == AS_SETTINGS_SAY ? platform_repeat() : mode);
    return 1;
}

/* The radio starts, the iPod becomes a disk or a remote says stop: Now Playing
 * goes, as it does for a song of the iPod.
 *
 * Apple's code that empties the playing list, for a song of another extension,
 * comes here as well because our song plays. Apple's own stop empties the list
 * unless its player stands still already; without this the next song would
 * start with no source and crash. */
static uint32_t stop(void *player)
{
    typedef uint32_t (*stop_fn)(void *);
    player_give_back();
    if (MediaPlayer_IsStopped(player)) {
        MediaPlayer_ResetPlaybackList(player);
        return 1;
    }
    return ((stop_fn)apples_player[MediaPlayer_stop_method / 4])(player);
}

/* Something starts a song of the iPod itself: it gets the player's own table.
 * But Now Playing asks for the current one each time it is opened. Ours goes
 * on as it is; Apple's player would take over with the song it has, and crash
 * when it has none yet. */
static int play_index(void *player, int index, uint32_t flag, uint32_t ms, uint32_t last)
{
    if (index == THE_CURRENT)
        return 1;
    player_give_back();
    return MediaPlayer_PlayIndex(player, index, (uint8_t)flag, ms, last);
}

static int screen_plays_index(uint8_t *ui, int index, uint32_t flag, uint32_t ms, uint32_t last)
{
    return play_index(ui - PLAYER_UI, index, flag, ms, last);
}

#define ON_SCREEN(method) (PLAYER_UI_TABLE + (method))

static const struct {
    uint16_t method;
    void *answer;
} answers[] = {
    {ON_SCREEN(UI_SET_ORDER), set_order},
    {ON_SCREEN(UI_GET_ORDER), get_bar},
    {ON_SCREEN(UI_REORDER), answer_1},
    {ON_SCREEN(UI_PLAY_INDEX), screen_plays_index},
    {ON_SCREEN(UI_STOP), pause},
    {ON_SCREEN(UI_TOGGLE), toggle},
    {ON_SCREEN(UI_FORWARD), forward},
    {ON_SCREEN(UI_REWIND), rewind},
    {ON_SCREEN(UI_STOP_SCAN), stop_scan},
    {ON_SCREEN(UI_SEEK), seek},
    {ON_SCREEN(UI_NEXT), next},
    {ON_SCREEN(UI_PREVIOUS), previous},
    {ON_SCREEN(UI_LYRICS), answer_0},
    {ON_SCREEN(UI_INDEX), place},
    {ON_SCREEN(UI_COPY_ITEM), copy_item},
    {ON_SCREEN(UI_NEW_ITEM), new_item},
    {ON_SCREEN(UI_COUNT), places},
    {ON_SCREEN(UI_NEW_ITEM_AT), new_item},
    {ON_SCREEN(UI_POSITION), position},
    {ON_SCREEN(UI_REMAINING), remaining},
    {ON_SCREEN(UI_STATE), play_state},
    {ON_SCREEN(UI_PLAYING), is_playing},
    {ON_SCREEN(UI_PAUSED), is_paused},
    {ON_SCREEN(UI_FORWARDING), is_forwarding},
    {ON_SCREEN(UI_REWINDING), is_rewinding},
    {ON_SCREEN(UI_SCANNING), is_scanning},
    {ON_SCREEN(UI_STOPPED), answer_0},
    {ON_SCREEN(UI_SHUFFLED), is_shuffled},
    {ON_SCREEN(UI_REPEATS_ONE), repeats_one},
    {ON_SCREEN(UI_REPEATS_ALL), repeats_all},

    {PLAYER_SET_REPEAT, set_repeat},
    {PLAYER_GET_REPEAT, get_repeat},
    {PLAYER_SET_ORDER, set_order},
    {PLAYER_GET_ORDER, get_order},
    {PLAYER_REORDER, answer_1},
    {PLAYER_PAUSE, pause},
    {PLAYER_RESUME, resume},
    {PLAYER_TOGGLE, toggle},
    {PLAYER_FORWARD, forward},
    {PLAYER_REWIND, rewind},
    {PLAYER_STOP_SCAN, stop_scan},
    {MediaPlayer_seek_method, seek},
    {PLAYER_NEXT, next},
    {PLAYER_PREVIOUS, previous},
    {MediaPlayer_play_index_method, play_index},
    {MediaPlayer_stop_method, stop},
    {MediaPlayer_current_item_method, give_item},
    {MediaPlayer_current_artwork_method, give_cover},
    {PLAYER_POSITION, position},
    {PLAYER_REMAINING, remaining},
    {PLAYER_PLAYING, is_playing},
    {PLAYER_PAUSED, is_paused},
    {PLAYER_FORWARDING, is_forwarding},
    {PLAYER_REWINDING, is_rewinding},
    {PLAYER_SCANNING, is_scanning},
    {PLAYER_STOPPED, answer_0},
    {PLAYER_SHUFFLED, is_shuffled},
    {PLAYER_REPEATS_ONE, repeats_one},
    {PLAYER_REPEATS_ALL, repeats_all},
    /* This song cannot go into the On-The-Go playlist: the menu under a long
     * Select leaves its row out for a list that is On-The-Go itself. */
    {PLAYER_ON_THE_GO, answer_1},
};

/* The headphones' volume ----------------------------------------------------------

 * With headphones at the Raspberry Pi the wheel sets theirs. Apple's volume
 * shows it meanwhile, and gets its own back afterwards. */

static uint8_t headphones, applying;
static uint32_t own_level;

typedef void (*apply_fn)(void *, uint32_t, int);

static uint32_t volume_method(uint32_t method)
{
    typedef uint32_t (*getter)(void *);
    void *volume = Volume_Get();
    return RV_METHOD(volume, method, getter)(volume);
}

static void apples_apply(void *volume, uint32_t level, int notify)
{
    ((apply_fn)apples_volume[Volume_apply_method / 4])(volume, level, notify);
}

/* In the place of Apple's: the volume changes. */
static void apply_volume(void *volume, uint32_t level, int notify)
{
    uint32_t most = volume_method(VOLUME_MOST);
    apples_apply(volume, level, notify);
    if (!applying && most)
        player_turn_volume((int)((level * 100 + most / 2) / most));
}

static void build_volume_table(void)
{
    if (apples_volume)
        return;
    apples_volume = RV_FIELD(Volume_Get(), 0, const uint32_t *);
    memcpy(volume_table, (const uint8_t *)apples_volume - APPLE_TABLE_HEAD, sizeof volume_table);
    volume_table[(APPLE_TABLE_HEAD + Volume_apply_method) / 4] = (uint32_t)apply_volume;
}

void apple_player_volume(int percent)
{
    void *volume = Volume_Get();
    if (percent < 0 && !headphones)
        return;
    build_volume_table();
    if ((percent >= 0) != headphones) {
        headphones = percent >= 0;
        if (headphones)
            own_level = volume_method(Volume_get_method);
        RV_FIELD(volume, 0, const uint32_t *) =
            headphones ? volume_table + APPLE_TABLE_HEAD / 4 : apples_volume;
        if (!headphones)
            apples_apply(volume, own_level, 1);
    }
    if (!headphones)
        return;
    applying = 1;
    apples_apply(volume, ((uint32_t)percent * volume_method(VOLUME_MOST) + 50) / 100, 1);
    applying = 0;
}

/* The power controller ------------------------------------------------------------- */

enum { POWER_AGAIN_MS = 500 };

static void tell_power(uint32_t event)
{
    PowerController_PostEvent(PowerController_Get(), event);
}

/* Every poll. The state is looked at instead of remembered: the light, the Hold
 * switch and Apple's own songs change it too. */
void apple_player_power(void)
{
    static uint32_t told_ms;
    if (!ours || !PowerController_Instance || clock_ms - told_ms < POWER_AGAIN_MS)
        return;
    told_ms = clock_ms;
    uint32_t state_now = RV_FIELD(PowerController_Instance, POWER_STATE, uint32_t);
    if (player_playing()) {
        if (state_now == POWER_LIT || state_now == POWER_DARK || state_now == POWER_NOTICE_DARK)
            tell_power(POWER_EVENT_PLAYS);
    } else if (state_now >= POWER_PLAYS_LIT && state_now <= POWER_PLAYS_LOCKED) {
        tell_power(POWER_EVENT_STOPS);
    }
}

/* Taking over ---------------------------------------------------------------------- */

static void pause_ipod(void)
{
    if (rv_player_playing())
        MediaPlayer_TogglePlayback(MediaPlayer_GetInstance());
}

static void refresh_model(void *model)
{
    NowPlayingModel_RefreshCurrentItem(model);
    NowPlayingModel_FollowState(model);
}

static void notify(uint32_t type, uint32_t property)
{
    Model_Notify(NowPlayingModel_Get(), type, property);
}

static void swap(int to_ours)
{
    uint8_t *player = MediaPlayer_GetInstance();
    uint32_t lock = rv_irq_save();
    RV_FIELD(player, 0, const uint32_t *) =
        to_ours ? table + APPLE_TABLE_HEAD / 4 : apples_player;
    RV_FIELD(player, PLAYER_UI, const uint32_t *) =
        to_ours ? table + (APPLE_TABLE_HEAD + PLAYER_UI_TABLE) / 4 : apples_ui;
    rv_irq_restore(lock);
    ours = (uint8_t)to_ours;
}

/* 0 when another extension has a table of its own there. */
static int build_tables(void)
{
    uint8_t *player = MediaPlayer_GetInstance();
    if (RV_FIELD(player, 0, uint32_t) != PLAYER_TABLE ||
        RV_FIELD(player, PLAYER_UI, uint32_t) != PLAYER_TABLE + PLAYER_UI_TABLE)
        return 0;
    if (apples_player)
        return 1;
    apples_player = RV_FIELD(player, 0, const uint32_t *);
    apples_ui = RV_FIELD(player, PLAYER_UI, const uint32_t *);
    memcpy(table, (const uint8_t *)apples_player - APPLE_TABLE_HEAD, sizeof table);
    for (uint32_t i = 0; i < RV_COUNT(answers); i++)
        table[(APPLE_TABLE_HEAD + answers[i].method) / 4] = (uint32_t)answers[i].answer;
    return 1;
}

int apple_player_take(void)
{
    if (!build_tables() || !update_record())
        return 0;
    pause_ipod();
    swap(1);
    return 1;
}

void apple_player_release(void)
{
    swap(0);
    if (!rv_player_playing())
        tell_power(POWER_EVENT_STOPS);
    refresh_model(NowPlayingModel_Get());
    notify(Property_Drawable, PROPERTY_ARTWORK);
}

void apple_player_song(void)
{
    static const void *shown;
    static uint32_t shown_modes;
    if (!ours || !update_record())
        return;
    refresh_model(NowPlayingModel_Get());
    notify(Property_Control, PROPERTY_PROGRESS);
    notify(Property_String, PROPERTY_PLACE);
    uint32_t modes = state.now.shuffle | (uint32_t)state.now.repeat << 8;
    if (shown_modes != modes) {
        shown_modes = modes;
        for (uint32_t property = 0; property < 3; property++)
            notify(Property_Drawable, PROPERTY_MODES + property);
    }
    if (shown != player_cover()) {
        shown = player_cover();
        notify(Property_Drawable, PROPERTY_ARTWORK);
    }
}

static void time_changed(void)
{
    NowPlayingModel_TimeChanged(NowPlayingModel_Get());
}

/* Apple's player says so itself when the time moves on. */
void apple_player_time(void)
{
    if (!ours || !player_length())
        return;
    time_changed();
    if (player_scanning())
        notify(Property_Control, PROPERTY_PROGRESS);
}

void apple_player_push(void)
{
    void *navigator = Navigator_Get();
    void *top = navigator ? RV_FIELD(navigator, Navigator_top_controller, void *) : NULL;
    void *screen = ControllerRegistry_InvokeControllerFactory(
        UI_GetControllerRegistry(), "TMediaNowPlayingCntlr", "TMediaNowPlayingCntlr");
    if (top && screen)
        rv_controller_push(top, screen);
}

/* Hooks ----------------------------------------------------------------------------- */

static void load_cover(void *bitmap, const void *cover)
{
    Bitmap_LoadResource(bitmap, cover, 0, 0);
}

uint32_t apple_player_on_property(uint32_t model, uint32_t type, uint32_t property, uint32_t out,
                                  const void *next)
{
    /* A song whose length nobody knows shows no time. */
    if (ours && !player_length() &&
        (property == PROPERTY_TIMES || property == PROPERTY_REMAINING ||
         property == PROPERTY_PROGRESS))
        return 0;
    if (ours && type == Property_String && property == PROPERTY_PLACE && player_source()) {
        *(const char **)out = player_source();
        return 1;
    }
    uint32_t handled = rv_hook_next(next, model, type, property, out, 0, 0);
    if (ours && handled && type == Property_Drawable && property == PROPERTY_ARTWORK) {
        const void *cover = player_cover();
        if (cover && *(void **)out)
            load_cover(*(void **)out, cover);
    }
    return handled;
}

/* The bar for Shuffle has Spotify's words over a song of Spotify. */
const char *apple_player_word(uint32_t id)
{
    if (!ours || !player_of_spotify())
        return NULL;
    if (id == RES_NowPlaying_ShuffleSongs_String)
        return rv_text(self, RV_TEXT(repeat));
    if (id == RES_NowPlaying_ShuffleAlbums_String)
        return rv_text(self, state.now.shuffle == SHUFFLE_SMART ? RV_TEXT(smart_shuffle)
                                                                : RV_TEXT(shuffle));
    return NULL;
}

/* Apple's code would store the choice as the iPod's own Shuffle, for all its
 * music. Spotify has its own: the mark that something is to be stored goes. */
static void bar_moved(void *controller)
{
    void *view = SelectionModel_FindView(UI_GetSelectionModel(), RES_ShuffleSlider_Option_View);
    void *bar = view ? Object_GetInterface(view, Interface_OptionBar) : NULL;
    if (bar)
        player_wish_mode(OptionBar_GetSelected(bar));
    RV_FIELD(controller, NOW_BAR_MOVED, uint8_t) = 0;
}

/* Select goes round: the bar, the scrubber, Genius, the rating, shuffle. A song
 * of the Raspberry Pi has no Genius and no rating. A step that is not there is
 * taken for the one after it. */
uint32_t apple_player_on_action(uint32_t controller, uint32_t name, uint32_t argument,
                                const void *next)
{
    static const char rating[] = "HandleSelectRating";
    const char *action = (const char *)name;

    if (!ours || !action)
        return rv_hook_next(next, controller, name, argument, 0, 0, 0);
    if (player_of_spotify() && argument != ACTION_ASKED) {
        if (!strcmp(action, "HandleWheelShuffleSlider")) {
            uint32_t handled = rv_hook_next(next, controller, name, argument, 0, 0, 0);
            bar_moved((void *)controller);
            return handled;
        }
        if (!strcmp(action, "HandleSelectShuffleSlider") && player_take_wish()) {
            MusicNowPlaying_ShowDefaultLayout((void *)controller);
            return 1;
        }
    }
    int album = !strcmp(action, "HandleViewAlbum");
    if (album || !strcmp(action, "HandleViewArtist")) {
        if (argument != ACTION_ASKED) {
            /* The menu went without a trace, for a screen that comes at once. */
            MusicNowPlaying_ShowDefaultLayout((void *)controller);
            if (album)
                player_view_album();
            else
                player_view_artist();
        }
        return 1;
    }
    if (!strcmp(action, "HandlePushContextualMenu") && argument != ACTION_ASKED && record &&
        !*state.now.album) {
        uint32_t *kind = &RV_FIELD(record, MediaRecord_media_kind, uint32_t), before = *kind;
        *kind = KIND_UNBROWSED;
        uint32_t handled = rv_hook_next(next, controller, name, argument, 0, 0, 0);
        *kind = before;
        return handled;
    }
    if (!strcmp(action, "HandleSelectProgress")) {
        if (!player_length())
            action = rating;
    } else if (!strcmp(action, "HandleSelectScrub") || !strcmp(action, "HandleSelectGenius")) {
        action = rating;
    }
    return rv_hook_next(next, controller, (uint32_t)action, argument, 0, 0, 0);
}

/* SPDX-License-Identifier: GPL-3.0-only */

/* Where Apple's code asks for what its tables of methods do not cover. Every
 * site here has a name in the core, which keeps a place for each. At places
 * without one it takes eight hooks at most, of all extensions together: with
 * Folder Sync and Skip there was no room for ours. So there are none. */

#include "apple_hooks.h"
#include "osos-2.0.5.h"
#include "rv_sites.h"
#include "rv_ui.h"

uint32_t apple_player_on_property(uint32_t model, uint32_t type, uint32_t property, uint32_t out,
                                  const void *next);
uint32_t apple_player_on_action(uint32_t controller, uint32_t name, uint32_t argument,
                                const void *next);
/* Apple passes the last argument on the stack, where `next` goes first. */
uint32_t apple_list_on_indexed(uint32_t model, uint32_t type, uint32_t property, uint32_t index,
                               const void *next, uint32_t out);
uint32_t apple_flow_on_provider(uint32_t kind, uint32_t selector, const void *next);

/* What a screen says in the place of one of Apple's words, NULL for Apple's,
 * and the picture of Apple's it shows in the place of another, 0 for none. */
const char *apple_flow_word(uint32_t id);
const char *apple_typing_word(uint32_t id);
const char *apple_player_word(uint32_t id);
uint32_t apple_typing_picture(uint32_t id);

static uint32_t on_resource(uint32_t service, uint32_t type, uint32_t id, uint32_t out,
                            const void *next)
{
    if (type == Property_String) {
        const char *word = apple_flow_word(id);
        if (!word)
            word = apple_typing_word(id);
        if (!word)
            word = apple_player_word(id);
        if (word) {
            *(const char **)out = word;
            return 1;
        }
    } else if (type == Property_Bitmap && apple_typing_picture(id)) {
        uint32_t bytes;
        *(void **)out = ResourceBank_GetResource(UI_GetResourceBank(), Resource_BMap,
                                                 apple_typing_picture(id), &bytes);
        return 1;
    }
    return rv_hook_next(next, service, type, id, out, 0, 0);
}

const struct rv_hook apple_hooks[APPLE_HOOKS] = {
    RV_HOOK_FILTER(RV_SITE_NowPlayingModel_Property_slot, apple_player_on_property),
    RV_HOOK_FILTER(RV_SITE_NowPlaying_Action_slot, apple_player_on_action),
    RV_HOOK_FILTER(RV_SITE_NowPlaying_SecondaryAction_slot, apple_player_on_action),
    RV_HOOK_FILTER(RV_SITE_LanguageResourceService_GetResource_slot, on_resource),
    RV_HOOK_FILTER(RV_SITE_Settings_IndexedProperty_slot, apple_list_on_indexed),
    RV_HOOK_FILTER(RV_SITE_AlbumArtworkProvider_Create_call, apple_flow_on_provider),
};

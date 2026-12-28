/* SPDX-License-Identifier: GPL-3.0-only */

/* A sign-in the listener finishes on a phone: a QR code, the address in
 * words and what to do. The Raspberry Pi makes the code; this draws it. */

#include "state.h"
#include "rv_canvas.h"
#include "rv_libc.h"
#include "rv_ui.h"

enum { MODULES = 57, QUIET = 4, SPACE = 150, LEFT = 10, TOP = 16 };

static struct {
    uint8_t size;
    uint8_t bits[(MODULES * MODULES + 7) / 8];
    char address[128], hint[160];
} code;

static uint8_t shown;

/* Rows of the QR code, most significant bit first, without padding. An empty
 * one says that the listener finished. */
void code_receive(struct reader *r)
{
    memset(&code, 0, sizeof code);
    uint8_t size = read_u8(r);
    if (size > MODULES)
        return;
    for (uint32_t i = 0; i < (size * (uint32_t)size + 7) / 8; i++)
        code.bits[i] = read_u8(r);
    read_text(r, code.address, sizeof code.address);
    read_text(r, code.hint, sizeof code.hint);
    code.size = r->bad ? 0 : size;
    if (shown && !code.size && !*code.hint)
        rv_ui_pop(self); /* the phone is done */
    else
        rv_ui_invalidate(self, NULL);
}

static void draw(const struct rv_context *ctx, int width, int height)
{
    (void)ctx;
    struct rv_canvas c;
    rv_canvas_begin(&c, width, height);
    if (!code.size && !*code.hint) {
        rv_canvas_text(&c, 0, 0, width, height, rv_text(self, RV_TEXT(please_wait)), 1,
                       RV_ALIGN_CENTER, RV_CANVAS_DIM);
        return;
    }
    int text_x = LEFT;
    if (code.size) {
        /* Black on white in every theme, with the quiet zone readers need. */
        int all = code.size + 2 * QUIET, module = SPACE / all > 1 ? SPACE / all : 1;
        struct rv_rect paper = {LEFT, TOP, (int16_t)(all * module), (int16_t)(all * module)};
        rv_gfx_fill(&paper, 0xffffffff);
        for (int y = 0; y < code.size; y++)
            for (int x = 0; x < code.size;) {
                int run = 0;
                while (x + run < code.size) {
                    int bit = y * code.size + x + run;
                    if (!(code.bits[bit / 8] & 0x80 >> bit % 8))
                        break;
                    run++;
                }
                if (run) {
                    struct rv_rect dark = {(int16_t)(LEFT + (QUIET + x) * module),
                                           (int16_t)(TOP + (QUIET + y) * module),
                                           (int16_t)(run * module), (int16_t)module};
                    rv_gfx_fill(&dark, 0xff000000);
                }
                x += run ? run : 1;
            }
        text_x = LEFT + all * module + 12;
    }
    int y = rv_gfx_paragraph(text_x, TOP, width - text_x - 8, RV_FONT_TEXT,
                             c.colors[RV_CANVAS_TEXT], code.hint, 7);
    (void)y;
    rv_canvas_text(&c, 4, height - 32, width - 8, 20, code.address, 0, RV_ALIGN_CENTER,
                   RV_CANVAS_PARAGRAPH);
}

static int input(const struct rv_context *ctx, const struct rv_input *in)
{
    (void)ctx;
    return in->button != RV_BUTTON_MENU || in->kind == RV_INPUT_WHEEL;
}

static void opened(const struct rv_context *ctx)
{
    (void)ctx;
    shown = 1;
}

static void closed(const struct rv_context *ctx)
{
    (void)ctx;
    shown = 0;
    memset(&code, 0, sizeof code);
}

const struct rv_screen code_screen =
    RV_SCREEN_CANVAS("code", RV_TEXT(sign_in), draw, input, .opened = opened,
                     .closed = closed);

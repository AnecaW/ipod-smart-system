# SPDX-License-Identifier: GPL-3.0-only
# PORT: how the cable and the sound work on a core older than API 2.37. `own` has
# a driver of its own; `mailbox` is for the emulator, see ipod/emulator.
PORT ?= own
PORT_own := port_own.c port_own_function.c port_own_sound.c
PORT_mailbox := port_mailbox.c
main_SOURCES := main.c link.c model.c browse.c lists.c wireless.c player.c flow.c typing.c glyphs.c \
                sound.c code.c phone.c port.c
# Apple's routines return with `mov pc, lr`, which needs an ARM caller.
main_ARM_SOURCES := apple_player.c apple_flow.c apple_lists.c apple_typing.c apple_glyphs.c \
                    apple_status.c \
                    apple_hooks.c platform.c $(PORT_$(PORT))
EXTRA_CFLAGS := -I../../protocol
include $(or $(SDK),$(error set SDK to the RepriseOS RVX SDK))/rv.mk

# SPDX-License-Identifier: GPL-3.0-only
main_SOURCES := main.c screen.c face.c clock.c color.c shared.c thumb.c
# art.c calls Apple's artwork routines: ARM, so their return can't land in Thumb.
main_ARM_SOURCES := art.c
editor_SOURCES := editor.c face.c clock.c color.c shared.c
include $(or $(SDK),$(error set SDK to the RepriseOS RVX SDK))/rv.mk

# The original refuses the linker's ARM/Thumb stubs here. The SDK links them
# relative to the program counter by now (--pic-veneer in rv.mk), so they still
# work where the loader puts the module.

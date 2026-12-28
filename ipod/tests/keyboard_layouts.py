#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Compares clickwheel keyboard layouts with a keystroke-level model: what
Apple's own strip of letters costs beside keyboards made for the purpose
(documentation/DECISIONS.md, 12).

The selection moves with the wheel (one key per step, wrapping) and, on a
grid, with Previous and Next (one row, same column). Apple's strip has ends,
and Next writes the space. The cost of a character is the cheapest way from
the last key plus Select. The times are assumptions, stated here so they can
be challenged; the ranking is checked over a range of them.
`python3 keyboard_layouts.py` prints the table."""

import itertools

STEP_S, JUMP_S, SELECT_S, START_S = 0.055, 0.22, 0.18, 0.20

TEXT = [
    "daft punk", "random access memories", "the national", "stromae", "radiohead",
    "in rainbows", "amelie lens", "tame impala", "netsky", "boards of canada",
    "bluebird7", "ourhouse", "correcthorse", "welkom", "summer", "familie",
    "navidrome", "ann", "music", "server",
]

APPLES = "Apple's strip, as in Search"
LAYOUTS = {
    APPLES: ["abcdefghijklmnopqrstuvwxyz"],
    "strip a-z, wrapping": ["abcdefghijklmnopqrstuvwxyz "],
    "grid a-z, 3 x 9": ["abcdefghi", "jklmnopqr", "stuvwxyz "],
    "grid qwerty, 10-9-8": ["qwertyuiop", "asdfghjkl", "zxcvbnm "],
    "grid azerty, 10-10-7": ["azertyuiop", "qsdfghjklm", "wxcvbn "],
    "grid by frequency, 3 x 9": ["eainrtosl", "udmhcgbpk", "yfwvjxzq "],
}


def cost(rows, a, b, step=STEP_S, jump=JUMP_S):
    order = "".join(rows)
    place = {c: (r, i) for r, row in enumerate(rows) for i, c in enumerate(row)}
    best = 9.0
    row, column = place[a]
    for jumps in range(len(rows)):
        for sign in (1, -1) if jumps else (1,):
            target = rows[(row + sign * jumps) % len(rows)]
            start = order.index(target[min(column, len(target) - 1)])
            away = abs(order.index(b) - start)
            away = min(away, len(order) - away)
            best = min(best, jumps * jump + away * step)
    return best


def seconds_on_the_strip(letters, step=STEP_S):
    total = count = 0
    for word in TEXT:
        at = 0
        for c in filter(lambda c: c.isalpha() or c == " ", word):
            if c != " ":
                away = abs(letters.index(c) - at)
                total += away * step + (START_S if away else 0)
                at = letters.index(c)
            total += SELECT_S
            count += 1
    return total / count


def seconds_per_character(rows, **times):
    if rows is LAYOUTS[APPLES]:
        return seconds_on_the_strip(rows[0], **times)
    total = count = 0
    for word in TEXT:
        for a, b in itertools.pairwise(rows[0][0] + word):
            if not b.isalpha() and b != " ":
                continue
            a = a if a.isalpha() or a == " " else rows[0][0]
            total += (START_S if a != b else 0) + cost(rows, a, b, **times) + SELECT_S
            count += 1
    return total / count


def main():
    print(f"{'layout':28}{'s/char':>8}{'slow wheel':>12}{'fast wheel':>12}")
    for name, rows in LAYOUTS.items():
        print(f"{name:28}{seconds_per_character(rows):8.2f}"
              f"{seconds_per_character(rows, step=0.09):12.2f}"
              f"{seconds_per_character(rows, step=0.035):12.2f}")


if __name__ == "__main__":
    main()

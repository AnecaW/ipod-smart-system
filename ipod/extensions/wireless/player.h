/* SPDX-License-Identifier: GPL-3.0-only */

/* What the Raspberry Pi plays, in Apple's own Now Playing. player.c decides
 * what the screen says and what its buttons do. apple_player.c answers in
 * Apple's place, and the simulator has a stand-in for it. All of it runs on
 * the UI task. */

#ifndef PLAYER_H
#define PLAYER_H
#include <stdint.h>

struct level;
struct now;
struct row;

/* From the messages: the song or its state has changed. */
void player_follow(void);
void player_lost(void); /* the Raspberry Pi has gone or starts afresh */
/* A song was chosen: the screen shows it at once, and what the Raspberry Pi
 * still tells of the song before it is passed over. `album` is the row of its
 * album when there is one. */
void player_expect(struct level *level, uint32_t index, const struct row *album);
void player_expect_failed(void);
int player_awaits(const struct now *told); /* NULL for news that names no song */
/* The state to show: news from before Play was pressed does not undo it. */
uint8_t player_heeds(uint8_t told);
void player_cover_came(void);
void player_output_changed(void);
void player_tick(void); /* every poll */
/* Opens Now Playing with the Raspberry Pi's song. */
void player_show(void);
int player_shown(void); /* Apple's player tells of the Raspberry Pi's song */
/* A song of the iPod itself starts: Apple's player is Apple's again. */
void player_give_back(void);
void player_unload(void);

/* What Apple's code asks. */
int player_playing(void);
uint32_t player_position(void); /* ms */
uint32_t player_length(void);
int player_scanning(void); /* 1 forward, -1 back */
const void *player_cover(void); /* a BMap of 128 x 128, NULL for none */
/* The line of the queue, "3 of 12", for a source that has no queue; else NULL. */
const char *player_source(void);

/* What its buttons do. */
void player_toggle(void);
void player_pause(void);
void player_resume(void);
void player_next(void);
void player_previous(void);
void player_scan(int direction); /* 0 ends it */
void player_seek(uint32_t ms);
void player_shuffle(uint32_t mode); /* a SHUFFLE_ */
void player_repeat(uint32_t mode);  /* a REPEAT_ */
/* Spotify's three in Apple's bar for Shuffle, which has room for no more. */
enum { SPOTIFY_OFF, SPOTIFY_REPEAT, SPOTIFY_SHUFFLE };
int player_of_spotify(void); /* a song of Spotify is shown */
uint32_t player_mode(void);  /* a SPOTIFY_ */
void player_wish_mode(uint32_t mode); /* the wheel is on it: it counts once it rests */
int player_take_wish(void);  /* at once; 0 when there was none */
void player_view_album(void);
void player_view_artist(void);
void player_turn_volume(int percent); /* of headphones at the Raspberry Pi */

/* apple_player.c: puts the above in Apple's place. */
void apple_player_prepare(void); /* once connected, for a quick first song */
int apple_player_take(void); /* 0 when Apple's player cannot be taken */
void apple_player_release(void);
void apple_player_song(void);  /* the song, its state or its cover has changed */
void apple_player_time(void);  /* a second has passed */
void apple_player_volume(int percent); /* what the headphones have, -1 for the iPod's own */
void apple_player_power(void); /* every poll: Apple's power controller learns that music plays */
void apple_player_push(void);
int apple_player_stale(void); /* the library was loaded anew: apple_player_song */

#endif

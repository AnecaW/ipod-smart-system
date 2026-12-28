/* SPDX-License-Identifier: GPL-3.0-only */

/* What rv_usb.h and rv_pcm.h do, for an iPod whose RepriseOS came before them
 * (API 2.37). It is the core's own code made part of this extension: the
 * picker (port_own.c) from payload/rvx/usb.c and accessory_usb.c, the function
 * host (port_own_function.c) from usb_function.c and irq.c, and the headphone
 * output (port_own_sound.c) from pcm.c, of github.com/RepriseOS/repriseos by
 * the RepriseOS contributors. Changed in December 2026: it serves one
 * extension and one kind of function, goes without the core's hooks, and takes
 * everything back when the module goes.
 *
 * On a newer core none of it runs (port.c). */

#ifndef PORT_OWN_H
#define PORT_OWN_H
#include "port.h"

/* port_own.c */
int own_restart(void); /* the computer looks at the iPod anew; 0 when it cannot */
void own_let_go(void); /* the function closes */

/* port_own_function.c. All on the UI task. Connecting and disconnecting say
 * what the computer gets from the next restart on: own_function_change carries
 * it out, while Apple's device loop does not run. */
int own_function_connect(void);
void own_function_disconnect(void);
int own_function_loop_runs(void);
void own_function_change(void);
void own_function_tick(void); /* ten times a second while it is connected */
void own_function_unload(void);

#endif

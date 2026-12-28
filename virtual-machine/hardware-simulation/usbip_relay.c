/* SPDX-License-Identifier: GPL-3.0-only */

/* Plugs the virtual iPod into this Linux: usbip_relay [HOST] [PORT], as root.
 *
 * It imports the iPod over USB/IP and hands the kernel's vhci-hcd one end of
 * a socket pair. On a real port the host controller finishes each isochronous
 * transfer in its own millisecond; over the emulator's network that answer
 * comes many milliseconds late and the sound crawls. The relay plays the
 * controller's clock: it finishes those transfers on time and passes their
 * packets on. All other transfers go through and wait for the iPod. */

#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netdb.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/timerfd.h>
#include <time.h>
#include <unistd.h>

enum { SUBMIT = 1, UNLINK, RET_SUBMIT, RET_UNLINK, HEAD = 48, PENDING = 256, LARGEST = 1 << 20 };
#define MS 1000000ll
#define LATE (250 * MS) /* made up for: a real controller is never late */

struct pending {
    uint32_t number, length, packets;
    int64_t due;
    uint8_t table[16 * 64];
};
static struct pending waiting[PENDING];
static unsigned first, count;
static uint32_t ours[4096], inward[4096]; /* by number, modulo */
static int64_t due;
static uint8_t buffer[LARGEST];

static void fail(const char *what)
{
    perror(what);
    exit(1);
}

static int64_t now(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000000000ll + t.tv_nsec;
}

static void get(int fd, void *data, size_t bytes)
{
    for (uint8_t *at = data; bytes;) {
        ssize_t n = read(fd, at, bytes);
        if (n <= 0)
            exit(0); /* the cable came out */
        at += n;
        bytes -= (size_t)n;
    }
}

static void put(int fd, const void *data, size_t bytes)
{
    for (const uint8_t *at = data; bytes;) {
        ssize_t n = write(fd, at, bytes);
        if (n <= 0)
            exit(0);
        at += n;
        bytes -= (size_t)n;
    }
}

static uint32_t word(const uint8_t *head, int n)
{
    uint32_t value;
    memcpy(&value, head + 4 * n, 4);
    return ntohl(value);
}

static void set(uint8_t *head, int n, uint32_t value)
{
    value = htonl(value);
    memcpy(head + 4 * n, &value, 4);
}

static void arm(int timer)
{
    struct itimerspec t = {0};
    if (count) {
        int64_t at = waiting[first].due;
        t.it_value.tv_sec = at / 1000000000ll;
        t.it_value.tv_nsec = at % 1000000000ll;
    }
    timerfd_settime(timer, TFD_TIMER_ABSTIME, &t, NULL);
}

static void finish_due(int kernel, int timer)
{
    while (count && waiting[first].due <= now()) {
        struct pending *p = waiting + first;
        uint8_t reply[HEAD + sizeof p->table] = {0};
        set(reply, 0, RET_SUBMIT);
        set(reply, 1, p->number);
        set(reply, 6, p->length);
        set(reply, 8, p->packets);
        for (uint32_t i = 0; i < p->packets; i++) {
            memcpy(reply + HEAD + 16 * i, p->table + 16 * i, 8);
            memcpy(reply + HEAD + 16 * i + 8, p->table + 16 * i + 4, 4); /* all of it went */
        }
        put(kernel, reply, HEAD + 16 * p->packets);
        first = (first + 1) % PENDING;
        count--;
    }
    arm(timer);
}

static void unlink_one(int kernel, int ipod, uint8_t *head, int timer)
{
    uint32_t victim = word(head, 5);
    int found = 0;
    for (unsigned i = 0; i < count; i++)
        if (waiting[(first + i) % PENDING].number == victim) {
            for (unsigned j = i; j + 1 < count; j++)
                waiting[(first + j) % PENDING] = waiting[(first + j + 1) % PENDING];
            count--;
            found = 1;
            break;
        }
    if (!found && word(head, 4) != 2) {
        /* `inward` stays: the iPod's answer may be on its way with its data. */
        put(ipod, head, HEAD);
        return;
    }
    uint8_t reply[HEAD] = {0};
    set(reply, 0, RET_UNLINK);
    set(reply, 1, word(head, 1));
    set(reply, 5, found ? (uint32_t)-ECONNRESET : 0);
    put(kernel, reply, HEAD);
    arm(timer);
}

static void from_kernel(int kernel, int ipod, int timer)
{
    get(kernel, buffer, HEAD);
    uint32_t number = word(buffer, 1), in = word(buffer, 3), endpoint = word(buffer, 4);
    if (word(buffer, 0) == UNLINK) {
        unlink_one(kernel, ipod, buffer, timer);
        return;
    }
    uint32_t length = word(buffer, 6), packets = word(buffer, 8), bytes = in ? 0 : length;
    if (endpoint == 2) {
        if (packets > 64 || count == PENDING || length > LARGEST - 2048)
            exit(1);
        get(kernel, buffer + HEAD, bytes + 16 * packets);
        struct pending *p = waiting + (first + count++) % PENDING;
        *p = (struct pending){.number = number, .length = length, .packets = packets};
        memcpy(p->table, buffer + HEAD + bytes, 16 * packets);
        int64_t t = now();
        due = (due > t - LATE ? due : t - LATE) + packets * MS;
        p->due = due;
        ours[number % 4096] = number;
        put(ipod, buffer, HEAD + bytes + 16 * packets);
        arm(timer);
        return;
    }
    if (in)
        inward[number % 4096] = number;
    get(kernel, buffer + HEAD, bytes);
    put(ipod, buffer, HEAD + bytes);
}

static void from_ipod(int ipod, int kernel)
{
    get(ipod, buffer, HEAD);
    uint32_t number = word(buffer, 1), length = word(buffer, 6), packets = word(buffer, 8);
    if (word(buffer, 0) == RET_SUBMIT && ours[number % 4096] == number) {
        ours[number % 4096] = 0;
        get(ipod, buffer + HEAD, 16 * packets);
        return;
    }
    uint32_t bytes = 0;
    if (word(buffer, 0) == RET_SUBMIT && inward[number % 4096] == number) {
        inward[number % 4096] = 0;
        bytes = length;
    }
    get(ipod, buffer + HEAD, bytes);
    put(kernel, buffer, HEAD + bytes);
}

static int import_ipod(const char *host, const char *port, uint32_t *device, uint32_t *speed)
{
    struct addrinfo wanted = {.ai_socktype = SOCK_STREAM}, *found;
    if (getaddrinfo(host, port, &wanted, &found))
        fail("host");
    int fd = socket(found->ai_family, SOCK_STREAM, 0), on = 1;
    if (connect(fd, found->ai_addr, found->ai_addrlen))
        fail("connect");
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &on, sizeof on);
    uint8_t ask[40] = {0x01, 0x11, 0x80, 0x03}, reply[320];
    strcpy((char *)ask + 8, "1-1");
    put(fd, ask, sizeof ask);
    get(fd, reply, 8);
    if (word(reply, 1)) {
        fprintf(stderr, "the iPod is not in Wireless mode\n");
        exit(1);
    }
    get(fd, reply, 312);
    *device = word(reply + 288, 0) << 16 | word(reply + 288, 1);
    *speed = word(reply + 288, 2);
    return fd;
}

int main(int argc, char **argv)
{
    uint32_t device, speed;
    int ipod = import_ipod(argc > 1 ? argv[1] : "10.0.2.2", argc > 2 ? argv[2] : "3240", &device,
                           &speed);
    if (system("modprobe vhci-hcd"))
        exit(1);
    const char *root = "/sys/devices/platform/vhci_hcd.0";
    char path[128], line[256];
    snprintf(path, sizeof path, "%s/status", root);
    FILE *file = fopen(path, "r");
    if (!file)
        fail(path);
    int port = -1, number, status;
    while (port < 0 && fgets(line, sizeof line, file))
        if (sscanf(line, "hs %d %d", &number, &status) == 2 && status == 4)
            port = number;
    fclose(file);
    int pair[2];
    if (port < 0 || socketpair(AF_UNIX, SOCK_STREAM, 0, pair))
        fail("port");
    snprintf(path, sizeof path, "%s/attach", root);
    int attach = open(path, O_WRONLY);
    int bytes = snprintf(line, sizeof line, "%d %d %u %u", port, pair[0], device, speed);
    if (attach < 0 || write(attach, line, (size_t)bytes) != bytes)
        fail("attach");
    close(attach);
    close(pair[0]);
    printf("attached to virtual port %d\n", port);
    fflush(stdout);
    if (daemon(0, 0))
        fail("daemon");
    int kernel = pair[1], timer = timerfd_create(CLOCK_MONOTONIC, TFD_NONBLOCK);
    struct pollfd polls[3] = {{timer, POLLIN, 0}, {kernel, POLLIN, 0}, {ipod, POLLIN, 0}};
    for (;;) {
        if (poll(polls, 3, -1) < 0 && errno != EINTR)
            return 1;
        if (polls[0].revents) {
            uint64_t ticks;
            (void)!read(timer, &ticks, sizeof ticks);
            finish_due(kernel, timer);
        }
        if (polls[1].revents)
            from_kernel(kernel, ipod, timer);
        if (polls[2].revents)
            from_ipod(ipod, kernel);
    }
}

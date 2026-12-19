#define _DEFAULT_SOURCE
#include "lcdcore.h"

#include <errno.h>
#include <fcntl.h>
#include <linux/spi/spidev.h>
#include <math.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

static inline int clampi(int v, int lo, int hi) { return v < lo ? lo : (v > hi ? hi : v); }

/* 채널마다 (src*a + dst*(255-a) + 127) / 255 */
static inline uint16_t blend565(uint16_t dst, uint16_t src, int a) {
    int sr = src >> 11, sg = (src >> 5) & 63, sb = src & 31;
    int dr = dst >> 11, dg = (dst >> 5) & 63, db = dst & 31;
    int r = (sr * a + dr * (255 - a) + 127) / 255;
    int g = (sg * a + dg * (255 - a) + 127) / 255;
    int b = (sb * a + db * (255 - a) + 127) / 255;
    return (uint16_t)((r << 11) | (g << 5) | b);
}

static inline int floordiv16(int v) { return v >= 0 ? v / 16 : -((-v + 15) / 16); }

void lc_fill(uint16_t *fb, int w, int h, uint16_t c) {
    for (int i = 0; i < w * h; i++) fb[i] = c;
}

void lc_fill_rect(uint16_t *fb, int w, int h, int x, int y, int rw, int rh, uint16_t c) {
    int x0 = clampi(x, 0, w), x1 = clampi(x + rw, 0, w);
    int y0 = clampi(y, 0, h), y1 = clampi(y + rh, 0, h);
    for (int yy = y0; yy < y1; yy++)
        for (int xx = x0; xx < x1; xx++) fb[yy * w + xx] = c;
}

void lc_blend_rect(uint16_t *fb, int w, int h, int x, int y, int rw, int rh, uint16_t c, int alpha) {
    int a = clampi(alpha, 0, 255);
    int x0 = clampi(x, 0, w), x1 = clampi(x + rw, 0, w);
    int y0 = clampi(y, 0, h), y1 = clampi(y + rh, 0, h);
    for (int yy = y0; yy < y1; yy++)
        for (int xx = x0; xx < x1; xx++) fb[yy * w + xx] = blend565(fb[yy * w + xx], c, a);
}

void lc_blit_mask(uint16_t *fb, int w, int h, int x, int y, const uint8_t *mask, int mw, int mh, uint16_t c) {
    int x0 = clampi(x, 0, w), x1 = clampi(x + mw, 0, w);
    int y0 = clampi(y, 0, h), y1 = clampi(y + mh, 0, h);
    for (int yy = y0; yy < y1; yy++) {
        const uint8_t *row = mask + (yy - y) * mw;
        for (int xx = x0; xx < x1; xx++) {
            int a = row[xx - x];
            if (a == 0) continue;
            fb[yy * w + xx] = (a == 255) ? c : blend565(fb[yy * w + xx], c, a);
        }
    }
}

/* 브레젠험 선: 양 끝점 포함, 화면 밖 점은 버린다. */
void lc_line(uint16_t *fb, int w, int h, int x0, int y0, int x1, int y1, uint16_t c) {
    int dx = x1 > x0 ? x1 - x0 : x0 - x1, sx = x0 < x1 ? 1 : -1;
    int dy = y1 > y0 ? -(y1 - y0) : -(y0 - y1), sy = y0 < y1 ? 1 : -1;
    int err = dx + dy;
    for (;;) {
        if (x0 >= 0 && x0 < w && y0 >= 0 && y0 < h) fb[y0 * w + x0] = c;
        if (x0 == x1 && y0 == y1) break;
        int e2 = 2 * err;
        if (e2 >= dy) { err += dy; x0 += sx; }
        if (e2 <= dx) { err += dx; y0 += sy; }
    }
}

void lc_bars(uint16_t *fb, int w, int h, int x, int y, int bw, int gap, int maxh, int n,
             const uint8_t *levels, const uint8_t *peaks, uint16_t c_bar, uint16_t c_peak, uint16_t c_dim) {
    for (int i = 0; i < n; i++) {
        int bx = x + i * (bw + gap);
        lc_fill_rect(fb, w, h, bx, y, bw, maxh, c_dim);
        int hb = levels[i] * maxh / 255;
        lc_fill_rect(fb, w, h, bx, y + maxh - hb, bw, hb, c_bar);
        if (peaks[i] > 0) {
            int ph = peaks[i] * maxh / 255;
            int row = y + maxh - ph - 2;
            if (row < y) row = y;
            lc_fill_rect(fb, w, h, bx, row, bw, 2, c_peak);
        }
    }
}

static long long round_away(double v) { return v >= 0 ? (long long)floor(v + 0.5) : -(long long)floor(-v + 0.5); }

void lc_sector(uint16_t *fb, int w, int h, int cx16, int cy16, int rin16, int rout16,
               int a0_mdeg, int a1_mdeg, uint16_t c) {
    if (rout16 <= 0 || rout16 < rin16) return;
    long long sweep = (long long)a1_mdeg - a0_mdeg;
    if (sweep <= 0) return;
    int full = sweep >= 360000, small = sweep <= 180000;
    double t0 = (double)(((a0_mdeg % 360000) + 360000) % 360000) * (M_PI / 180000.0);
    double t1 = (double)(((a1_mdeg % 360000) + 360000) % 360000) * (M_PI / 180000.0);
    long long v0x = round_away(sin(t0) * 16384.0), v0y = round_away(-cos(t0) * 16384.0);
    long long v1x = round_away(sin(t1) * 16384.0), v1y = round_away(-cos(t1) * 16384.0);
    long long rin2 = (long long)rin16 * rin16, rout2 = (long long)rout16 * rout16;
    int px0 = clampi(floordiv16(cx16 - rout16) - 1, 0, w), px1 = clampi(floordiv16(cx16 + rout16) + 2, 0, w);
    int py0 = clampi(floordiv16(cy16 - rout16) - 1, 0, h), py1 = clampi(floordiv16(cy16 + rout16) + 2, 0, h);
    for (int py = py0; py < py1; py++) {
        for (int px = px0; px < px1; px++) {
            int count = 0;
            for (int sy = 0; sy < 4; sy++) {
                long long dy = (long long)py * 16 + 2 + 4 * sy - cy16;
                for (int sx = 0; sx < 4; sx++) {
                    long long dx = (long long)px * 16 + 2 + 4 * sx - cx16;
                    long long d2 = dx * dx + dy * dy;
                    if (d2 < rin2 || d2 > rout2) continue;
                    if (!full) {
                        int inside;
                        if (small) {
                            inside = (v0x * dy - v0y * dx) >= 0 && (dx * v1y - dy * v1x) >= 0;
                        } else {
                            inside = !((v1x * dy - v1y * dx) > 0 && (dx * v0y - dy * v0x) > 0);
                        }
                        if (!inside) continue;
                    }
                    count++;
                }
            }
            if (count) fb[py * w + px] = blend565(fb[py * w + px], c, count * 255 / 16);
        }
    }
}

void lc_compose_h(uint16_t *dst, const uint16_t *a, const uint16_t *b, int w, int h, int offset) {
    int off = clampi(offset, 0, w);
    for (int y = 0; y < h; y++) {
        memcpy(dst + y * w, a + y * w + off, (size_t)(w - off) * 2);
        memcpy(dst + y * w + (w - off), b + y * w, (size_t)off * 2);
    }
}

void lc_crossfade(uint16_t *dst, const uint16_t *a, const uint16_t *b, int n, int alpha) {
    int al = clampi(alpha, 0, 255);
    for (int i = 0; i < n; i++) dst[i] = blend565(a[i], b[i], al);
}

void lc_pack_be(const uint16_t *src, uint8_t *out, int n) {
    for (int i = 0; i < n; i++) {
        out[2 * i] = (uint8_t)(src[i] >> 8);
        out[2 * i + 1] = (uint8_t)(src[i] & 0xFF);
    }
}

int lc_spi_open(const char *path, int speed_hz) {
    int fd = open(path, O_RDWR);
    if (fd < 0) return -errno;
    uint8_t mode = SPI_MODE_0, bits = 8;
    uint32_t speed = (uint32_t)speed_hz;
    if (ioctl(fd, SPI_IOC_WR_MODE, &mode) < 0 || ioctl(fd, SPI_IOC_WR_BITS_PER_WORD, &bits) < 0 ||
        ioctl(fd, SPI_IOC_WR_MAX_SPEED_HZ, &speed) < 0) {
        int e = errno;
        close(fd);
        return -e;
    }
    return fd;
}

int lc_spi_write(int fd, const uint8_t *buf, int len, int speed_hz) {
    for (int off = 0; off < len; off += 4096) {
        struct spi_ioc_transfer tr;
        memset(&tr, 0, sizeof tr);
        tr.tx_buf = (unsigned long)(buf + off);
        tr.len = (uint32_t)((len - off) < 4096 ? (len - off) : 4096);
        tr.speed_hz = (uint32_t)speed_hz;
        tr.bits_per_word = 8;
        if (ioctl(fd, SPI_IOC_MESSAGE(1), &tr) < 0) return -errno;
    }
    return 0;
}

void lc_spi_close(int fd) {
    if (fd >= 0) close(fd);
}

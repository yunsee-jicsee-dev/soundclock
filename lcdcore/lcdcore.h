/* lcdcore — SOUND CLOCK의 LCD 그리기 핵심 (RGB565 프레임버퍼 + SPI 전송).
 * 모든 그리기는 호출한 쪽의 버퍼에만 쓰고, 화면 밖은 잘라낸다.
 * 정수 연산만 써서 파이썬(numpy) 대체 구현과 픽셀 단위로 결과가 같다. */
#ifndef LCDCORE_H
#define LCDCORE_H
#include <stdint.h>

void lc_fill(uint16_t *fb, int w, int h, uint16_t c);
void lc_fill_rect(uint16_t *fb, int w, int h, int x, int y, int rw, int rh, uint16_t c);
void lc_blend_rect(uint16_t *fb, int w, int h, int x, int y, int rw, int rh, uint16_t c, int alpha);
void lc_blit_mask(uint16_t *fb, int w, int h, int x, int y, const uint8_t *mask, int mw, int mh, uint16_t c);
void lc_bars(uint16_t *fb, int w, int h, int x, int y, int bw, int gap, int maxh, int n,
             const uint8_t *levels, const uint8_t *peaks, uint16_t c_bar, uint16_t c_peak, uint16_t c_dim);
void lc_sector(uint16_t *fb, int w, int h, int cx16, int cy16, int rin16, int rout16,
               int a0_mdeg, int a1_mdeg, uint16_t c);
void lc_line(uint16_t *fb, int w, int h, int x0, int y0, int x1, int y1, uint16_t c);
void lc_compose_h(uint16_t *dst, const uint16_t *a, const uint16_t *b, int w, int h, int offset);
void lc_crossfade(uint16_t *dst, const uint16_t *a, const uint16_t *b, int n, int alpha);
void lc_pack_be(const uint16_t *src, uint8_t *out, int n);
int  lc_spi_open(const char *path, int speed_hz);
int  lc_spi_write(int fd, const uint8_t *buf, int len, int speed_hz);
void lc_spi_close(int fd);

#endif

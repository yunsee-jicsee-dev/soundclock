CC ?= gcc
CFLAGS ?= -O3 -std=c11 -fPIC -Wall -Wextra

liblcdcore.so: lcdcore.c lcdcore.h
	$(CC) $(CFLAGS) -shared -o $@ lcdcore.c -lm

clean:
	rm -f liblcdcore.so

.PHONY: clean

#include <zephyr/device.h>
#include <zephyr/drivers/uart.h>
#include <zephyr/kernel.h>
#include <zephyr/usb/usb_device.h>
#include <stdio.h>
#include <string.h>

#define PROTOCOL "sindri-fixture/1"
#define LINE_MAX 512

static const struct device *console = DEVICE_DT_GET(DT_CHOSEN(zephyr_console));

static void send_text(const char *text) {
  while (*text) uart_poll_out(console, *text++);
  uart_poll_out(console, '\n');
}

static bool contains(const char *line, const char *value) {
  return strstr(line, value) != NULL;
}

static void reply(const char *line, unsigned int seq, const char *body) {
  char id[80] = "unknown", output[640];
  const char *start = strstr(line, "\"id\":\"");
  if (start) {
    start += 6; const char *end = strchr(start, '\"');
    if (end && (size_t)(end - start) < sizeof(id)) { memcpy(id, start, end - start); id[end - start] = '\0'; }
  }
  snprintf(output, sizeof(output), "{\"protocol\":\"%s\",\"id\":\"%s\",\"seq\":%u,%s}", PROTOCOL, id, seq, body);
  send_text(output);
}

int main(void) {
  char line[LINE_MAX];
  size_t used = 0;
  unsigned int sequence = 0;
  if (!device_is_ready(console) || usb_enable(NULL) != 0) return 1;
  while (true) {
    unsigned char byte;
    if (uart_poll_in(console, &byte) != 0) { k_sleep(K_MSEC(1)); continue; }
    if (byte != '\n' && byte != '\r' && used + 1 < sizeof(line)) { line[used++] = (char)byte; continue; }
    if (used == 0) continue;
    line[used] = '\0'; used = 0;
    sequence++;
    if (!contains(line, "\"protocol\":\"" PROTOCOL "\"")) { reply(line, sequence, "\"ok\":false,\"error\":\"PROTOCOL_MISMATCH\""); continue; }
    if (contains(line, "\"op\":\"hello\"")) reply(line, sequence, "\"ok\":true,\"fixture\":\"promicro_nrf52840\",\"version\":\"0.1.0\",\"pinMap\":\"UNCONFIRMED\"");
    else if (contains(line, "\"op\":\"capabilities\"")) reply(line, sequence, "\"ok\":true,\"capabilities\":[\"gpio.read\",\"gpio.write\",\"pwm.measure\",\"adc.sample\",\"i2c.responder\",\"spi.exchange\"],\"physicalReady\":false");
    else reply(line, sequence, "\"ok\":false,\"error\":\"PIN_MAP_UNCONFIRMED\"");
  }
  return 0;
}

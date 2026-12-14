#include <ctype.h>
#include <errno.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <zephyr/device.h>
#include <zephyr/drivers/uart.h>
#include <zephyr/kernel.h>
#if defined(CONFIG_FIDO2)
#include <zephyr/authentication/fido2/fido2.h>
#endif

#include "bench.h"
#include "monitor.h"

static const struct device *const port = DEVICE_DT_GET(DT_CHOSEN(bench_control_uart));
static int fido_error;

static void write_text(const char *s)
{
	while (*s) {
		uart_poll_out(port, *s++);
	}
}

static void reply(const char *id, const char *fmt, ...)
{
	char buf[384];
	va_list ap;

	va_start(ap, fmt);
	int n = vsnprintf(buf, sizeof(buf), fmt, ap);
	va_end(ap);
	write_text(id);
	write_text(" ");
	write_text(n >= 0 && (size_t)n < sizeof(buf) ? buf : "{\"ok\":false,\"error\":\"reply_size\"}");
	write_text("\n");
}

static bool valid_nonce(const char *s)
{
	return strlen(s) == 64 && strspn(s, "0123456789abcdef") == 64;
}

static void report(const char *id, const char *arg)
{
	struct reading r;
	char *end;
	errno = 0;
	unsigned long n = strtoul(arg, &end, 10);

	if (errno || !isdigit((unsigned char)*arg) || *end || !n || (uint32_t)n != n) {
		reply(id, "{\"ok\":false,\"error\":\"bad_slot\"}");
		return;
	}
	enum report_state state = monitor_report(n, &r);
	if (state != REPORT_READY) {
		const char *name = state == REPORT_PENDING ? "pending" :
				   state == REPORT_SKIPPED ? "skipped" : "expired";
		reply(id, "{\"ok\":true,\"slot\":%lu,\"state\":\"%s\"}", n, name);
		return;
	}
	reply(id, "{\"ok\":true,\"state\":\"ready\",\"slot\":%u,\"start_tick\":%lld,"
		  "\"ready_tick\":%lld,\"sensor_rc\":%d,\"temp_mdegc\":%d,"
		  "\"threshold_mdegc\":%d,\"alarm\":%s,\"generation\":%u}",
	      r.slot, (long long)r.start_tick, (long long)r.ready_tick, r.error,
	      r.temp_mdegc, r.threshold_mdegc, r.alarm ? "true" : "false", r.generation);
}

static void command(char *line)
{
	static char last_nonce[65];
	char *save;
	const char *id = strtok_r(line, " ", &save);
	const char *cmd = strtok_r(NULL, " ", &save);
	const char *a = strtok_r(NULL, " ", &save);
	const char *b = strtok_r(NULL, " ", &save);

	if (!id || id[0] != '@' || !id[1] || strspn(id + 1, "0123456789") != strlen(id + 1) ||
	    !cmd) {
		return;
	}
	if (strtok_r(NULL, " ", &save)) {
		reply(id, "{\"ok\":false,\"error\":\"extra_argument\"}");
	} else if (!strcmp(cmd, "HELLO") && !a) {
		reply(id, "{\"ok\":true,\"schema\":1,\"app\":\"temperature_monitor\","
			  "\"node_id\":\"%s\",\"tick_hz\":%u,\"period_ticks\":%u,"
			  "\"sensor_error\":%d,\"fido_enabled\":%s,\"fido_error\":%d}",
		      CONFIG_BENCH_NODE_ID, CONFIG_SYS_CLOCK_TICKS_PER_SEC, CONFIG_SYS_CLOCK_TICKS_PER_SEC,
		      monitor_ready() ? 0 : -ENODEV, IS_ENABLED(CONFIG_FIDO2) ? "true" : "false",
		      fido_error);
	} else if (!strcmp(cmd, "STATUS") && !a) {
		struct setting s = monitor_setting();
		reply(id, "{\"ok\":true,\"now_tick\":%lld,\"threshold_mdegc\":%d,\"generation\":%u}",
		      (long long)k_uptime_ticks(), s.threshold_mdegc, s.generation);
	} else if (!strcmp(cmd, "REPORT") && a && !b) {
		report(id, a);
	} else if (!strcmp(cmd, "APPLY") && a && b && valid_nonce(a)) {
		char *end;
		errno = 0;
		long value = strtol(b, &end, 10);
		if (errno || *end || value < -40000 || value > 125000 || !strcmp(a, last_nonce) ||
		    fido_error) {
			reply(id, "{\"ok\":false,\"error\":\"apply_rejected\"}");
			return;
		}
		/* The Pi verifies approval before dispatching this command. */
		struct setting s = monitor_set_threshold(value);
		strcpy(last_nonce, a);
		reply(id, "{\"ok\":true,\"now_tick\":%lld,\"threshold_mdegc\":%d,\"generation\":%u}",
		      (long long)k_uptime_ticks(), s.threshold_mdegc, s.generation);
	} else {
		reply(id, "{\"ok\":false,\"error\":\"bad_command\"}");
	}
}

int main(void)
{
	char line[128];
	size_t used = 0;
	bool discard = false;
	if (!device_is_ready(port)) {
		return -ENODEV;
	}
#if defined(CONFIG_FIDO2)
	fido_error = fido2_init();
#endif
	int ret = bench_usb_start(IS_ENABLED(CONFIG_FIDO2) && !fido_error);
	if (ret) {
		return ret;
	}
#if defined(CONFIG_FIDO2)
	if (!fido_error) {
		fido_error = fido2_start();
	}
#endif
	for (;;) {
		unsigned char c;
		if (uart_poll_in(port, &c)) {
			k_msleep(5);
		} else if (c == '\n') {
			if (!discard) {
				line[used] = '\0';
				command(line);
			}
			discard = false;
			used = 0;
		} else if (c != '\r' && !discard) {
			if (used < sizeof(line) - 1) {
				line[used++] = c;
			} else {
				discard = true;
			}
		}
	}
}

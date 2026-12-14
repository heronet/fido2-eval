#include <errno.h>
#include <zephyr/device.h>
#include <zephyr/drivers/sensor.h>
#include <zephyr/kernel.h>

#include "monitor.h"

#define HISTORY 32
#define PERIOD_TICKS ((int64_t)CONFIG_SYS_CLOCK_TICKS_PER_SEC)

static const struct device *const sensor = DEVICE_DT_GET(DT_ALIAS(retrofit_temp));
static struct reading history[HISTORY];
static uint32_t latest;
static struct setting setting = {.threshold_mdegc = 30000};
K_MUTEX_DEFINE(monitor_lock);

bool monitor_ready(void)
{
	return device_is_ready(sensor);
}

struct setting monitor_setting(void)
{
	k_mutex_lock(&monitor_lock, K_FOREVER);
	struct setting result = setting;
	k_mutex_unlock(&monitor_lock);
	return result;
}

struct setting monitor_set_threshold(int32_t value)
{
	k_mutex_lock(&monitor_lock, K_FOREVER);
	setting.threshold_mdegc = value;
	setting.generation++;
	struct setting result = setting;
	k_mutex_unlock(&monitor_lock);
	return result;
}

enum report_state monitor_report(uint32_t slot, struct reading *out)
{
	enum report_state state;

	k_mutex_lock(&monitor_lock, K_FOREVER);
	if (slot > latest) {
		state = REPORT_PENDING;
	} else if (latest - slot >= HISTORY) {
		state = REPORT_EXPIRED;
	} else if (history[slot % HISTORY].slot != slot) {
		state = REPORT_SKIPPED;
	} else {
		*out = history[slot % HISTORY];
		state = REPORT_READY;
	}
	k_mutex_unlock(&monitor_lock);
	return state;
}

static void sample_loop(void *a, void *b, void *c)
{
	ARG_UNUSED(a);
	ARG_UNUSED(b);
	ARG_UNUSED(c);
	uint32_t slot = k_uptime_ticks() / PERIOD_TICKS + 1;

	for (;;) {
		struct sensor_value temp;
		struct reading r = {.slot = slot};

		k_sleep(K_TIMEOUT_ABS_TICKS(slot * PERIOD_TICKS));
		r.start_tick = k_uptime_ticks();
		r.error = monitor_ready() ? sensor_sample_fetch(sensor) : -ENODEV;
		if (!r.error) {
			r.error = sensor_channel_get(sensor, SENSOR_CHAN_AMBIENT_TEMP, &temp);
		}
		if (!r.error) {
			r.temp_mdegc = temp.val1 * 1000 + temp.val2 / 1000;
		}
		k_mutex_lock(&monitor_lock, K_FOREVER);
		r.threshold_mdegc = setting.threshold_mdegc;
		r.generation = setting.generation;
		r.alarm = !r.error && r.temp_mdegc >= r.threshold_mdegc;
		r.ready_tick = k_uptime_ticks();
		history[slot % HISTORY] = r;
		latest = slot;
		k_mutex_unlock(&monitor_lock);

		/* Skip releases that passed while the sensor was busy. */
		slot = MAX((int64_t)slot + 1, DIV_ROUND_UP(r.ready_tick, PERIOD_TICKS));
	}
}

K_THREAD_DEFINE(sampler, 2048, sample_loop, NULL, NULL, NULL, 5, 0, 0);

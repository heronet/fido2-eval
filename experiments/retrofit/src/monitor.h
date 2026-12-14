#ifndef RETROFIT_MONITOR_H_
#define RETROFIT_MONITOR_H_

#include <stdbool.h>
#include <stdint.h>

struct reading {
	uint32_t slot;
	int64_t start_tick;
	int64_t ready_tick;
	int32_t temp_mdegc;
	int32_t threshold_mdegc;
	uint32_t generation;
	bool alarm;
	int error;
};

struct setting {
	int32_t threshold_mdegc;
	uint32_t generation;
};

enum report_state { REPORT_READY, REPORT_PENDING, REPORT_SKIPPED, REPORT_EXPIRED };

bool monitor_ready(void);
struct setting monitor_setting(void);
struct setting monitor_set_threshold(int32_t value);
enum report_state monitor_report(uint32_t slot, struct reading *out);

#endif

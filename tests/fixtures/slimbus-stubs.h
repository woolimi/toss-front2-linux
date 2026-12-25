/* SPDX-License-Identifier: GPL-2.0-only */
/* The kernel functions that patch/wcn3988-sco.c and qcom_slim_ngd_disable_stream() call, for a host compiler: they
 * count references, and the call whose number is fail_at fails. */
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef uint8_t u8;
typedef uint32_t u32;
#define BIT(n)			(1U << (n))
#define __maybe_unused		__attribute__((unused))
#define ERR_PTR(e)		((void *)(intptr_t)(e))
#define PTR_ERR(p)		((int)(intptr_t)(p))
#define IS_ERR(p)		((intptr_t)(p) < 0 && (intptr_t)(p) > -4096)
#define dev_err(dev, ...)	((void)(dev), errors++, (void)snprintf(last_error, sizeof(last_error), __VA_ARGS__))
#define dev_info(dev, ...)	((void)(dev))
#define dev_dbg(dev, ...)	((void)(dev))
#define SLIM_MSGQ_BUF_LEN	40
#define EXPORT			__attribute__((visibility("default")))

static int step, fail_at, dev_refs, pm_refs, tids, streams, channel_on, errors, bus_present = 1;
static char last_error[256];
static unsigned long jiffies;

static int fails(void)
{
	return ++step == fail_at;
}

struct device_node { int unused; };
struct device { struct device *parent; struct device_node *of_node; void *data; };

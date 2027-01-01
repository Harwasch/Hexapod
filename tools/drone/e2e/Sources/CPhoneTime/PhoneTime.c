#include "PhoneTime.h"
#include <stdint.h>

// The Swift runtime's own hooks for a test's executor. Same names and calling convention as in
// swift/include/swift/Runtime/Concurrency.h of 6.2.
#define SWIFT __attribute__((swiftcall))
extern void(SWIFT *swift_task_enqueueGlobal_hook)(void *job, void *original);
extern void(SWIFT *swift_task_enqueueGlobalWithDelay_hook)(
    unsigned long long delay, void *job, void *original);
extern void(SWIFT *swift_task_enqueueGlobalWithDeadline_hook)(
    long long sec, long long nsec, long long tsec, long long tnsec, int clock, void *job,
    void *original);
// The executor is two words, and zero is the generic one.
extern SWIFT void swift_job_run(void *job, void *identity, uintptr_t implementation);

static void (*ready)(void *);
static void (*asleep)(void);

static SWIFT void enqueue(void *job, void *original) {
  (void)original;
  ready(job);
}
static SWIFT void delay(unsigned long long ns, void *job, void *original) {
  (void)ns, (void)job, (void)original;
  asleep();
}
static SWIFT void deadline(long long sec, long long nsec, long long tsec, long long tnsec,
                           int clock, void *job, void *original) {
  (void)sec, (void)nsec, (void)tsec, (void)tnsec, (void)clock, (void)job, (void)original;
  asleep();
}

void phone_time_take(void (*enqueued)(void *), void (*slept)(void)) {
  ready = enqueued;
  asleep = slept;
  swift_task_enqueueGlobal_hook = enqueue;
  swift_task_enqueueGlobalWithDelay_hook = delay;
  swift_task_enqueueGlobalWithDeadline_hook = deadline;
}

void phone_time_run(void *job) { swift_job_run(job, 0, 0); }

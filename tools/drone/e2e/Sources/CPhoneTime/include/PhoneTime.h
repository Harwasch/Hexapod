#pragma once
/// From now on `enqueue` gets every Swift job that is ready to run, and a real sleep calls `slept`.
void phone_time_take(void (*_Nonnull enqueue)(void *_Nonnull job), void (*_Nonnull slept)(void));
/// Runs one job to its next suspension, on this thread.
void phone_time_run(void *_Nonnull job);

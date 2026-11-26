---
name: scheduled-jobs-run-in-child-processes
description: Scheduled jobs run in child processes, not call_command (run_command_in_child, ScheduledCommandFailed, exit code 3), after the scheduler OOM
status: current
last-reviewed: 2026-11-26
---

# Scheduled jobs run in child processes

**Decision.** SNOW-1565 (26 Nov 2026). Every job in `schedule.py` runs its
command as `python manage.py <command>` in a child process, through
`run_command_in_child`, instead of in the scheduler's own process with
`call_command`.

**Why.** The `snowdesk-scheduler` worker lives for days, and CPython rarely
returns freed memory to the operating system. Each large run raised the
worker's footprint for good, and the next one stacked on top. On 26 Nov 2026
an SLF fetch of fifty 2.3 MB issues (35 MB of JSON, about 134 MB of Python
objects) took the worker past its memory limit and Render restarted it.
SNOW-1567 shrank that fetch; this record is about the shape that let any one
job's peak become the worker's floor. A child's memory goes back when it
exits, so the parent stays at its idle size whatever a job does.

**How it behaves.**

- The child inherits the parent's environment, so `DJANGO_SETTINGS_MODULE`
  and `SNOWDESK_INVOKED_VIA=SCHEDULER` carry over and the command register
  records the run as a scheduler run, as before
  ([every command run is registered](every-command-run-is-registered.md)).
- The child's stdout and stderr reach the worker log as they are written. The
  last 40 stderr lines are also kept for the error.
- Exit 0 returns. Exit 3, `REPORTED_RETURNCODE`, is a `ReportedCommandError`
  that was logged at ERROR where it started, so the parent logs it at WARNING
  and returns: one Sentry event a failure (SNOW-1425). Any other non-zero exit
  raises `ScheduledCommandFailed` with the stderr tail, which APScheduler logs
  at ERROR, so alarms such as `check_ingest` still reach Sentry with their
  message.
- The waffle switch is read in the parent, so a paused job starts nothing.

**Cost.** A child start takes about a second (0.85 to 1.2 s for
`manage.py <command> --help`, measured 26 Nov 2026). About twenty starts an
hour, with jobs at least five minutes apart, fit easily.

**Not chosen.**

- *Recycling the worker on a memory threshold.* It kills a job mid-run and
  only treats the symptom.
- *Moving every job onto the task worker.* Bulk work already goes there
  ([bulk commands enqueue each row](bulk-commands-enqueue-each-row.md)); the
  scheduled commands themselves still need a process to run in, and the task
  worker is long-lived too.

#!/bin/sh
# Only shell builtins; both clocks are boot-relative seconds on Linux.
set -eu
read -r uptime rest < /proc/uptime
now=${uptime%%.*}
case "$1" in
  live)
    # Older releases wrote the timestamp without a trailing newline.
    stamp=
    read -r stamp < /tmp/maimi-nfs-progress || [ -n "$stamp" ]
    max_age=90
    ;;
  ready)
    read -r stamp healthy < /tmp/maimi-nfs-health.clock
    [ "$healthy" = 1 ]
    max_age=30
    ;;
  *) exit 1 ;;
esac
seconds=${stamp%%.*}
case "$seconds" in ''|*[!0-9]*) exit 1 ;; esac
age=$((now-seconds))
[ "$age" -ge 0 ] && [ "$age" -lt "$max_age" ]

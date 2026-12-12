#!/bin/sh
# Name: Restore Kindle
# Author: Simon
# DontUseFBInk

# Brings the normal Kindle home screen back if the dashboard left it blank.
# Safe to run anytime.

DIR=/mnt/us/dashboard
LOG="$DIR/dashboard.log"
PIDFILE=/tmp/kindle-dashboard.pid
FBINK=/mnt/us/libkh/bin/fbink

mkdir -p "$DIR"
echo "$(date -u '+%Y-%m-%d %H:%M:%S') restore-kindle requested" >> "$LOG"

# Ask the dashboard daemon to exit cleanly if it is still running.
touch "$DIR/STOP"
if [ -f "$PIDFILE" ]; then
    pid=$(cat "$PIDFILE")
    kill "$pid" 2>/dev/null
    sleep 2
    kill -9 "$pid" 2>/dev/null
    rm -f "$PIDFILE"
fi

for r in /sys/class/rtc/rtc1/wakealarm /sys/class/rtc/rtc0/wakealarm; do
    [ -w "$r" ] && echo 0 > "$r"
done

lipc-set-prop com.lab126.powerd preventScreenSaver 0 2>/dev/null
lipc-set-prop -i com.lab126.blanket disable 0 2>/dev/null
lipc-set-prop com.lab126.pillow disableEnablePillow enable 2>/dev/null
lipc-set-prop com.lab126.cmd wirelessEnable 1 2>/dev/null

[ -x "$FBINK" ] && "$FBINK" -q -c -f -m -y 20 "Restoring Kindle UI..."

start lab126_gui 2>/dev/null
sleep 1
initctl start lab126_gui 2>/dev/null
sleep 1
start framework 2>/dev/null
initctl start framework 2>/dev/null
lipc-set-prop com.lab126.powerd wakeUp 1 2>/dev/null

rm -f "$DIR/STOP"
echo "$(date -u '+%Y-%m-%d %H:%M:%S') restore-kindle done" >> "$LOG"
sync

[ -x "$FBINK" ] && "$FBINK" -q -m -y 28 "If still blank: hold power 40s"
sleep 3

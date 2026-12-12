#!/bin/sh
# Name: Dashboard
# Author: Simon
# DontUseFBInk

# Low-power e-ink dashboard for Kindle Paperwhite 4 (5.18.x, SpiderCat).
# Exit: open the "Restore Kindle" scriptlet, or create /mnt/us/dashboard/STOP.
# The power button also wakes the device, but so do other timers, so a short
# wake must not be treated as "user wants the Kindle UI back".

BASE_URL="https://simeva.github.io/kindle-dashboard"
DASH_URL="$BASE_URL/dashboard.png"
SLEEP_URL="$BASE_URL/sleep.png"

DAY_START=390    # 06:30, minutes after midnight UK time
DAY_END=1380     # 23:00
INTERVAL=30      # minutes
WIFI_TIMEOUT=45  # seconds

UK_TZ="GMT0BST,M3.5.0/1,M10.5.0"
DIR=/mnt/us/dashboard
LOG="$DIR/dashboard.log"
PIDFILE=/tmp/kindle-dashboard.pid
CLEANING=0
WATCHDOG_PID=""

mkdir -p "$DIR"

# Detach so stopping the GUI (which launched this scriptlet) doesn't kill us.
if [ "$1" != "--daemon" ]; then
    cp "$0" "$DIR/dashboard-run.sh"
    sync
    nohup sh "$DIR/dashboard-run.sh" --daemon >/dev/null 2>&1 &
    exit 0
fi

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
    exit 0
fi
echo $$ > "$PIDFILE"

log() {
    [ -f "$LOG" ] && [ "$(wc -c < "$LOG")" -gt 200000 ] && mv "$LOG" "$LOG.old"
    echo "$(date -u '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"
    sync
}

FBINK=""
for f in "$(command -v fbink 2>/dev/null)" /mnt/us/libkh/bin/fbink /usr/bin/fbink /usr/local/bin/fbink \
         /mnt/us/extensions/MRInstaller/bin/KHF/fbink /mnt/us/koreader/fbink; do
    [ -n "$f" ] && [ -x "$f" ] && FBINK="$f" && break
done

pick_rtc() {
    for r in /sys/class/rtc/rtc1/wakealarm /sys/class/rtc/rtc0/wakealarm; do
        if [ -w "$r" ]; then
            echo "$r"
            return 0
        fi
    done
    echo ""
}
RTC=$(pick_rtc)

WIFI_WAS=$(lipc-get-prop com.lab126.cmd wirelessEnable 2>/dev/null || echo 1)

uk_minutes() {
    set -- $(TZ="$UK_TZ" date '+%H %M')
    echo $(( ${1#0} * 60 + ${2#0} ))
}

battery() {
    b=$(lipc-get-prop com.lab126.powerd battLevel 2>/dev/null)
    [ -z "$b" ] && b=$(gasgauge-info -c 2>/dev/null | tr -dc '0-9')
    [ -z "$b" ] && b=$(cat /sys/class/power_supply/*/capacity 2>/dev/null | head -n 1)
    echo "$b"
}

LAST_IMG=""

draw() {
    img="$1"
    LAST_IMG="$img"
    if [ -n "$FBINK" ]; then
        "$FBINK" -q -f -g file="$img"
    else
        eips -c
        eips -f -g "$img"
    fi
}

redraw_last() {
    [ -n "$LAST_IMG" ] && [ -f "$LAST_IMG" ] || return 1
    draw "$LAST_IMG"
    [ "$mode" = day ] && draw_battery
}

# On 5.16+, preventScreenSaver alone is not enough; blanket (and often pillow)
# must be disabled too. Each is one-shot and must be reasserted periodically.
hold_display() {
    lipc-set-prop com.lab126.powerd preventScreenSaver 1 2>/dev/null
    lipc-set-prop -i com.lab126.blanket disable 1 2>/dev/null
    lipc-set-prop com.lab126.pillow disableEnablePillow disable 2>/dev/null
}

release_display() {
    lipc-set-prop com.lab126.powerd preventScreenSaver 0 2>/dev/null
    lipc-set-prop -i com.lab126.blanket disable 0 2>/dev/null
    lipc-set-prop com.lab126.pillow disableEnablePillow enable 2>/dev/null
}

# webreaderd/browserd respawn and can trigger the stock screensaver; only stop
# when pgrep sees them — never call framework stop on a timer (clears the panel).
stop_reader_procs() {
    stopped=0
    if pgrep -f webreaderd >/dev/null 2>&1; then
        stop webreaderd 2>/dev/null
        initctl stop webreaderd 2>/dev/null
        stopped=1
    fi
    if pgrep -f browserd >/dev/null 2>&1; then
        stop browserd 2>/dev/null
        initctl stop browserd 2>/dev/null
        stopped=1
    fi
    [ "$stopped" = 1 ] && log "stopped webreader/browser daemon"
}

# Laying the Paperwhite flat presses the power button on the bottom edge.
# That asks powerd for the screensaver. preventScreenSaver vetoes one press,
# so keep it armed and put our image back if a request gets through.
screensaver_requested() {
    t0=$(date +%s)
    lipc-wait-event -s 5 com.lab126.powerd goingToScreenSaver >/dev/null 2>&1
    rc=$?
    t1=$(date +%s)
    # A missing event name returns immediately. Don't spin the CPU.
    if [ $((t1 - t0)) -lt 2 ]; then
        sleep 5
        return 1
    fi
    return $rc
}

display_watchdog() {
    while :; do
        hold_display
        stop_reader_procs
        if screensaver_requested; then
            log "screensaver requested (power button); redrawing"
            hold_display
            redraw_last || true
        fi
    done
}

start_display_watchdog() {
    [ -n "$WATCHDOG_PID" ] && kill "$WATCHDOG_PID" 2>/dev/null
    display_watchdog &
    WATCHDOG_PID=$!
}

stop_display_watchdog() {
    [ -n "$WATCHDOG_PID" ] && kill "$WATCHDOG_PID" 2>/dev/null
    WATCHDOG_PID=""
}

# "stop" clears the panel even if the UI is already stopped. Only stop
# lab126_gui when it is actually running. Do not set powerd rtcWakeup: on this
# firmware it wakes the stock UI (white flash, kindle + tree splash).
quiet_ui() {
    hold_display
    if initctl status lab126_gui 2>/dev/null | grep -q "start/running"; then
        log "stock UI is up; stopping it"
        stop lab126_gui 2>/dev/null
        initctl stop lab126_gui 2>/dev/null
        return 0
    fi
    return 1
}

draw_battery() {
    b=$(battery)
    [ -n "$b" ] && [ -n "$FBINK" ] && "$FBINK" -q -S 3 -x -16 -y -2 "Battery ${b}%"
}

wifi_on() {
    lipc-set-prop com.lab126.cmd wirelessEnable 1
    i=0
    while [ $i -lt $WIFI_TIMEOUT ]; do
        [ "$(lipc-get-prop com.lab126.wifid cmState 2>/dev/null)" = "CONNECTED" ] && sleep 2 && return 0
        sleep 1
        i=$((i + 1))
    done
    return 1
}

wifi_off() {
    lipc-set-prop com.lab126.cmd wirelessEnable 0
}

# Download to a temp file and only replace the cached copy if it's a real PNG.
fetch_png() {
    url="$1"; dest="$2"; tmp="$dest.tmp"
    rm -f "$tmp"
    if curl -fsS --max-time 30 --retry 2 -o "$tmp" "$url?t=$(date +%s)" &&
       [ "$(head -c 8 "$tmp" | od -An -tx1 | tr -d ' \n')" = "89504e470d0a1a0a" ] &&
       [ "$(wc -c < "$tmp")" -gt 5000 ]; then
        mv "$tmp" "$dest"
        return 0
    fi
    rm -f "$tmp"
    return 1
}

restore_gui() {
    release_display
    # Try every known way to bring the Kindle UI back on 5.18.x.
    start lab126_gui 2>/dev/null
    sleep 1
    initctl start lab126_gui 2>/dev/null
    sleep 1
    start framework 2>/dev/null
    initctl start framework 2>/dev/null
    # Belt and braces: ask powerd to wake the UI if it is still blank.
    lipc-set-prop com.lab126.powerd wakeUp 1 2>/dev/null
}

cleanup() {
    [ "$CLEANING" = 1 ] && exit 0
    CLEANING=1
    trap - EXIT INT TERM HUP
    log "exiting to normal Kindle"
    stop_display_watchdog
    [ -n "$RTC" ] && [ -w "$RTC" ] && echo 0 > "$RTC"
    lipc-set-prop com.lab126.cmd wirelessEnable "$WIFI_WAS" 2>/dev/null
    rm -f "$PIDFILE" "$DIR/STOP"
    [ -n "$FBINK" ] && "$FBINK" -q -c -f -m -y 20 "Returning to Kindle..."
    restore_gui
    sync
    exit 0
}
trap cleanup EXIT INT TERM HUP

log "starting (fbink=${FBINK:-none}, rtc=${RTC:-none}, pid=$$)"
# First launch: the stock UI is up. Stop it once, then never stop it unless it returns.
lipc-set-prop -i com.lab126.powerd rtcWakeup 0 2>/dev/null
stop lab126_gui 2>/dev/null
initctl stop lab126_gui 2>/dev/null
sleep 3
hold_display
start_display_watchdog

while :; do
    [ -f "$DIR/STOP" ] && cleanup

    now_min=$(uk_minutes)
    if [ "$now_min" -ge "$DAY_START" ] && [ "$now_min" -lt "$DAY_END" ]; then
        mode=day
    else
        mode=night
    fi

    if wifi_on; then
        if [ "$mode" = day ]; then
            if fetch_png "$DASH_URL" "$DIR/dashboard.png"; then
                draw "$DIR/dashboard.png"
                draw_battery
                log "drew dashboard"
            else
                log "dashboard fetch failed; keeping previous image"
                [ -f "$DIR/dashboard.png" ] && draw "$DIR/dashboard.png" && draw_battery
            fi
        else
            fetch_png "$SLEEP_URL" "$DIR/sleep.png" || log "sleep fetch failed"
        fi
    else
        log "wifi did not connect; keeping previous image"
        [ "$mode" = day ] && [ -f "$DIR/dashboard.png" ] && draw "$DIR/dashboard.png" && draw_battery
    fi
    wifi_off

    if [ "$mode" = night ] && [ -f "$DIR/sleep.png" ]; then
        draw "$DIR/sleep.png"
        log "drew sleep screen"
    fi

    # Seconds until the next wake: next half-hour slot by day, 06:30 overnight.
    now_min=$(uk_minutes)
    secs_into_min=$(date +%S); secs_into_min=${secs_into_min#0}
    if [ "$now_min" -ge "$DAY_START" ] && [ "$now_min" -lt "$DAY_END" ]; then
        next=$(( (now_min / INTERVAL + 1) * INTERVAL ))
        [ "$next" -gt "$DAY_END" ] && next=$DAY_END
    elif [ "$now_min" -lt "$DAY_START" ]; then
        next=$DAY_START
    else
        next=$(( DAY_START + 1440 ))
    fi
    wait_s=$(( (next - now_min) * 60 - secs_into_min ))
    [ "$wait_s" -lt 60 ] && wait_s=60
    target=$(( $(date +%s) + wait_s ))
    log "sleeping ${wait_s}s (rtc=${RTC:-none})"

    while [ "$(date +%s)" -lt "$target" ]; do
        [ -f "$DIR/STOP" ] && cleanup
        remaining=$(( target - $(date +%s) ))
        [ "$remaining" -lt 1 ] && break

        # Sysfs RTC only. powerd rtcWakeup brings the stock splash back.
        # Without a wake source, deep sleep never returns.
        armed=0
        if [ -n "$RTC" ] && [ -w "$RTC" ]; then
            echo 0 > "$RTC" 2>/dev/null
            # Relative wake is more reliable than absolute epoch on some Kindles.
            if echo "+$remaining" > "$RTC" 2>/dev/null || echo "$target" > "$RTC" 2>/dev/null; then
                armed=1
                log "armed sysfs rtc +${remaining}s"
            fi
        fi

        if [ "$armed" = 0 ]; then
            # No RTC alarm: do not suspend (would hang until the power button, which exits).
            chunk=$remaining
            [ "$chunk" -gt 30 ] && chunk=30
            log "no rtc alarm; idling ${chunk}s of ${remaining}s"
            sleep "$chunk"
            continue
        fi

        t0=$(date +%s)
        hold_display
        if echo mem > /sys/power/state 2>/dev/null; then
            t1=$(date +%s)
            slept=$((t1 - t0))
            log "woke after ${slept}s (target remaining $((target - t1))s)"
            hold_display
            # Resume can repaint the stock splash or screensaver. Cover if needed.
            if quiet_ui; then
                redraw_last
            elif [ "$slept" -gt 10 ] && [ "$t1" -lt $((target - 60)) ]; then
                # Not the power button. Logs show wakes at 14s, 22s and 42s with
                # the alarm still far off; exiting here starts the kindle/tree splash.
                log "woke early; staying on dashboard"
                redraw_last || true
            fi
            # Suspend aborted immediately (USB power, etc.).
            if [ "$slept" -le 10 ]; then
                log "suspend aborted; idling 30s"
                sleep 30
            fi
        else
            log "suspend refused; idling 60s (unplug USB for real sleep)"
            sleep 60
        fi
    done
done

# Kindle dashboard

E-ink home screen for a Kindle Paperwhite 4 (firmware 5.18.x). It shows Hemel Hempstead weather, Nottingham Forest, England men, and BBC Sport Forest headlines.

The Kindle does not render this itself. GitHub Actions builds two grayscale PNGs, GitHub Pages hosts them, and a script on the Kindle wakes, downloads the current PNG, and draws it.

Live page: https://simeva.github.io/kindle-dashboard/

The time in the page and in the image footer is when GitHub rendered, in UK time. It is not the time the Kindle last woke.

## How an update gets onto the screen

Two clocks, which are not the same:

1. **GitHub** rebuilds and publishes the images.
2. **The Kindle** wakes, downloads whatever is published, and redraws.

A new image only appears on the device after both have happened.

```
generate.py  →  GitHub Actions  →  GitHub Pages  →  Kindle downloads PNG  →  e-ink
```

### 1. Render and publish

Workflow: [`.github/workflows/dashboard.yml`](.github/workflows/dashboard.yml)

It runs when:

- the schedule fires (below)
- `main` is pushed
- someone starts it by hand (`workflow_dispatch`)

Each run installs Pillow, runs `python generate.py --out public`, and deploys `public/` to GitHub Pages.

GitHub often never starts the scheduled runs. After a successful deploy, the workflow waits 15 minutes and starts the next run itself through the UK day. The next-run call has to name the repository; without that it fails and the chain stops. Before 06:00 or after 23:00 it waits until 06:00 instead of stopping, in chunks of at most 5 hours. It does not start another run if one is already queued.

**Schedule (UTC).** Two crons, so a dropped slot still has a backup about ten minutes later. These are only the spark; the 15-minute chain does the regular updates:

| Cron | Minutes past the hour | Hours (UTC) |
| --- | --- | --- |
| Primary | 07 and 37 | 05–22 |
| Backup | 18 and 48 | 05–22 |

Those minutes sit off the top of the hour. GitHub often delays or drops scheduled workflows around `:00`, `:20`, `:30`, and `:50`, and a dropped run is not replayed. The hours cover 06:30–23:00 UK in both GMT and BST.

Every successful publish also re-enables the workflow. GitHub turns off schedules in a public repo after 60 days with no activity.

Only one Pages deploy runs at a time (`concurrency` group `pages`). A second run waits; it is not cancelled.

Published files:

| File | Role |
| --- | --- |
| `dashboard.png` | Day screen, 1072×1448, 8-bit grayscale |
| `sleep.png` | Night screen |
| `weather.json` | Last successful Open-Meteo payload, used if the live weather API is rate-limited |
| `index.html` | Preview of both images and the render time |

`public/` is gitignored. Actions builds it; it is not committed.

### 2. On the Kindle

[`kindle/dashboard.sh`](kindle/dashboard.sh) is a scriptlet (KUAL / SpiderCat). Launching it copies the script to `/mnt/us/dashboard/dashboard-run.sh` and starts that copy in the background, then stops the Kindle UI. The running copy is what matters. After editing the script in this repo, copy it to the Kindle and launch **Dashboard** again.

While it runs:

- **06:30–23:00 UK:** wake every 30 minutes (on the half hour), turn Wi-Fi on, download `dashboard.png`, draw it, print battery % in the blank footer corner, turn Wi-Fi off, sleep until the next slot.
- **23:00–06:30 UK:** download `sleep.png` if possible, draw the night screen, and sleep until 06:30.

Downloads use a cache-busting query string. A file is kept only if it is a real PNG larger than 5 KB. A failed download leaves the previous image on screen.

Sleep uses the sysfs RTC (`/sys/class/rtc/*/wakealarm`) only. `powerd rtcWakeup` is not used: on this Paperwhite it wakes the stock UI, which clears the screen to white and paints the “kindle” word and tree splash.

The power button is on the bottom edge. Laying the Kindle flat on a desk presses it, and that press asks for the stock screensaver. `preventScreenSaver` blocks one press and then lapses, so a background loop re-arms it every 5 seconds (along with blanket disable and pillow disable). If a screensaver request still gets through, the loop redraws the last PNG. If `webreaderd` or `browserd` is running, the loop stops only those processes (it never calls `framework stop` on a timer, which would clear the panel). The same holds are applied immediately before suspend, and after resume the last PNG is redrawn if needed.

If the stock UI is running again after a wake, the script stops `lab126_gui` and redraws the last image. Stopping it while it is already stopped also clears the screen, so the script checks first.

On exit (**Restore Kindle** or `/mnt/us/dashboard/STOP`), the script restores screensaver behaviour (preventScreenSaver off, blanket and pillow enabled again) before starting the normal Kindle UI.

If the RTC alarm cannot be armed, the script stays awake and checks the clock every 30 seconds. Suspending with no alarm would not return until the power button, and that button is also the way out of the dashboard.

**Leave the dashboard**

- Run the **Restore Kindle** scriptlet ([`kindle/restore-kindle.sh`](kindle/restore-kindle.sh)), or
- create `/mnt/us/dashboard/STOP`

The power button wakes the device, but the Paperwhite also wakes by itself (the log has wakes at 14s, 22s and 42s with the alarm still many minutes away). Those used to be treated as “user pressed power”, which quit the dashboard and started the stock UI: a white flash, then the “kindle” word and tree. An early wake now stays on the dashboard and sleeps again until the scheduled time.

Log: `/mnt/us/dashboard/dashboard.log` (rotated around 200 KB).

## What the image contains

[`generate.py`](generate.py) draws the day image and the night image. Data sources:

| Block | Source |
| --- | --- |
| Hemel Hempstead weather | [Open-Meteo](https://api.open-meteo.com/) (lat 51.7537, lon -0.4693). If that fails, the last `weather.json` on Pages. |
| Forest table, form, results, fixtures, scorers | ESPN (team id 393) |
| England men | ESPN (team id 448) |
| Forest news | BBC Sport RSS |

Weather has to succeed (live or cached) or the run refuses to publish, so a bad fetch cannot replace a good image with an empty one. Other blocks can fail on their own and show “unavailable”.

Render locally:

```bash
pip install -r requirements.txt
python generate.py --out public
```

Open `public/index.html`. Needs Python 3.12 and the fonts in `fonts/`.

## If the Kindle looks stale

Check these in order.

1. Open the [live page](https://simeva.github.io/kindle-dashboard/). If that timestamp is old, GitHub has not published. Look at the [Actions tab](https://github.com/simeva/kindle-dashboard/actions). A push to `main` or **Run workflow** publishes immediately. Scheduled runs can be missing for hours even when the workflow is enabled; that is GitHub’s scheduler, not the Kindle.
2. If the live page is new and the Kindle is not, the device has not fetched it. It only tries on its half-hour wake between 06:30 and 23:00 UK, and only if Wi-Fi connects within 45 seconds. The footer on the image will match the live page once a fetch succeeds.
3. If the screen never changes and the power button is the only way it reacts, it likely suspended without an RTC alarm. Relaunch **Dashboard** so it is running the current script, and check `dashboard.log` for `no rtc alarm` or `suspend refused`.
4. If the screensaver appears when the Kindle is laid flat, the bottom power button was pressed by the desk. Relaunch **Dashboard** from the current script. `dashboard.log` should contain `screensaver requested (power button); redrawing` if one got through and was covered.
5. If the panel flashes white and then shows the stock “kindle” and tree splash, the dashboard has quit and the Kindle UI is starting. Check `dashboard.log` for `exiting to normal Kindle`. Relaunch **Dashboard** from the current script. A line `woke early; staying on dashboard` means it woke early and did not quit.

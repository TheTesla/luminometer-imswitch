"""
PDF10A2 luminescence logger (Arduino Giga R1 WiFi, pull-by-number via REST)

SPDX-FileCopyrightText: 2026 Stefan Helmert <stefan.helmert@htw-dresden.de>
SPDX-License-Identifier: GPL-3.0-or-later

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation, either version 3 of the License, or
(at your option) any later version.

Protocol (v4, matches giga_voltage_server.ino, NOT consuming):
  GET /voltage?first=<sample_no>&n=<max>
    -> {"n", "first_sample", "last_sample", "counter", "overrun",
        "oldest_available", "fs_hz":50, "samples_v":[oldest first]}
  You request the FIRST wanted sample plus the maximum count:
  - enough samples buffered -> exactly n_max values starting at first
  - fewer buffered          -> values from first up to the newest
  - first already overwritten -> "overrun":true, delivered from
    oldest_available (the client marks a gap)
  - first not yet captured   -> "n":0 (the client waits)
  Requests are idempotent — lost responses can simply be repeated.

The logger:
  - starts with first = oldest_available (bootstrap), then always
    first = last_sample + 1, n = 200 (firmware maximum); while it is behind,
    it requests continuously until the backlog is gone
  - fetches and writes the CSV in its own thread, independent of the plot
  - reports and survives WiFi outages and restarts of the Giga
  - time axis = sample_no / 50 Hz -> jitter-free, independent of PC timing
  - live plot, CSV, mark with key 'm', quit with 'q'

Usage:
  python pdf10a2_logger.py --ip 192.168.1.50
  python pdf10a2_logger.py --ip 192.168.1.50 --csv measurement1.csv

Requires: pip install requests matplotlib numpy
"""
import argparse
import csv
import os
import threading
import time
from datetime import datetime

import numpy as np
import requests

# --- Physical conversion (adjust to your setup) ----------------------------
DIVIDER = 3.0        # divider factor: detector-V -> ADC-V  (op-amp + 3:1 divider)
GAIN_V_PER_A = 1e9 * 1e3   # PDF10A2: 1e12 V/A (Hi-Z); verify for your setup
RESP_A_PER_W = 0.6         # peak responsivity 0.6 A/W @ 960 nm
FS_HZ = 50                 # net sample rate of the firmware (do not change)
N_PER_POLL = 200           # max. samples per request (= MAX_N of the firmware)
POLL_INTERVAL_S = 0.2      # up to date: wait for new samples
CATCH_UP_INTERVAL_S = 0.02 # behind: next request almost immediately
RETRY_INTERVAL_S = 1.0     # no connection
CLOCK_TOLERANCE = 0.02     # PC clock vs. Giga clock, for restart detection
BOOT_ID_KEY = "boot_id"    # optional response field, new value after every restart
LED_NAME = "LED"           # ImSwitch light source used as the excitation source
LED_INTENSITY = 512        # ImSwitch intensity (0-1023)
# ----------------------------------------------------------------------------


class ImSwitchExcitation:
    """Optional excitation control via a running ImSwitch server.

    Wraps imswitchclient; falls back to raw REST calls if the SDK is not
    installed. Every state change is timestamped so the logger can write
    it into the CSV as a mark.
    """

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.client = None
        try:
            import imswitchclient
            self.client = imswitchclient.connect(base_url)
        except Exception:
            self.client = None   # SDK incompatible with this server build -> raw REST
        self.is_on = False       # True = on, or possibly on after an error

    def _set_active(self, active: bool) -> None:
        if self.client is not None:
            try:
                self.client.lasersManager.setLaserActive(LED_NAME, active)
                if active:
                    self.client.lasersManager.setLaserValue(LED_NAME, LED_INTENSITY)
                return
            except Exception:
                self.client = None   # SDK incompatible -> raw REST fallback
        # ImSwitch versions differ: newer builds serve under /imswitch/api,
        # this one serves the controllers at the root. Try both.
        for prefix in ("", "/imswitch/api"):
            url = f"{self.base_url}{prefix}/LaserController/setLaserActive"
            r = requests.get(url, params={"laserName": LED_NAME, "active": active},
                             timeout=3, verify=False)
            if r.status_code == 404:
                continue
            r.raise_for_status()
            if active:
                requests.get(f"{self.base_url}{prefix}/LaserController/"
                             f"setLaserValue",
                             params={"laserName": LED_NAME, "value": LED_INTENSITY},
                             timeout=3, verify=False).raise_for_status()
            return
        raise RuntimeError(f"LaserController endpoint not found at {self.base_url}")

    def toggle(self) -> str:
        """Switch the excitation; raises if ImSwitch did not confirm it."""
        if self.is_on:
            self._set_active(False)
            self.is_on = False       # only after confirmation
            return "excitation off"
        self.is_on = True            # from here on it may be on
        try:
            self._set_active(True)
        except Exception:
            self.off(attempts=1)     # e.g. switched on, but intensity not set
            raise
        return "excitation on"

    def off(self, attempts: int = 3) -> bool:
        """Switch off if (possibly) on; False if that could not be confirmed."""
        for attempt in range(attempts):
            if not self.is_on:
                break
            if attempt:
                time.sleep(0.5)
            try:
                self._set_active(False)
                self.is_on = False
            except Exception as e:
                error = e
        if self.is_on:
            print(f"!! WARNING: excitation '{LED_NAME}' may still be ON — "
                  f"switching off failed: {error}")
        return not self.is_on


class StripChartStreamer:
    """Renders the voltage trace as a strip-chart image and serves it as an
    MJPEG stream, so ImSwitch can display it as if it were a microscope
    camera (OpenCVCamManager with an http:// source URL).

    The chart is drawn with matplotlib (Agg, offscreen) into a fixed-size
    RGB frame, continuously re-rendered from the logger's plot data.
    """

    WIDTH, HEIGHT = 640, 360

    def __init__(self, port: int = 8030, host: str = "127.0.0.1"):
        self.port = port
        self.host = host
        self.latest_jpeg: bytes = self._placeholder_jpeg()
        from matplotlib.figure import Figure
        self.fig = Figure(figsize=(self.WIDTH / 100, self.HEIGHT / 100), dpi=100)
        self.ax = self.fig.add_axes([0.12, 0.16, 0.85, 0.72])
        self.ax.set_facecolor("#101418")
        self.fig.patch.set_facecolor("#101418")
        self.ax.tick_params(colors="#cfd8dc", labelsize=7)
        for spine in self.ax.spines.values():
            spine.set_color("#455a64")
        (self._line,) = self.ax.plot([], [], lw=1.0, color="#4fc3f7")
        self.ax.set_xlabel("Time [s]", color="#cfd8dc", fontsize=8)
        self.ax.set_ylabel("Detector voltage [V]", color="#cfd8dc", fontsize=8)
        self._title = self.ax.set_title("PDF10A2 — live strip chart",
                                        color="#eceff1", fontsize=9)
        self._server = None

    def _placeholder_jpeg(self) -> bytes:
        import io
        from PIL import Image
        img = Image.new("RGB", (self.WIDTH, self.HEIGHT), (16, 20, 24))
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        return buf.getvalue()

    def render(self, t_vals: list[float], v_vals: list[float]) -> None:
        """Re-render the chart from the logger's current data (called
        periodically from the plot update loop)."""
        import io
        self._line.set_data(t_vals[-2000:], v_vals[-2000:])
        if t_vals:
            t0 = t_vals[max(0, len(t_vals) - 2000)]
            t1 = t_vals[-1]
            self.ax.set_xlim(t0, t1 + max(0.5, (t1 - t0) * 0.02))
            finite = [v for v in v_vals[-2000:] if np.isfinite(v)]
            if finite:
                lo, hi = min(finite), max(finite)
                pad = max(1e-3, (hi - lo) * 0.1)
                self.ax.set_ylim(lo - pad, hi + pad)
        buf = io.BytesIO()
        self.fig.savefig(buf, format="jpeg", facecolor=self.fig.get_facecolor())
        self.latest_jpeg = buf.getvalue()

    def start(self) -> None:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if not self.path.startswith("/stream"):
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type",
                                 "multipart/x-mixed-replace; boundary=frame")
                self.end_headers()
                try:
                    while True:
                        self.wfile.write(b"--frame\r\n"
                                         b"Content-Type: image/jpeg\r\n\r\n")
                        self.wfile.write(outer.latest_jpeg)
                        self.wfile.write(b"\r\n")
                        time.sleep(1.0 / 25)   # ~25 fps chart refresh
                except Exception:
                    pass   # client disconnected

            def log_message(self, *args):
                pass

        # one thread per viewer: ImSwitch and a browser can watch at once
        self._server = ThreadingHTTPServer((self.host, self.port), Handler)
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        print(f"Strip-chart MJPEG stream: http://localhost:{self.port}/stream.mjpg")

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


def fetch_batch(ip: str, first: int | None, n: int,
                timeout: float = 2.0) -> dict:
    """Request samples starting at number `first` (None = oldest available)."""
    params = {"n": n}
    if first is not None:
        params["first"] = first
    r = requests.get(f"http://{ip}/voltage", params=params, timeout=timeout)
    r.raise_for_status()
    batch = r.json()
    if len(batch["samples_v"]) != batch["n"]:
        raise ValueError(f"incomplete response: n={batch['n']}, but "
                         f"{len(batch['samples_v'])} values")
    return batch


def to_detector_v(v_adc: float) -> float:
    return v_adc * DIVIDER


def to_power_w(v_det: float) -> float:
    """Detector output voltage -> optical power (rough, uncalibrated)."""
    return (v_det / GAIN_V_PER_A) / RESP_A_PER_W


class Acquisition:
    """Fetches the samples in its own thread and writes them to the CSV.

    Independent of the plot window: a slow or blocked GUI delays neither the
    requests nor the CSV. The GUI only reads via snapshot() and status(), and
    requests marks via mark().

    Sample numbers in the CSV continue across a restart of the Giga (whose own
    counter starts at 1 again): CSV number = Giga number + self._offset. The
    offset is estimated from the PC clock, so t_s stays a continuous time axis.
    """

    def __init__(self, ip: str, csv_path: str):
        self.ip = ip
        # "x": never overwrite an existing measurement
        self._csvfile = open(csv_path, "x", newline="", encoding="utf-8")
        self._writer = csv.writer(self._csvfile)
        self._writer.writerow(["sample_no", "t_s", "v_detector_v", "power_w", "mark"])
        self._csvfile.flush()

        self._lock = threading.Lock()          # guards everything the GUI reads
        self._t: list[float] = []
        self._v: list[float] = []
        self._events: list[tuple[float, str]] = []         # (t, text) for the plot
        self._pending: list[tuple[int, str]] = []          # marks not yet in the CSV
        self._live: tuple[int, float] | None = None        # (newest CSV no., PC time)
        self._outage_since: float | None = None
        self._backlog = 0
        self._error: str | None = None

        # Used by the acquisition thread only
        self._offset = 0
        self._next_first: int | None = None    # Giga number (None = oldest available)
        self._prev_last: int | None = None     # CSV number of the last written sample
        self._counter: int | None = None       # Giga counter of the last response
        self._boot_id = None

        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="acquisition",
                                        daemon=True)

    # --- called from the GUI thread ----------------------------------------
    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """Stop fetching, write outstanding marks and close the CSV."""
        self._stop.set()
        if self._thread.ident is not None:
            self._thread.join()                # at most one request timeout
        try:
            self._write_marks(None)
        finally:
            self._csvfile.close()

    def mark(self, text: str = "mark") -> bool:
        """Set a mark at the sample being captured right now.

        The number is extrapolated from the last response, so it is also right
        while the logger is still catching up or the WiFi is down.
        """
        with self._lock:
            if self._live is None:
                return False                   # no sample received yet
            no, at = self._live
            no += round((time.monotonic() - at) * FS_HZ)
            self._pending.append((no, text))
            self._events.append((no / FS_HZ, text))
        return True

    def snapshot(self) -> tuple[list[float], list[float], list[tuple[float, str]]]:
        """Copies of (times, voltages, events) for plotting."""
        with self._lock:
            return self._t[:], self._v[:], self._events[:]

    def status(self) -> str:
        with self._lock:
            if self._error:
                return f"RECORDING STOPPED: {self._error}"
            if self._outage_since is not None:
                return (f"NO CONNECTION for "
                        f"{time.monotonic() - self._outage_since:.0f} s")
            if self._backlog > N_PER_POLL:
                return f"catching up, {self._backlog / FS_HZ:.0f} s behind"
            return "50 Hz"

    # --- acquisition thread --------------------------------------------------
    def _run(self) -> None:
        delay = 0.0
        while not self._stop.wait(delay):
            try:
                batch = fetch_batch(self.ip, self._next_first, N_PER_POLL)
            except Exception as e:             # same request will be repeated
                self._connection_lost(e)
                delay = RETRY_INTERVAL_S
                continue
            try:
                self._connection_ok()
                delay = self._handle(batch)
            except Exception as e:             # e.g. disk full: must be visible
                with self._lock:
                    self._error = f"{type(e).__name__}: {e}"
                print(f"!! RECORDING STOPPED: {self._error}")
                return

    def _connection_lost(self, reason: Exception) -> None:
        with self._lock:
            if self._outage_since is not None:
                return                         # already reported
            self._outage_since = time.monotonic()
        print(f"!! NO CONNECTION to the Giga ({type(reason).__name__}) — "
              f"retrying until it is back")

    def _connection_ok(self) -> None:
        with self._lock:
            if self._outage_since is None:
                return
            seconds = time.monotonic() - self._outage_since
            self._outage_since = None
        print(f"Connection restored after {seconds:.1f} s")

    def _handle(self, batch: dict) -> float:
        """Process one response; returns the delay until the next request."""
        now = time.monotonic()
        counter = batch["counter"]
        if self._restarted(batch, now):
            self._resync(counter, now)
            return 0.0                         # discard, refetch from sample 1
        self._counter = counter
        self._boot_id = batch.get(BOOT_ID_KEY) or None

        if batch["n"] > 0:
            if batch.get("overrun"):
                print(f"!! OVERRUN: samples before #{batch['oldest_available']} "
                      f"were overwritten in the ring buffer.")
            self._write_batch(batch)
            self._next_first = batch["last_sample"] + 1
        with self._lock:
            if counter > 0:
                self._live = (counter + self._offset, now)
            self._backlog = max(0, counter - (self._next_first or 1) + 1)
            behind = self._backlog > 0
        return CATCH_UP_INTERVAL_S if behind else POLL_INTERVAL_S

    def _restarted(self, batch: dict, now: float) -> bool:
        """Has the Giga been restarted since the previous response?"""
        if self._counter is None:
            return False
        boot_id = batch.get(BOOT_ID_KEY) or None     # 0 = not available
        if boot_id is not None and self._boot_id is not None:
            return boot_id != self._boot_id
        counter = batch["counter"]
        if counter < self._counter:
            return True
        # After a long outage the new counter may already have passed the old
        # one. Then it is no larger than the samples that fit into the time
        # since the last response, and far below the expected value.
        if self._live is None:
            return False
        elapsed = (now - self._live[1]) * FS_HZ
        missing = self._counter + elapsed - counter
        return (counter <= elapsed * (1 + CLOCK_TOLERANCE)
                and missing > max(5 * FS_HZ, elapsed * CLOCK_TOLERANCE))

    def _resync(self, counter: int, now: float) -> None:
        """Continue the CSV numbering after a restart of the Giga."""
        if self._live is not None:
            last_no, at = self._live
            newest = last_no + round((now - at) * FS_HZ)
            self._offset = max(newest - counter, self._prev_last or 0)
        resume = self._offset + 1
        print(f"!! RESTART of the Giga detected — recording continues at "
              f"#{resume} (position estimated from the PC clock)")
        self._write_marks(resume)
        self._writer.writerow([f"RESTART:{resume}", "", "", "", "restart"])
        self._csvfile.flush()
        with self._lock:
            self._events.append((resume / FS_HZ, "restart"))
            self._live = (self._offset + counter, now)
        self._counter = counter
        self._boot_id = None
        self._next_first = None

    def _write_batch(self, batch: dict) -> None:
        """Write one batch to CSV + plot data (with gap detection)."""
        first = batch["first_sample"] + self._offset
        t_new: list[float] = []
        v_new: list[float] = []

        # Gap detection: delivered start must continue at prev_last + 1
        if self._prev_last is not None and first > self._prev_last + 1:
            gap_first = self._prev_last + 1
            print(f"!! GAP: {first - gap_first} samples lost "
                  f"(after #{self._prev_last}, resuming at #{first})")
            self._writer.writerow([f"GAP:{gap_first}-{first - 1}", "", "", "", "gap"])
            t_new.append(gap_first / FS_HZ)    # NaN breaks the line
            v_new.append(np.nan)

        for no, v_adc in enumerate(batch["samples_v"], start=first):
            t = no / FS_HZ
            v_det = to_detector_v(v_adc)
            t_new.append(t)
            v_new.append(v_det)
            self._writer.writerow([no, f"{t:.3f}", f"{v_det:.6f}",
                                   f"{to_power_w(v_det):.3e}", ""])
        self._prev_last = first + batch["n"] - 1
        self._write_marks(self._prev_last)
        self._csvfile.flush()                  # a crash must not cost data

        with self._lock:
            self._t += t_new
            self._v += v_new
            if len(self._t) > 150000:          # limit plot memory, CSV keeps running
                del self._t[:75000]
                del self._v[:75000]

    def _write_marks(self, up_to: int | None) -> None:
        """Write the pending marks up to sample `up_to` (None = all)."""
        with self._lock:
            due = [m for m in self._pending if up_to is None or m[0] <= up_to]
            self._pending = [m for m in self._pending if m not in due]
        for no, text in due:
            self._writer.writerow([no, f"{no / FS_HZ:.3f}", "", "", text])


class PlotWindow:
    """Live plot and keyboard control; only displays what Acquisition records."""

    def __init__(self, acq: Acquisition, excitation: ImSwitchExcitation | None = None,
                 streamer: StripChartStreamer | None = None):
        import matplotlib.pyplot as plt
        from matplotlib.animation import FuncAnimation

        self._plt = plt
        self.acq = acq
        self.excitation = excitation
        self.streamer = streamer
        self._events_drawn = 0
        self.fig, self.ax = plt.subplots(figsize=(9, 4.5))
        (self.line,) = self.ax.plot([], [], lw=1.0, color="#1f77b4")
        self.ax.set_xlabel("Time [s]")
        self.ax.set_ylabel("Detector voltage [V]")
        self.fig.canvas.mpl_connect("key_press_event", self.on_key)
        self._anim = FuncAnimation(self.fig, self.update, interval=200, blit=False,
                                   cache_frame_data=False)

    def show(self) -> None:
        self._plt.show()

    def on_key(self, event) -> None:
        if event.key == "m":
            self._mark("mark")
        elif event.key == "e" and self.excitation is not None:
            try:
                note = self.excitation.toggle()
            except Exception as e:
                print(f"!! ImSwitch excitation toggle failed: {e}")
                note = "excitation error"      # state may have changed: document it
            self._mark(note)
        elif event.key == "q":
            self._plt.close(self.fig)

    def _mark(self, text: str) -> None:
        if not self.acq.mark(text):
            print(f"!! '{text}' not recorded: no sample received yet")

    def update(self, _frame=None):
        t_vals, v_vals, events = self.acq.snapshot()
        self.ax.set_title(f"PDF10A2 live — {self.acq.ip} — {self.acq.status()}")
        for t, text in events[self._events_drawn:]:
            self.ax.axvline(t, color="orange" if text == "restart" else "red",
                            ls="--", lw=0.8)
        self._events_drawn = len(events)

        if t_vals:
            self.line.set_data(t_vals, v_vals)
            margin = max(0.5, (t_vals[-1] - t_vals[0]) * 0.02)
            self.ax.set_xlim(t_vals[0], t_vals[-1] + margin)
            v = np.asarray(v_vals)
            v = v[np.isfinite(v)]
            if v.size:
                lo, hi = v.min(), v.max()
                pad = max(1e-3, (hi - lo) * 0.1)
                self.ax.set_ylim(lo - pad, hi + pad)
        if self.streamer is not None:
            try:
                self.streamer.render(t_vals, v_vals)
            except Exception as e:             # must never break the logger
                print(f"!! strip chart not rendered: {e}")
        return (self.line,)


def main() -> None:
    ap = argparse.ArgumentParser(description="PDF10A2 voltage logger (50 Hz)")
    ap.add_argument("--ip", required=True, help="IP address of the Giga")
    ap.add_argument("--csv", default=f"pdf10a2_{datetime.now():%Y%m%d_%H%M%S}.csv",
                    help="CSV file to create; an existing file is not overwritten")
    ap.add_argument("--imswitch", default=None,
                    help="optional: base URL of a running ImSwitch server "
                         "(e.g. http://localhost:8001) — enables excitation "
                         "switching with key 'e'")
    ap.add_argument("--stream", action="store_true",
                    help="render the trace as an MJPEG strip chart on "
                         "http://localhost:8030/stream.mjpg so ImSwitch can "
                         "display it as a 'camera' image (requires the "
                         "opencvcam URL patch, see doc/imswitch.md)")
    ap.add_argument("--stream-host", default="127.0.0.1",
                    help="address the stream listens on (default: this PC only; "
                         "0.0.0.0 = reachable from the whole network)")
    args = ap.parse_args()

    if os.path.exists(args.csv):
        ap.error(f"{args.csv} already exists and will not be overwritten")

    # Wait for the Giga to become reachable instead of crashing immediately
    print(f"Waiting for Giga at {args.ip} ...")
    while True:
        try:
            requests.get(f"http://{args.ip}/health", timeout=2).raise_for_status()
            break
        except Exception:
            print("  not reachable yet — check that the PC is connected to the "
                  "PDF10A2 WiFi; retrying in 3 s (Ctrl+C aborts)")
            time.sleep(3)

    acq = Acquisition(args.ip, args.csv)
    print(f"Giga reachable at {args.ip} (50 Hz stream). CSV: {args.csv}")

    excitation = None
    streamer = None
    try:
        acq.start()                            # record before anything slow starts
        if args.imswitch:
            excitation = ImSwitchExcitation(args.imswitch)
            print(f"ImSwitch excitation control active at {args.imswitch} "
                  f"(key 'e' toggles {LED_NAME} on/off)")
        if args.stream:
            streamer = StripChartStreamer(host=args.stream_host)
            streamer.start()
        print("Keys in the plot window:  m = set mark,  e = toggle excitation,  "
              "q = quit")
        PlotWindow(acq, excitation, streamer).show()
    finally:
        try:
            # safety: never leave the excitation running
            if excitation is not None and excitation.is_on and excitation.off():
                acq.mark("excitation off")
        finally:
            acq.stop()
            if streamer is not None:
                streamer.stop()
            print(f"Done. Data saved to {args.csv}.")


if __name__ == "__main__":
    main()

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
    first = last_sample + 1, n = 60 (covers 1.2 s of lag)
  - time axis = sample_no / 50 Hz -> jitter-free, independent of PC timing
  - live plot, CSV, mark with key 'm', quit with 'q'

Usage:
  python pdf10a2_logger.py --ip 192.168.1.50
  python pdf10a2_logger.py --ip 192.168.1.50 --csv measurement1.csv

Requires: pip install requests matplotlib numpy
"""
import argparse
import csv
import time
from datetime import datetime

import numpy as np
import requests
import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation

# --- Physical conversion (adjust to your setup) ----------------------------
DIVIDER = 3.0        # divider factor: detector-V -> ADC-V  (op-amp + 3:1 divider)
GAIN_V_PER_A = 1e9 * 1e3   # PDF10A2: 1e12 V/A (Hi-Z); verify for your setup
RESP_A_PER_W = 0.6         # peak responsivity 0.6 A/W @ 960 nm
FS_HZ = 50                 # net sample rate of the firmware (do not change)
N_PER_POLL = 60            # max. samples per request (60 = 1.2 s)
POLL_INTERVAL_S = 0.2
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
        self.is_on = False

    def _set_active(self, active: bool) -> None:
        if self.client is not None:
            try:
                self.client.lasersManager.setLaserActive(LED_NAME, active)
                if active:
                    self.client.lasersManager.setLaserValue(LED_NAME, LED_INTENSITY)
                return
            except Exception:
                self.client = None   # SDK incompatible -> raw REST fallback
        import requests
        # ImSwitch versions differ: newer builds serve under /imswitch/api,
        # this one serves the controllers at the root. Try both.
        for prefix in ("", "/imswitch/api"):
            url = f"{self.base_url}{prefix}/LaserController/setLaserActive"
            r = requests.get(url, params={"laserName": LED_NAME, "active": active},
                             timeout=3, verify=False)
            if r.status_code == 404:
                continue
            if active:
                requests.get(f"{self.base_url}{prefix}/LaserController/"
                             f"setLaserValue",
                             params={"laserName": LED_NAME, "value": LED_INTENSITY},
                             timeout=3, verify=False)
            return
        raise RuntimeError(f"LaserController endpoint not found at {self.base_url}")

    def toggle(self) -> str:
        self.is_on = not self.is_on
        self._set_active(self.is_on)
        return "excitation on" if self.is_on else "excitation off"

    def off(self) -> None:
        if self.is_on:
            self.is_on = False
            try:
                self._set_active(False)
            except Exception:
                pass


class StripChartStreamer:
    """Renders the voltage trace as a strip-chart image and serves it as an
    MJPEG stream, so ImSwitch can display it as if it were a microscope
    camera (OpenCVCamManager with an http:// source URL).

    The chart is drawn with matplotlib (Agg, offscreen) into a fixed-size
    RGB frame, continuously re-rendered from the logger's plot data.
    """

    WIDTH, HEIGHT = 640, 360

    def __init__(self, port: int = 8030):
        self.port = port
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
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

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

        self._server = HTTPServer(("0.0.0.0", self.port), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        print(f"Strip-chart MJPEG stream: http://localhost:{self.port}/stream.mjpg")

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server = None


def fetch_batch(ip: str, first: int | None, n: int,
                timeout: float = 2.0) -> dict:
    """Request samples starting at number `first` (None = oldest available)."""
    params = {"n": n}
    if first is not None:
        params["first"] = first
    r = requests.get(f"http://{ip}/voltage", params=params, timeout=timeout)
    r.raise_for_status()
    return r.json()


def to_detector_v(v_adc: float) -> float:
    return v_adc * DIVIDER


def to_power_w(v_det: float) -> float:
    """Detector output voltage -> optical power (rough, uncalibrated)."""
    return (v_det / GAIN_V_PER_A) / RESP_A_PER_W


def main() -> None:
    ap = argparse.ArgumentParser(description="PDF10A2 voltage logger (50 Hz)")
    ap.add_argument("--ip", required=True, help="IP address of the Giga")
    ap.add_argument("--csv", default=f"pdf10a2_{datetime.now():%Y%m%d_%H%M%S}.csv")
    ap.add_argument("--imswitch", default=None,
                    help="optional: base URL of a running ImSwitch server "
                         "(e.g. http://localhost:8001) — enables excitation "
                         "switching with key 'e'")
    ap.add_argument("--stream", action="store_true",
                    help="render the trace as an MJPEG strip chart on "
                         "http://localhost:8030/stream.mjpg so ImSwitch can "
                         "display it as a 'camera' image (requires the "
                         "opencvcam URL patch, see doc/imswitch.md)")
    args = ap.parse_args()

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
    print(f"Giga reachable at {args.ip} (50 Hz stream). CSV: {args.csv}")

    excitation = None
    if args.imswitch:
        excitation = ImSwitchExcitation(args.imswitch)
        print(f"ImSwitch excitation control active at {args.imswitch} "
              f"(key 'e' toggles {LED_NAME} on/off)")
    streamer = None
    if args.stream:
        streamer = StripChartStreamer()
        streamer.start()
    print("Keys in the plot window:  m = set mark,  e = toggle excitation,  q = quit")

    # Plot data: time axis derived from sample numbers (jitter-free)
    t_vals: list[float] = []
    v_vals: list[float] = []
    prev_last = None      # sample number of the most recently RECEIVED sample
    next_first = None     # next sample number to request (None = bootstrap)
    next_mark_no = None   # sample number where the next mark will be placed

    csvfile = open(args.csv, "w", newline="", encoding="utf-8")
    writer = csv.writer(csvfile)
    writer.writerow(["sample_no", "t_s", "v_detector_v", "power_w", "mark"])

    def process_batch(batch: dict) -> None:
        """Write one batch to CSV + plot data (with gap detection)."""
        nonlocal prev_last
        n = batch["n"]
        if n == 0:
            return
        first = batch["first_sample"]
        last = batch["last_sample"]

        # Gap detection: delivered start must continue at prev_last + 1
        if prev_last is not None and first > prev_last + 1:
            missing = first - prev_last - 1
            print(f"!! GAP: {missing} samples lost "
                  f"(after #{prev_last}, resuming at #{first})")
            writer.writerow([f"GAP:{prev_last + 1}-{first - 1}", "", "", "", "gap"])
            t_vals.append((prev_last + 1) / FS_HZ)   # NaN breaks the line
            v_vals.append(np.nan)

        for i, v_adc in enumerate(batch["samples_v"]):
            no = first + i
            t = no / FS_HZ
            v_det = to_detector_v(v_adc)
            t_vals.append(t)
            v_vals.append(v_det)
            writer.writerow([no, f"{t:.3f}", f"{v_det:.6f}",
                             f"{to_power_w(v_det):.3e}", ""])
        prev_last = last

    fig, ax = plt.subplots(figsize=(9, 4.5))
    (line,) = ax.plot([], [], lw=1.0, color="#1f77b4")
    ax.set_xlabel("Time [s]")
    ax.set_ylabel("Detector voltage [V]")
    ax.set_title(f"PDF10A2 live — {args.ip} — 50 Hz")

    last_poll = 0.0

    def on_key(event):
        nonlocal next_mark_no
        if event.key == "m":
            if prev_last is not None:
                next_mark_no = prev_last
        elif event.key == "e" and excitation is not None:
            try:
                note = excitation.toggle()
                if prev_last is not None:
                    next_mark_no = prev_last
                    next_mark_text = note
            except Exception as e:
                print(f"!! ImSwitch excitation toggle failed: {e}")
        elif event.key == "q":
            plt.close(fig)

    next_mark_text = "mark"

    fig.canvas.mpl_connect("key_press_event", on_key)

    def update(_frame):
        nonlocal last_poll, next_first, next_mark_no, next_mark_text
        now = time.perf_counter()
        if now - last_poll < POLL_INTERVAL_S:
            return (line,)
        last_poll = now

        try:
            batch = fetch_batch(args.ip, next_first, N_PER_POLL)
        except Exception:
            return (line,)   # WiFi hiccup: the same request will be repeated

        if batch["n"] == 0:
            return (line,)   # requested number not captured yet

        if batch.get("overrun"):
            print(f"!! OVERRUN: requested samples #<{batch['oldest_available']} "
                  f"were overwritten in the ring buffer.")
        process_batch(batch)

        # Next request: continue gap-free behind what was received
        next_first = batch["last_sample"] + 1

        if next_mark_no is not None:
            t = next_mark_no / FS_HZ
            writer.writerow([next_mark_no, f"{t:.3f}", "", "", next_mark_text])
            ax.axvline(t, color="red", ls="--", lw=0.8)
            next_mark_no = None

        if len(t_vals) > 150000:   # limit plot memory, CSV keeps running
            del t_vals[:75000]
            del v_vals[:75000]

        if t_vals:
            line.set_data(t_vals, v_vals)
            margin = max(0.5, (t_vals[-1] - t_vals[0]) * 0.02)
            ax.set_xlim(t_vals[0], t_vals[-1] + margin)
            finite = [v for v in v_vals if np.isfinite(v)]
            if finite:
                lo, hi = min(finite), max(finite)
                pad = max(1e-3, (hi - lo) * 0.1)
                ax.set_ylim(lo - pad, hi + pad)
        if streamer is not None:
            try:
                streamer.render(t_vals, v_vals)
            except Exception:
                pass   # chart rendering must never break the logger
        return (line,)

    anim = FuncAnimation(fig, update, interval=100, blit=False,
                         cache_frame_data=False)
    try:
        plt.show()
    finally:
        if excitation is not None:
            excitation.off()   # safety: never leave the excitation running
        csvfile.close()
        print(f"Done. Data saved to {args.csv}.")


if __name__ == "__main__":
    main()

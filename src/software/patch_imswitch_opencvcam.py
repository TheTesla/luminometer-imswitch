"""
One-time patch for ImSwitch's OpenCVCamManager (Windows): allow http(s)
MJPEG source URLs (e.g. the luminometer strip-chart stream) by using the
default FFMPEG backend instead of CAP_DSHOW for URL sources.

Creates a backup `opencvcam.py.orig` next to the original file.
Idempotent: running it twice changes nothing.

Usage:
    python patch_imswitch_opencvcam.py

SPDX-FileCopyrightText: 2026 Stefan Helmert <stefan.helmert@htw-dresden.de>
SPDX-License-Identifier: GPL-3.0-or-later
"""
import importlib.util
import shutil
import sys

MARKER = "luminometer-imswitch"


def main() -> None:
    spec = importlib.util.find_spec("imswitch")
    if spec is None:
        sys.exit("imswitch is not installed in this Python environment.")
    pkg_root = spec.submodule_search_locations[0]
    path = (pkg_root + "/imcontrol/model/interfaces/opencvcam.py").replace("/", "\\")

    src = open(path, encoding="utf-8").read()
    if MARKER in src:
        print("Already patched:", path)
        return

    old = """        else:
            # Windows: use CAP_DSHOW when opening
            self.camera = cv2.VideoCapture(cameraindex, cv2.CAP_DSHOW)"""
    new = """        else:
            # Windows: use CAP_DSHOW when opening
            # PATCH (luminometer-imswitch): accept http(s) MJPEG source URLs
            # (default FFMPEG backend); see doc/imswitch.md in
            # github.com/TheTesla/luminometer-imswitch
            if isinstance(cameraindex, str) and cameraindex.startswith("http"):
                self.camera = cv2.VideoCapture(cameraindex)
            else:
                self.camera = cv2.VideoCapture(cameraindex, cv2.CAP_DSHOW)"""
    if old not in src:
        sys.exit("Expected code block not found — ImSwitch version may have "
                 "changed. Patch manually, see doc/imswitch.md.")

    shutil.copy(path, path + ".orig")
    open(path, "w", encoding="utf-8").write(src.replace(old, new))
    print("Patched:", path)
    print("Backup:  ", path + ".orig")


if __name__ == "__main__":
    main()

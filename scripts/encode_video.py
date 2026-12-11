"""Encode walkthrough frames (frontend/e2e/walkthrough.mjs) into a WebM video with OpenCV (no ffmpeg install).

    python scripts/encode_video.py <walkthrough-out> frontend/public/walkthrough.webm [--fps 12]

Frames arrive from the DevTools screencast only when the page repaints, with timestamps; the encoder turns them
into a constant frame rate, holding the last frame through quiet periods and fast-forwarding the stretches the
recorder marked (waiting for processing).
"""

from __future__ import annotations

import argparse
import bisect
import json
from pathlib import Path

import cv2


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--fps", type=int, default=12)
    ap.add_argument("--codec", default="VP90", help="VP90 (WebM, smaller) or VP80 (faster)")
    a = ap.parse_args()

    src = Path(a.src)
    tl = json.loads((src / "timeline.json").read_text(encoding="utf-8"))
    frames = tl["frames"]
    if not frames:
        raise SystemExit("no frames recorded")
    times = [f["t"] for f in frames]
    speeds = sorted(tl["speeds"], key=lambda s: s["t"])
    w, h = tl["width"], tl["height"]

    def speed_at(t: float) -> float:
        cur = 1.0
        for s in speeds:
            if s["t"] <= t:
                cur = float(s["speed"])
            else:
                break
        return cur

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(str(out), cv2.VideoWriter_fourcc(*a.codec), a.fps, (w, h))
    if not writer.isOpened():
        raise SystemExit(f"cannot open a {a.codec} writer for {out}")

    t, end = times[0], max(times[-1], tl.get("end", times[-1]))
    cache: dict[int, object] = {}
    n = 0
    while t <= end:
        i = max(bisect.bisect_right(times, t) - 1, 0)
        img = cache.get(i)
        if img is None:
            img = cv2.imread(str(src / "frames" / frames[i]["file"]))
            if img.shape[1] != w or img.shape[0] != h:
                img = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)
            cache.clear()
            cache[i] = img
        writer.write(img)
        n += 1
        t += speed_at(t) / a.fps
    writer.release()
    print(f"wrote {out} ({n} frames, {n / a.fps:.0f} s at {a.fps} fps, {out.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()

"""
GIF of each beamtime run, one GIF frame per DG2 image, in the order they were taken:
  left:   the DG2 image (same brightness scale for the whole run)
  middle: the image / the lenses-out image: what the lens changed; the ring shows here
  right:  the x/y readbacks of the lens being aligned, so far in its segment
+ is the lenses-out spot (where every ring should end). The circle is the `beamtime` method's detection on
that frame alone (results/beamtime.json from evaluate.py; left out if missing or with --no-circles).

    python analysis/beamtime/make_gifs.py               # gifs/<run>.gif for every run with lens frames (~30 s)
    python analysis/beamtime/make_gifs.py --no-circles
"""
import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image
from scipy import ndimage

from beamtime import DATA, load_runs

HERE = Path(__file__).resolve().parent
INK, MUTED, GRID, SURFACE = "#1f1e1c", "#52514e", "#e4e3df", "#fcfcfb"
SPOT, CIRCLE, PATH = "#22c55e", "#f97316", "#2a78d6"


def render(run, frame, vmax, ratio_range, circle, lit, ref):
    fig = plt.figure(figsize=(15, 5.4), facecolor=SURFACE, dpi=90)
    grid = fig.add_gridspec(1, 3, width_ratios=[1, 1, 0.9])
    raw = fig.add_subplot(grid[0])
    raw.imshow(frame.image, cmap="gray", vmin=0, vmax=vmax)
    raw.set_title("DG2 image", fontsize=11, color=INK)
    ratio = fig.add_subplot(grid[1])
    shown = np.where(lit, ndimage.gaussian_filter(frame.image, 1) / np.maximum(ref, 1e-9), np.nan)
    ratio.imshow(shown, cmap="gray", vmin=ratio_range[0], vmax=ratio_range[1])
    ratio.set_title("image / lenses-out image (what the lens changed)", fontsize=11, color=INK)
    for ax in (raw, ratio):
        ax.plot(*run.spot, "+", color=SPOT, ms=16, mew=2.5)
        if circle is not None:
            ax.add_patch(plt.Circle(circle[:2], circle[2], fill=False, color=CIRCLE, lw=2, ls="--"))
        ax.set_xlim(0, frame.image.shape[1])
        ax.set_ylim(frame.image.shape[0], 0)
        ax.axis("off")

    path = fig.add_subplot(grid[2])
    if frame.lens:
        segment = [f for f in run.lens_frames(frame.lens) if f.index <= frame.index]
        xs = np.array([f.x for f in segment])
        ys = np.array([f.y for f in segment])
        path.plot(xs, ys, "-o", color=PATH, ms=6, lw=1.5, mfc="white", mew=1.5)
        if np.isfinite(frame.x) and np.isfinite(frame.y):
            path.plot(frame.x, frame.y, "o", color=PATH, ms=11)
        everything = run.lens_frames(frame.lens)  # fixed axes for the whole segment
        ax_x = np.array([f.x for f in everything if np.isfinite(f.x)])
        ax_y = np.array([f.y for f in everything if np.isfinite(f.y)])
        pad = 0.05
        if ax_x.size:
            path.set_xlim(ax_x.min() - pad, ax_x.max() + pad)
        if ax_y.size:
            path.set_ylim(ax_y.min() - pad, ax_y.max() + pad)
        path.set_title(f"{frame.lens} position (readbacks), this segment", fontsize=11, color=INK)
        path.set_xlabel("x (mm)", color=MUTED)
        path.set_ylabel("y (mm)", color=MUTED)
        path.grid(color=GRID, lw=0.8)
        for spine in path.spines.values():
            spine.set_color(GRID)
        path.tick_params(colors=MUTED)
    else:
        path.axis("off")
        path.text(0.5, 0.5, "all lenses out\n(reference, 50 shots)", ha="center", va="center",
                  fontsize=14, color=MUTED, transform=path.transAxes)

    lenses = ", ".join(frame.inserted) if frame.inserted else "none"
    position = (f"x {frame.x:+.4f}  y {frame.y:+.4f} mm" if frame.lens else "")
    if frame.lens and not np.isfinite(frame.x):
        position = f"x not logged yet  y {frame.y:+.4f} mm"
    expect = (f"   expected ring: {frame.ring_of}'s, r {frame.expected_radius_px:.0f} px" if frame.lens else "")
    t = frame.time - run.frames[0].time
    fig.suptitle(f"{run.name}   image {frame.index}/{len(run.frames) - 1}   t = {t:.0f} s", fontsize=14,
                 fontweight="bold", color=INK, x=0.01, ha="left")
    fig.text(0.01, 0.885, f"lenses in: {lenses}" + (f"   aligning {frame.lens}: {position}" if frame.lens else "")
             + expect, fontsize=11, color=INK)
    fig.text(0.01, 0.02, f"+ lenses-out spot (target)    orange dashed: beamtime detector on this image alone"
             f"{'' if circle is not None or not frame.lens else ' (none)'}    {run.energy_eV:.0f} eV, DG2",
             fontsize=9.5, color=MUTED)
    fig.tight_layout(rect=(0, 0.04, 1, 0.87))
    fig.canvas.draw()
    image = Image.frombuffer("RGBA", fig.canvas.get_width_height(), fig.canvas.buffer_rgba()).convert("RGB")
    plt.close(fig)
    return image


def make_gif(run, out, detections=None, frame_ms=900, png_dir=None):
    ref = ndimage.gaussian_filter(run.reference.image, 2)
    lit = ref > 0.2 * ref.max()
    vmax = np.percentile(np.stack([f.image for f in run.frames]), 99.5)
    ratio_range = (0.3, 1.4)
    frames = []
    for f in run.frames:
        d = (detections or {}).get(str(f.index))
        frames.append(render(run, f, vmax, ratio_range, None if d is None else np.array(d), lit, ref))
        if png_dir is not None:  # every frame also as its own image, to step through
            png_dir.mkdir(parents=True, exist_ok=True)
            label = f.lens or "lenses_out"
            frames[-1].save(png_dir / f"image_{f.index:02d}_{label}.png")
    durations = [frame_ms] * len(frames)
    durations[0], durations[-1] = max(2500, 2 * frame_ms), max(3000, 3 * frame_ms)  # hold the reference, the last
    for i, f in enumerate(run.frames[1:], 1):  # hold a little on the first image of each lens
        if f.lens != run.frames[i - 1].lens:
            durations[i] = max(1800, 2 * frame_ms)
    frames[0].save(out, save_all=True, append_images=frames[1:], duration=durations, loop=0, optimize=True)
    return len(frames)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="GIFs of the beamtime runs.")
    parser.add_argument("--data", default=str(DATA))
    parser.add_argument("--no-circles", action="store_true", help="do not draw the beamtime detector's circles")
    parser.add_argument("--frame-ms", type=int, default=900)
    parser.add_argument("--suffix", default="", help="added to the GIF names, e.g. _slow")
    parser.add_argument("--png", action="store_true", help="also save every frame as a PNG in gifs/<run>_frames/")
    args = parser.parse_args()
    results = HERE / "results" / "beamtime.json"
    detections = json.load(open(results))["runs"] if results.exists() and not args.no_circles else {}
    (HERE / "gifs").mkdir(exist_ok=True)
    for run in load_runs(args.data):
        if not run.lens_frames():
            continue
        out = HERE / "gifs" / f"{run.name}{args.suffix}.gif"
        png_dir = HERE / "gifs" / f"{run.name}_frames" if args.png else None
        n = make_gif(run, out, detections.get(run.name, {}).get("detections"), args.frame_ms, png_dir)
        print(f"saved {out.relative_to(HERE)} ({n} frames, {out.stat().st_size / 1e6:.1f} MB)"
              + (f" and {n} PNGs in {png_dir.relative_to(HERE)}/" if png_dir else ""))

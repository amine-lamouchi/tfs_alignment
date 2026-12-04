"""
Is a ring detector working on real DG2 frames? Scores detectors (methods.py) on the 2026-11-20 beamtime runs.

There is no ground truth for where the ring is, but the motors are known: a lens's ring moves with the lens,
so the true ring centre is a straight-line function of the lens's x and y readbacks,

    col = col0 + gx * x        row = row0 + gy * y        (camera x/y along motor x/y, as tfs/align.py assumes)

A detector that finds the ring gives centres on such a line. One that finds a fixed mark on the YAG or the
beam's edge gives centres that do not move with the lens (gain ~0), and one that jumps between features
gives centres off the line. For each lens of each run (a "segment"):

  found      frames where the detector returned a circle
  tracked    frames whose centre is within TOL_PX of the motion fit (robust: Theil-Sen per axis, then a
             least-squares refit on those frames); only frames whose x and y readbacks are known
  gain x/y   the fit's px/mm, as a fraction of what the optics expects (printed by tfs/align.py)
  radius     median |r - expected| / expected
  works      tracked >= 80 %, both gains 0.6-1.4x expected (tfs/align.py's own test), radius within 10 %

The fit is the detector's own, so "tracked" means self-consistent, not right: check the contact sheets.

    python analysis/beamtime/evaluate.py                         # every method in methods.py, ~1 min each
    python analysis/beamtime/evaluate.py --methods beamtime      # one method
    python analysis/beamtime/evaluate.py --no-figures            # table only

Writes analysis/beamtime/results/<method>.json (every detection and the scores) and
analysis/beamtime/figures/<method>_<run>.png (each frame with its circle: green tracked, red off the fit).
"""
import argparse
import json
import time
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy import stats

from beamtime import DATA, load_runs
from methods import METHODS

HERE = Path(__file__).resolve().parent
TOL_PX = 10.0  # a centre within this of the motion fit is "tracked"
GAIN_RANGE = (0.6, 1.4)  # fitted gain / expected, as tfs/align.py's _pick_ring(motion=(0.6, 1.4))
RADIUS_TOL = 0.10
WORKS_TRACKED = 0.8


def fit_motion(frames, circles):
    """Robust fit of the ring centre vs the lens readbacks. Returns (col0, gx, row0, gy, tracked mask) or None."""
    known = np.array([c is not None and np.isfinite(f.x) and np.isfinite(f.y) for f, c in zip(frames, circles)])
    if known.sum() < 3:
        return None
    x = np.array([f.x for f in frames])[known]
    y = np.array([f.y for f in frames])[known]
    col = np.array([c[0] for c, k in zip(circles, known) if k])
    row = np.array([c[1] for c, k in zip(circles, known) if k])

    def fit(use):
        gx, col0 = np.polyfit(x[use], col[use], 1) if np.ptp(x[use]) > 0 else (0.0, np.median(col[use]))
        gy, row0 = np.polyfit(y[use], row[use], 1) if np.ptp(y[use]) > 0 else (0.0, np.median(row[use]))
        return col0, gx, row0, gy

    gx, col0, *_ = stats.theilslopes(col, x)
    gy, row0, *_ = stats.theilslopes(row, y)
    for _ in range(2):  # keep the frames near the robust line, refit them by least squares
        residual = np.hypot(col - (col0 + gx * x), row - (row0 + gy * y))
        use = residual < TOL_PX
        if use.sum() < 3:
            break
        col0, gx, row0, gy = fit(use)
    residual = np.hypot(col - (col0 + gx * x), row - (row0 + gy * y))
    tracked = np.zeros(len(frames), bool)
    tracked[np.nonzero(known)[0]] = residual < TOL_PX
    return col0, gx, row0, gy, tracked


def score(frames, circles):
    n = len(frames)
    found = [c is not None for c in circles]
    n_known = int(sum(np.isfinite(f.x) and np.isfinite(f.y) for f in frames))
    expected_r = frames[0].expected_radius_px
    expected_g = frames[0].expected_gain_px_per_mm
    radius = [abs(c[2] - expected_r) / expected_r for c in circles if c is not None]
    out = dict(lens=frames[0].lens, frames=n, found=sum(found), known=n_known,
               radius_error=float(np.median(radius)) if radius else None,
               expected_radius_px=expected_r, expected_gain_px_per_mm=expected_g)
    motion = fit_motion(frames, circles)
    if motion is None:
        out.update(tracked=0, gain_x=None, gain_y=None, rms_px=None, fit=None, tracked_frames=[])
    else:
        col0, gx, row0, gy, tracked = motion
        res = [np.hypot(c[0] - (col0 + gx * f.x), c[1] - (row0 + gy * f.y))
               for f, c, t in zip(frames, circles, tracked) if t]
        out.update(tracked=int(tracked.sum()), gain_x=float(gx / expected_g), gain_y=float(gy / expected_g),
                   rms_px=float(np.sqrt(np.mean(np.square(res)))) if res else None,
                   fit=[float(col0), float(gx), float(row0), float(gy)],
                   tracked_frames=[f.index for f, t in zip(frames, tracked) if t])
    gains_ok = out["gain_x"] is not None and all(GAIN_RANGE[0] <= abs(g) <= GAIN_RANGE[1]
                                                  for g in (out["gain_x"], out["gain_y"]))
    out["works"] = bool(n_known and out["tracked"] >= WORKS_TRACKED * n_known and gains_ok
                        and out["radius_error"] is not None and out["radius_error"] <= RADIUS_TOL)
    return out


def contact_sheet(path, method, run, circles, segments):
    frames = run.lens_frames()
    cols = 8
    rows = -(-len(frames) // cols)
    fig, axes = plt.subplots(rows, cols, figsize=(cols * 2.3, rows * 2.55), facecolor="#fcfcfb")
    fits = {s["lens"]: s for s in segments}
    for ax, f in zip(axes.flat, frames):
        ax.imshow(f.image, cmap="gray", vmin=0, vmax=np.percentile(f.image, 99.5))
        circle, seg = circles[f.index], fits[f.lens]
        if seg["fit"] and np.isfinite(f.x) and np.isfinite(f.y):  # where the fit puts the ring
            col0, gx, row0, gy = seg["fit"]
            ax.plot(col0 + gx * f.x, row0 + gy * f.y, "+", color="#38bdf8", ms=10, mew=1.5)
        if circle is not None:
            good = f.index in seg["tracked_frames"]
            ax.add_patch(plt.Circle(circle[:2], circle[2], fill=False, lw=1.5, color="#22c55e" if good else "#ef4444"))
            status = "tracked" if good else ("off the fit" if np.isfinite(f.x) and np.isfinite(f.y) else "x unknown")
        else:
            status = "no ring"
        ax.set_xlim(0, f.image.shape[1])
        ax.set_ylim(f.image.shape[0], 0)
        ax.set_title(f"{f.index} {f.lens}: {status}\nx {f.x:+.3f}  y {f.y:+.3f} mm", fontsize=7.5)
        ax.axis("off")
    for ax in axes.flat[len(frames):]:
        ax.axis("off")
    fig.suptitle(f"{method} on {run.name}: green tracked, red off the motion fit, blue + where the fit puts "
                 f"the ring", fontsize=11, x=0.01, ha="left")
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    fig.savefig(path, dpi=70, facecolor=fig.get_facecolor())
    plt.close(fig)


def evaluate(method, runs, figures=True):
    detect = METHODS[method]
    result = dict(method=method, runs={})
    seconds = []
    for run in runs:
        reference = run.reference.image
        circles = {}
        for f in run.lens_frames():
            start = time.perf_counter()
            with np.errstate(all="ignore"):
                found = detect(f.image, reference, f)
            seconds.append(time.perf_counter() - start)
            circles[f.index] = None if found is None else np.asarray(found, float)[:3]
        segments = []
        for lens in dict.fromkeys(f.lens for f in run.lens_frames()):  # in order
            frames = run.lens_frames(lens)
            segments.append(score(frames, [circles[f.index] for f in frames]))
        result["runs"][run.name] = dict(
            segments=segments,
            detections={i: None if c is None else [float(v) for v in c] for i, c in circles.items()})
        if figures:
            (HERE / "figures").mkdir(exist_ok=True)
            contact_sheet(HERE / "figures" / f"{method}_{run.name}.png", method, run, circles, segments)
    result["seconds_per_frame"] = float(np.mean(seconds)) if seconds else None
    return result


def print_table(result):
    print(f"\n=== {result['method']}  ({result['seconds_per_frame']:.2f} s per frame)")
    print(f"{'run':10s} {'lens':7s} {'found':>7s} {'tracked':>8s} {'gain x':>7s} {'gain y':>7s} {'rms px':>7s} "
          f"{'radius':>7s}  works")
    total, works = 0, 0
    for name, run in result["runs"].items():
        for s in run["segments"]:
            g = lambda v: f"{v:+.2f}" if v is not None else "  -"  # noqa: E731
            r = f"{s['radius_error']:.0%}" if s["radius_error"] is not None else "-"
            rms = f"{s['rms_px']:.1f}" if s["rms_px"] is not None else "-"
            print(f"{name[-6:]:10s} {s['lens']:7s} {s['found']:>3d}/{s['frames']:<3d} {s['tracked']:>4d}/{s['known']:<3d} "
                  f"{g(s['gain_x']):>7s} {g(s['gain_y']):>7s} {rms:>7s} {r:>7s}  {'YES' if s['works'] else 'no'}")
            total, works = total + 1, works + s["works"]
    print(f"works on {works}/{total} lenses")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Score ring detectors on beamtime frames.")
    parser.add_argument("--methods", nargs="+", default=list(METHODS), choices=list(METHODS))
    parser.add_argument("--data", default=str(DATA), help=f"folder of runs (default {DATA})")
    parser.add_argument("--no-figures", action="store_true")
    args = parser.parse_args()
    runs = [r for r in load_runs(args.data) if r.lens_frames()]
    print("runs with lens frames:", ", ".join(f"{r.name} ({len(r.lens_frames())})" for r in runs))
    (HERE / "results").mkdir(exist_ok=True)
    for method in args.methods:
        result = evaluate(method, runs, figures=not args.no_figures)
        json.dump(result, open(HERE / "results" / f"{method}.json", "w"), indent=1, default=lambda o: o.item())
        print_table(result)

"""
Replay tfs/align.py (pcdshub/mfx fed1e45) on the recorded frames, to see what it tracked and why it failed.

For each lens it redoes _pick_ring and _ring_steps on the same images the beamline used (frames.npz):
  pick:  the 3 candidate circles on the first image (radius the optics expects +-10 %), then how each one
         moved on the x-step and y-step images; the one that moved as the optics says (or the operator's
         pick, read from printed.txt) is the ring.
  track: on each later image, the circle of the same kind and radius (+-2 px) near the last one
         (_same_ring); the move it asks for, (target - ring) / gain capped at 0.2 mm, is checked against
         the move in moves.csv. If they match, the replay is what the beamline saw.
Then: where the ring should be if the picked circle were the ring and moved with the lens at the gain the
pick measured (pick circle + gain * motor change since the pick). A tracked circle far from that is not
following the lens.

    python analysis/beamtime/replay.py            # prints the replay, writes figures/replay_<run>_<lens>.png (~30 s)
"""
import csv
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from beamtime import DATA, load_runs
from methods import _candidates, _ridges, _same_ring

HERE = Path(__file__).resolve().parent
MOTION = (0.6, 1.4)  # _pick_ring's motion test
MAX_MOVE = 0.2


def printed_picks(printed):
    """{lens: dict(candidates=[...], passed=[i...], chosen=i or None, outcome=str, target=(col,row) or None)}."""
    out, lens = {}, None
    for line in printed.splitlines():
        m = re.match(r"(tfs_\d+): expect (tfs_\d+)'s ring", line)
        if m:
            lens = m.group(1)
            target = out.get(lens, {}).get("target")  # printed before, for a lens aligned with a partner
            out[lens] = dict(candidates=[], passed=[], chosen=None, outcome=None, target=target)
            continue
        m = re.match(r"\s+(\d+): \(([-\d.]+), ([-\d.]+)\) r ([\d.]+) (dark|bright), .*strength (\d+), moves (-?\d+), "
                     r"(-?\d+) px/mm(  <- as expected)?", line)
        if m and lens:
            out[lens]["candidates"].append(dict(col=float(m[2]), row=float(m[3]), r=float(m[4]), kind=m[5],
                                                strength=int(m[6]), moves=(int(m[7]), int(m[8]))))
            if m[9]:
                out[lens]["passed"].append(int(m[1]) - 1)
        for m in re.finditer(r"(tfs_\d+): ring (\d+) at \(", line):  # the operator's pick (the last one asked)
            out.setdefault(m[1], {})["chosen"] = int(m[2]) - 1
        m = re.search(r"(tfs_\d+): (ring at .*|ring did not converge.*|no ring)$", line)
        if m:
            out[m[1]]["outcome"] = m[2]
        m = re.match(r"(tfs_\d+)'s ring at \(([-\d.]+), ([-\d.]+)\) without (tfs_\d+)", line)
        if m:
            out.setdefault(m[4], dict(candidates=[], passed=[], chosen=None, outcome=None))["target"] = (float(m[2]), float(m[3]))
    for p in out.values():
        if p.get("chosen") is None and len(p.get("passed", [])) == 1:
            p["chosen"] = p["passed"][0]
    return out


def moves_between(path, t0, t1):
    """The logged moves (motor, readback) between times t0 and t1."""
    rows = csv.DictReader(open(path / "moves.csv"))
    return [(r["motor"].replace("MFX Transfocator_", ""), float(r["readback"])) for r in rows
            if t0 < float(r["time"]) < t1]


def last_readback(path, motor, t):
    rows = [(float(r["time"]), float(r["readback"])) for r in csv.DictReader(open(path / "moves.csv"))
            if r["motor"].endswith(motor) and float(r["time"]) < t]
    return rows[-1][1] if rows else np.nan


def replay_lens(run, path, lens, pick):
    frames = [f for f in run.frames if f.lens == lens]
    frames = [f for f in frames if f.insertion == frames[0].insertion]  # this lens's own segment
    reference, spot = run.reference.image, np.array(run.spot)
    radius, gain_expected = frames[0].expected_radius_px, frames[0].expected_gain_px_per_mm
    partner = frames[0].ring_of != lens
    target = np.array(pick["target"]) if partner else spot
    tolerance = 0.5 if partner else 1.0

    # pick: candidates on the first image
    first, xstep, ystep, steps = frames[0], frames[1], frames[2], frames[3:]
    found = _candidates(first.image, reference, np.arange(0.9 * radius, 1.1 * radius, 1.0))
    # how far each motor moved for the step: readback after the step - readback before it
    # start x is not logged for a lens whose x had not moved yet: the x step minus the nominal step
    step = 0.2 if partner else 0.05  # _align_lenses: step=0.2 with a partner, else _align_ring's 0.05
    x0 = first.x if np.isfinite(first.x) else xstep.x - step
    moved = [xstep.x - x0, ystep.y - first.y]
    shifts = [[] for _ in found]
    for axis, image in enumerate([xstep.image, ystep.image]):
        ridges = _ridges(image, reference)
        for (circle, kind, _), shift in zip(found, shifts):
            distance = abs(gain_expected * moved[axis])
            after = _same_ring(ridges, kind, circle, circle[:2], 1.6 * distance + 5)
            d = after[:2] - circle[:2] if after is not None else np.full(2, np.nan)
            shift.append((d[axis] / moved[axis], MOTION[0] * distance <= abs(d[axis]) <= MOTION[1] * distance
                          and abs(d[1 - axis]) <= 0.25 * distance + 1.5))
    passed = [i for i, s in enumerate(shifts) if all(ok for _, ok in s)]
    if len(passed) > 1 and found[passed[0]][2] >= 2 * found[passed[1]][2]:
        passed = passed[:1]
    chosen = pick.get("chosen")
    report = dict(lens=lens, run=run.name, target=target, radius=radius, gain_expected=gain_expected,
                  moved=moved, found=found, shifts=shifts, passed=passed, chosen=chosen,
                  printed=pick, frames=frames, steps=[])
    if chosen is None or chosen >= len(found):
        return report
    circle, kind, _ = found[chosen]
    gains = [g if chosen in passed else gain_expected for g, _ in shifts[chosen]]
    report["gains"] = gains

    # track: the same ring near the last one, and the move it asks for
    ring, last = circle, circle
    previous = ystep  # the ring steps start after the y-step image
    for f in steps:
        if ring is None:
            break
        error = target - ring[:2]
        asked = []
        logged = dict(moves_between(path, previous.time, f.time))
        for axis in range(2):
            asked.append(np.clip(error[axis] / gains[axis], -MAX_MOVE, MAX_MOVE))
        # each motor's readback just before this step's move of it: the last move of that motor before this
        # image is the step's (a return to the start, after the y-step image, comes before it)
        rows = [(float(r["time"]), r["motor"].replace("MFX Transfocator_", ""), float(r["readback"]))
                for r in csv.DictReader(open(path / "moves.csv"))]
        before = []
        for m in "xy":
            mine = [r for r in rows if r[1] == f"{lens}_{m}" and previous.time < r[0] < f.time]
            before.append(last_readback(path, f"{lens}_{m}", mine[-1][0] if mine else f.time))
        predicted = [b + a for b, a in zip(before, asked)]
        found_now = _same_ring(_ridges(f.image, reference), kind, circle, last[:2], 0.3 * max(map(abs, gains)) + 10)
        # where the picked circle would be if it moved with the lens at the measured gains
        dx = f.x - x0
        dy = f.y - first.y
        expected_here = circle[:2] + np.array([gains[0] * dx, gains[1] * dy])
        report["steps"].append(dict(frame=f, error=error, asked=asked, predicted=predicted,
                                    logged=[logged.get(f"{lens}_x", np.nan), logged.get(f"{lens}_y", np.nan)],
                                    ring=found_now, expected=expected_here))
        if found_now is not None:
            last = found_now
        ring = found_now
        previous = f
        if ring is not None and np.all(np.abs(target - ring[:2]) < tolerance):
            break
    return report


def show(report):
    lens, run = report["lens"], report["run"]
    print(f"\n===== {run} {lens}: expect r {report['radius']:.0f} px, {report['gain_expected']:.0f} px/mm; "
          f"target ({report['target'][0]:.1f}, {report['target'][1]:.1f}); step moved x {report['moved'][0]:+.4f}, "
          f"y {report['moved'][1]:+.4f} mm")
    printed = report["printed"].get("candidates", [])
    for i, ((circle, kind, score), shift) in enumerate(zip(report["found"], report["shifts"])):
        p = printed[i] if i < len(printed) else None
        mark = "  <- passed" if i in report["passed"] else ""
        logged = f"   [printed: ({p['col']:.1f}, {p['row']:.1f}) r {p['r']:.1f} {p['kind']}, moves {p['moves'][0]}, " \
                 f"{p['moves'][1]}]" if p else ""
        print(f"  cand {i + 1}: ({circle[0]:.1f}, {circle[1]:.1f}) r {circle[2]:.1f} {kind:6s} strength {score:4.0f}, "
              f"moves {shift[0][0]:+5.0f}, {shift[1][0]:+5.0f} px/mm{mark}{logged}")
    chosen = report["chosen"]
    how = "auto" if chosen is not None and chosen in report["passed"] and len(report["passed"]) == 1 else "operator"
    print(f"  chosen: {None if chosen is None else chosen + 1} ({how}); gains {np.round(report.get('gains', []), 0)} px/mm;"
          f" outcome: {report['printed'].get('outcome')}")
    for s in report["steps"]:
        f, ring = s["frame"], s["ring"]
        ring_txt = f"({ring[0]:6.1f}, {ring[1]:6.1f}) r {ring[2]:5.1f}" if ring is not None else "lost              "
        off = np.hypot(*(ring[:2] - s["expected"])) if ring is not None else np.nan
        print(f"  frame {f.index:2d}: asked x {s['predicted'][0]:+.4f} y {s['predicted'][1]:+.4f}  "
              f"logged x {s['logged'][0]:+.4f} y {s['logged'][1]:+.4f}  -> tracked {ring_txt}  "
              f"{off:5.0f} px from where the picked circle should be")


def figure(report, out):
    frames = [report["frames"][0]] + [s["frame"] for s in report["steps"]]
    n = len(frames)
    fig, axes = plt.subplots(1, n, figsize=(3.3 * n, 3.9), facecolor="#fcfcfb", squeeze=False)
    for k, (ax, f) in enumerate(zip(axes[0], frames)):
        ax.imshow(f.image, cmap="gray", vmin=0, vmax=np.percentile(f.image, 99.5))
        ax.plot(*report["target"], "+", color="#22c55e", ms=14, mew=2)
        if k == 0:
            for i, (circle, kind, _) in enumerate(report["found"]):
                chosen = i == report["chosen"]
                ax.add_patch(plt.Circle(circle[:2], circle[2], fill=False, lw=2.5 if chosen else 1,
                                        color="#f97316" if chosen else "#38bdf8", ls="-" if i in report["passed"] else "--"))
                ax.text(*(circle[:2] + 0.7 * circle[2] * np.array([1, -1])), str(i + 1), color="#f97316" if chosen else "#38bdf8",
                        fontsize=12, fontweight="bold")
            ax.set_title(f"{f.index}: pick image, candidates\n(solid: moved as expected)", fontsize=8.5)
        else:
            s = report["steps"][k - 1]
            if s["ring"] is not None:
                ax.add_patch(plt.Circle(s["ring"][:2], s["ring"][2], fill=False, lw=2, color="#f97316"))
            ax.add_patch(plt.Circle(s["expected"], report["found"][report["chosen"]][0][2], fill=False, lw=1.2,
                                    color="#38bdf8", ls="--"))
            ax.set_title(f"{f.index}: x {f.x:+.3f} y {f.y:+.3f}\norange tracked, blue dashed: should be", fontsize=8.5)
        ax.set_xlim(0, f.image.shape[1])
        ax.set_ylim(f.image.shape[0], 0)
        ax.axis("off")
    fig.suptitle(f"Replay of tfs/align.py: {report['run']} {report['lens']}   (+ target)", fontsize=11, x=0.01, ha="left")
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    fig.savefig(out, dpi=65, facecolor=fig.get_facecolor())
    plt.close(fig)


if __name__ == "__main__":
    (HERE / "figures").mkdir(exist_ok=True)
    for run in load_runs(DATA):
        if not run.lens_frames():
            continue
        path = DATA / run.name
        picks = printed_picks(run.printed)
        for lens in dict.fromkeys(f.lens for f in run.lens_frames()):
            if lens not in picks or not picks[lens].get("candidates"):
                continue  # a partner image (e.g. tfs_06 put back for tfs_08), not a lens being aligned
            with np.errstate(all="ignore"):
                report = replay_lens(run, path, lens, picks[lens])
            show(report)
            if report.get("gains") is not None:
                figure(report, HERE / "figures" / f"replay_{run.name[-6:]}_{lens}.png")

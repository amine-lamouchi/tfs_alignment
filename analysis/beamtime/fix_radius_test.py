"""
Does the beamtime detector find the rings once its radius comes from the real apertures?

MFX_transfocator_CRL_reference.pdf (lens inventory): TFS 04, 06 and 07 are stacks of 500 um lenslets (2x, 4x, 8x),
so their aperture is 1414 um, as tfs_02's, not the 2*sqrt(R_eff * 1 mm) that tfs/align.py and the simulator use
(1000, 707, 500 um). Corrected ring radii = the optics' radius x (true aperture / assumed aperture):
tfs_04 128 -> 181 px, tfs_06 87 -> 174 px, and tfs_08 (which shows tfs_06's ring, shrunk by tfs_08) 72 -> 144 px.

The detector is tfs/align.py's (methods.py: ridges + circle matching, unchanged), with its own +-10 % window around
the radius. Each image on its own; then evaluate.fit_motion checks whether the centres follow the lens's motor
readbacks (robust line fit, within 10 px). From the fit, where the lens puts its ring on the target (the spot; for
tfs_08, tfs_06's ring with tfs_06 alone, found with the same radius rule).

    python analysis/beamtime/fix_radius_test.py      # ~2-3 min
"""
import numpy as np

from beamtime import DATA, load_runs, positions, segment_frames
from evaluate import fit_motion
from methods import _circles, _ridges

RADII = {"tfs_02": [("optics", 184.0)],  # a single 500 um lens: unchanged, the control
         "tfs_04": [("old", 128.0), ("corrected", 181.0)],
         "tfs_06": [("old", 87.0), ("corrected", 174.0)],
         "tfs_08": [("old", 72.0), ("corrected", 144.0)]}
PARTNER = {"old": 87.0, "corrected": 174.0}  # tfs_06's ring, for tfs_08's target
WINDOW = 0.10  # tfs/align.py's _pick_ring(size=0.1)
NEAR_MM = 0.45  # further than this from its start, a lens's ring leaves the beam


def best(ridges, radius, near=None, within=None):
    """Strongest circle, dark or bright, radius within +-WINDOW (tfs/align.py's _candidates, count 1)."""
    maps, inside, lit = ridges
    radii = np.arange((1 - WINDOW) * radius, (1 + WINDOW) * radius, 1.0)
    found = [(np.array(c[:3]), kind, c[3]) for kind in maps for c in _circles(maps[kind], inside, lit, radii, 1, near, within)]
    return max(found, key=lambda c: c[2]) if found else None


summary = []
for run in [r for r in load_runs(DATA) if r.lens_frames()]:
    print(f"\n===== {run.name[-6:]}  spot ({run.spot[0]:.1f}, {run.spot[1]:.1f})")
    ref = run.reference.image
    partner = [f for f in run.frames if f.lens == "tfs_06"][-1]  # tfs_06 alone just before tfs_08
    with np.errstate(all="ignore"):
        partner_ridges = _ridges(partner.image, ref)
    targets = {}
    for label, radius in PARTNER.items():
        with np.errstate(all="ignore"):
            c = best(partner_ridges, radius, run.spot, 0.5 * radius)
        targets[label] = None if c is None else c[0][:2]
        print(f"  tfs_08's target ({label}, tfs_06's ring r {radius:.0f} with tfs_06 alone, image {partner.index}): "
              + (f"({c[0][0]:.1f}, {c[0][1]:.1f}) r {c[0][2]:.0f} {c[1]}" if c else "none"))
    for lens, tests in RADII.items():
        if lens not in run.expect:
            continue
        frames = segment_frames(run, lens)
        x, y = positions(frames, 0.2 if lens == "tfs_08" else 0.05)
        for f, xk in zip(frames, x):
            f.x = xk
        with np.errstate(all="ignore"):
            ridges = [_ridges(f.image, ref) for f in frames]
        near = [i for i, f in enumerate(frames) if abs(f.x - x[0]) <= NEAR_MM and abs(f.y - y[0]) <= NEAR_MM]
        for label, radius in tests:
            with np.errstate(all="ignore"):
                circles = [best(rg, radius) for rg in ridges]
            radii_found = [c[0][2] for c in circles if c is not None]
            parts = []
            for subset, idx in (("all", list(range(len(frames)))), (f"<= {NEAR_MM} mm", near)):
                motion = fit_motion([frames[i] for i in idx], [None if circles[i] is None else circles[i][0] for i in idx])
                if motion is None:
                    parts.append(f"{subset}: no fit")
                    continue
                col0, gx, row0, gy, tracked = motion
                res = [np.hypot(circles[i][0][0] - (col0 + gx * frames[i].x), circles[i][0][1] - (row0 + gy * frames[i].y))
                       for i, t in zip(idx, tracked) if t]
                target = np.array(run.spot) if lens != "tfs_08" else targets.get("corrected" if label != "old" else "old")
                centred = "" if target is None or gx == 0 or gy == 0 else \
                    f", centred at ({(target[0] - col0) / gx:+.3f}, {(target[1] - row0) / gy:+.3f}) mm"
                parts.append(f"{subset}: {tracked.sum()}/{len(idx)} follow (rms {np.sqrt(np.mean(np.square(res))) if res else np.nan:.1f} px, "
                             f"{gx:+.0f}/{gy:+.0f} px/mm{centred})")
                if subset != "all":
                    summary.append((run.name[-6:], lens, label, radius, int(tracked.sum()), len(idx)))
            print(f"  {lens} {label:9s} r {radius:4.0f} (found {np.median(radii_found):.0f}): " + ";  ".join(parts))

print("\n===== images within 0.45 mm of the start whose ring follows the lens")
for name, lens, label, radius, k, n in summary:
    print(f"  {name} {lens} {label:9s} r {radius:4.0f}: {k}/{n}")

"""
Load a TFS-alignment log from a beamtime (tfs/align.py, pcdshub/mfx PR #322): one folder per run with
frames.npz (times, frames: DG2 images, 512x512, each an average of 5 shots; frame 0 is the lenses-out
reference, 50 shots), moves.csv (time, motor, readback after each move) and printed.txt (console output).

    from beamtime import load_run
    run = load_run("data/beamtime_2026-11-20/tfs_align_20261120_075108")
    for f in run.frames:   # one per image
        f.index, f.image, f.lens, f.inserted, f.x, f.y, f.expected_radius_px, f.expected_gain_px_per_mm

For each frame: which lenses are in (from the y readbacks: ~20 mm = out), the lens being aligned (the
last one inserted) and its x/y readback in mm. x or y is NaN when that motor had not been moved yet in
the run (its position was never logged); printed.txt's "back to x .., y .." fills it in when present.
The expected ring radius and motion (px/mm) are the ones tfs/align.py printed for that lens.
"""
import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

OUT_MM = 5.0  # y readback above this: lens out (out is ~20 mm, in is within +/-1 mm)
DATA = Path(__file__).resolve().parents[2] / "data" / "beamtime_2026-11-20"  # Amine's zip, unpacked


@dataclass
class Frame:
    index: int
    time: float
    image: np.ndarray
    inserted: tuple = ()  # lenses in, in insertion order
    lens: str = None  # the lens being aligned (last inserted); None for the lenses-out reference
    x: float = np.nan  # readback of `lens`'s x and y (mm)
    y: float = np.nan
    expected_radius_px: float = None  # what tfs/align.py expected for `lens`
    expected_gain_px_per_mm: float = None
    ring_of: str = None  # whose ring tfs/align.py expected to see (tfs_08 shows tfs_06's)
    insertion: int = 0  # counts lens insertions so far in the run: frames of one insertion of `lens` share it


@dataclass
class Run:
    name: str
    frames: list
    printed: str
    spot: tuple = None  # beam centroid on the lenses-out reference, as printed (col, row)
    energy_eV: float = None
    expect: dict = field(default_factory=dict)  # lens -> (ring_of, radius px, gain px/mm)

    def lens_frames(self, lens=None):
        """Frames with a lens in (optionally only those where `lens` is being aligned)."""
        return [f for f in self.frames if f.lens and (lens is None or f.lens == lens)]

    @property
    def reference(self):
        return self.frames[0] if self.frames and not self.frames[0].inserted else None


def load_run(path):
    path = Path(path)
    data = np.load(path / "frames.npz", allow_pickle=False)
    times, images = data["times"], data["frames"]
    printed = (path / "printed.txt").read_text()
    moves = [(float(m["time"]), m["motor"].replace("MFX Transfocator_", ""), float(m["readback"]))
             for m in csv.DictReader(open(path / "moves.csv"))]

    expect = {m[0]: (m[1], float(m[2]), float(m[3])) for m in
              re.findall(r"(tfs_\d+): expect (tfs_\d+)'s ring, ([\d.]+) px moving ([\d.]+) px/mm", printed)}
    start = {m[0]: (float(m[1]), float(m[2])) for m in
             re.findall(r"(tfs_\d+): ring did not converge, back to x ([-\d.]+), y ([-\d.]+)", printed)}
    spot = re.search(r"spot \(([\d.]+), ([\d.]+)\)", printed)
    energy = re.search(r"plan at ([\d.]+) eV", printed)

    position = {}  # (lens, axis) -> last readback
    for lens, (x0, y0) in start.items():
        position[lens, "x"], position[lens, "y"] = x0, y0
    inserted = []
    frames, k, insertions = [], 0, 0
    for index, (t, image) in enumerate(zip(times, images)):
        while k < len(moves) and moves[k][0] < t:  # apply every move logged before this frame
            _, motor, value = moves[k]
            lens, axis = motor.rsplit("_", 1)
            position[lens, axis] = value
            if axis == "y":
                if value > OUT_MM and lens in inserted:
                    inserted.remove(lens)
                elif value <= OUT_MM and lens not in inserted:
                    inserted.append(lens)
                    insertions += 1
            k += 1
        lens = inserted[-1] if inserted else None
        ring_of, radius, gain = expect.get(lens, (None, None, None))
        frames.append(Frame(index, float(t), image.astype(float), tuple(inserted), lens,
                            position.get((lens, "x"), np.nan), position.get((lens, "y"), np.nan),
                            radius, gain, ring_of, insertions))
    return Run(path.name, frames, printed, tuple(map(float, spot.groups())) if spot else None,
               float(energy.group(1)) if energy else None, expect)


def segment_frames(run, lens):
    """The frames of `lens`'s first insertion in `run` (a lens put back later, e.g. as a partner, is another)."""
    frames = [f for f in run.frames if f.lens == lens]
    return [f for f in frames if f.insertion == frames[0].insertion]


def positions(frames, step):
    """x, y readbacks (mm); a start x that was never logged is the x-step's minus the nominal `step`."""
    x = np.array([f.x for f in frames])
    y = np.array([f.y for f in frames])
    if not np.isfinite(x[0]) and len(x) > 1:
        x[0] = x[1] - step
    return x, y


def load_runs(folder=DATA):
    """All runs in `folder` that have frames, oldest first."""
    runs = [load_run(p) for p in sorted(Path(folder).iterdir()) if (p / "frames.npz").exists()]
    return [r for r in runs if r.frames]


if __name__ == "__main__":
    import sys

    for run in load_runs(sys.argv[1] if len(sys.argv) > 1 else DATA):
        print(f"=== {run.name}: {len(run.frames)} frames, {run.energy_eV} eV, lenses-out spot {run.spot}")
        for f in run.frames:
            label = f"{f.lens} (in: {', '.join(f.inserted)})" if f.lens else "lenses out (reference)"
            print(f"  {f.index:2d}  {label:34s} x {f.x:+.4f}  y {f.y:+.4f}  "
                  f"expect r {f.expected_radius_px} px, {f.expected_gain_px_per_mm} px/mm  "
                  f"peak {f.image.max():.0f}")

"""
Checks of the two tfs/align.py fixes, on the twin (the real hutch-python Transfocator with simulated motors).

1. Stack apertures: _expected_ring for the Nov 20 lenses (9.85 keV, no prefocus) with and without LENSLETS. Without
   it, it should give what align.py printed at the beamtime (184, 128, 87, 72 px); with it, sqrt(N) times more for the
   stacks (tfs_04 x sqrt(2), tfs_06 x 2, and tfs_08's view of tfs_06's ring x 2).
2. Centroid fallback: _centroid_fallback on the twin, with align.py's EPICS helpers (_fresh_image, _readback, _move,
   _beam_back) swapped for the twin's (protocols/motion.py), on DG3. A lens that moves the centroid (tfs_08) should end centred;
   a weak one (tfs_02) should be left where it was.

    python analysis/beamtime/check_align_fixes.py                  # protocols/align.py, ~1 min
    python analysis/beamtime/check_align_fixes.py path/to/align.py   # another copy, e.g. tfs/align.py
"""
import contextlib
import importlib.util
import io
import logging
import sys
from pathlib import Path

logging.getLogger("tfs").setLevel(logging.CRITICAL)

import numpy as np
from lcls_beamline_toolbox.xraywavetrace import optics

from protocols import motion
from tfs_twin import DigitalTwin, SimCamera, design_geometry


def load_align(path):
    spec = importlib.util.spec_from_file_location("align_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def all_out(tfs):
    with contextlib.redirect_stdout(io.StringIO()):
        for lens in tfs.lenses:
            if not lens.removed:
                lens.remove(wait=True)


align = load_align(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[2] / "protocols" / "align.py")
E = 9850.0
twin = DigitalTwin(E, N=128, geometry=design_geometry(), misalignment=0)
tfs = twin.tfs

print("1. expected ring on DG2 (px), 9.85 keV, no prefocus; at the beamtime align.py printed 184 / 128 / 87 / 72")
saved = dict(align.LENSLETS) if hasattr(align, "LENSLETS") else None
cases = [("tfs_02", "tfs_02", ["tfs_02"]), ("tfs_04", "tfs_04", ["tfs_04"]), ("tfs_06", "tfs_06", ["tfs_06"]),
         ("tfs_06", "tfs_08", ["tfs_06", "tfs_08"])]  # (ring lens, moved lens, lenses in)
for ring, moved, inn in cases:
    lenses = [getattr(tfs, name) for name in inn]
    row = []
    for label, table in (("without", {}), ("with", saved)):
        if table is None:
            row.append(f"{label} LENSLETS: n/a")
            continue
        align.LENSLETS = table
        radius, gain = align._expected_ring(getattr(tfs, ring), getattr(tfs, moved), lenses, E)
        row.append(f"{label} LENSLETS: r {radius:5.1f} px, {abs(gain):4.0f} px/mm")
    align.LENSLETS = saved if saved is not None else {}
    print(f"   {ring}'s ring, {moved} moving, in: {', '.join(inn):15s} " + "   ".join(row))

if not hasattr(align, "_centroid_fallback"):
    sys.exit("2. no _centroid_fallback in this align.py")

# the twin's motion in place of align.py's EPICS helpers
align._fresh_image = lambda camera, average=5, timeout=10.0: motion.fresh_image(camera, average)
align._readback = motion.readback
align._move = motion.move
align._beam_back = lambda: None

# A lens that steers the beam off a small screen (MFX_IP is 20 um wide) makes that screen's Gaussian fit raise;
# only the camera's image is used here, so a failed fit gives NaNs instead.
_fit = optics.PPM.beam_analysis


def _safe_fit(self, *args, **kwargs):
    try:
        return _fit(self, *args, **kwargs)
    except (TypeError, RuntimeError, ValueError):
        return (np.nan,) * 6


optics.PPM.beam_analysis = _safe_fit

# DG3: in the twin tfs_08 alone moves the DG2 centroid only ~10 px per 0.2 mm step (on the beamline, with tfs_06 in,
# DG2 saw 20-30 px), right at the threshold; DG3 is ~7 m from the lenses
print("\n2. centroid fallback on the twin (DG3, 5 frames per centroid for speed)")
for lens_name, offset in (("tfs_08", 0.10), ("tfs_02", 0.10)):
    twin = DigitalTwin(E, N=256, geometry=design_geometry(), misalignment=0)  # N=128 fails a screen's fit with no lens
    tfs = twin.tfs
    all_out(tfs)
    camera = SimCamera(twin, "DG3_YAG", noise=True, seed=1)
    with np.errstate(all="ignore"):
        target = align._centroid(motion.fresh_image(camera, 5))  # the centroid without the lens
        lens = getattr(tfs, lens_name)
        motion.insert(lens)
        motion.move(lens.x, offset)
        motion.move(lens.y, -offset)
        before = np.hypot(*twin.lens_offsets()[lens_name]) * 1e6
        ok = align._centroid_fallback(lens, camera, target, frames=5)
    after = np.hypot(*twin.lens_offsets()[lens_name]) * 1e6
    print(f"   {lens_name}: returned {ok}; lens {before:.0f} um -> {after:.1f} um from the beam axis")

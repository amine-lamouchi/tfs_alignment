"""
Ring detectors to evaluate on beamtime frames (evaluate.py). Each one is a function

    detect(image, reference, frame) -> np.array([col, row, radius]) in pixels, or None (no ring found)

image: the DG2 frame (512x512 float). reference: the lenses-out frame of the same run (50 shots).
frame: a beamtime.Frame, for what is known before looking at the image: frame.expected_radius_px (from
the optics, as printed by tfs/align.py), frame.lens, frame.inserted. A detector must not use the motor
positions (frame.x, frame.y): evaluate.py scores it on how its ring follows them.

To add a method: write the function here and add it to METHODS.
"""
import numpy as np
from scipy import fft, ndimage
from skimage.filters import sato

from protocols.center_rings import find_ring


# -- "beamtime": the detector tfs/align.py used on 2026-11-20 -----------------------------------
# Copied from pcdshub/mfx tfs/align.py at fed1e45 (PR #322): _ridges, _circles, _vertex, _candidates,
# _same_ring, _find_ring, unchanged except the names. Per frame it is _find_ring with the radius the optics expects
# +-10 % (_pick_ring's size=0.1). On the beamline the candidate is then picked by how it moves with x/y
# steps and tracked near its last position; here each frame is detected on its own.

def _ridges(image, reference):
    ref = ndimage.gaussian_filter(reference.astype(float), 2)
    lit = ref > 0.2 * ref.max()  # the ratio is noise where the reference is dark
    ratio = np.where(lit, ndimage.gaussian_filter(image.astype(float), 1) / np.maximum(ref, 1e-9), 1.0)
    ratio = np.minimum(ratio, np.percentile(ratio[lit], 99.5))
    inside = ndimage.binary_erosion(lit, iterations=8)  # away from the beam's edge
    maps = {}
    for kind in ("dark", "bright"):
        line = sato(ratio, sigmas=[1, 2, 3], black_ridges=kind == "dark") * np.sqrt(ref)
        maps[kind] = np.where(inside, line - ndimage.median_filter(line, 15), 0.0)
    return maps, inside, lit


def _vertex(y):
    curve = y[0] - 2 * y[1] + y[2] if len(y) == 3 and np.all(np.isfinite(y)) else 0.0
    return float(np.clip(0.5 * (y[0] - y[2]) / curve, -0.5, 0.5)) if curve < 0 else 0.0


def _circles(line, inside, lit, radii, count=3, near=None, within=None):
    shape = line.shape
    rows, cols = np.indices(shape)
    distance = np.hypot(rows - shape[0] // 2, cols - shape[1] // 2)
    lines, area = fft.rfft2(line), fft.rfft2(inside.astype(float))
    best, best_radius = np.full(shape, -np.inf), np.zeros(shape)
    for radius in radii:
        ring = fft.rfft2(fft.ifftshift(np.clip(1.5 - np.abs(distance - radius), 0, 1)))
        total, n = fft.irfft2(lines * ring, shape), fft.irfft2(area * ring, shape)
        score = np.where(n > 1.5 * np.pi * radius, total / np.maximum(n, 1.0), -np.inf)
        better = score > best
        best[better], best_radius[better] = score[better], radius
    best[~lit] = -np.inf
    if near is not None:
        best[np.hypot(cols - near[0], rows - near[1]) > within] = -np.inf
    scores = best[np.isfinite(best)]
    if not scores.size:
        return []
    spread = 1.48 * np.median(np.abs(scores - np.median(scores))) or 1.0
    rows, cols = np.nonzero(np.isfinite(best) & (best == ndimage.maximum_filter(best, size=max(3, int(min(radii)) // 2))))
    found = []
    for i in np.argsort(best[rows, cols])[::-1][:count]:
        row, col = rows[i], cols[i]
        found.append((col + _vertex(best[row, col - 1:col + 2]), row + _vertex(best[row - 1:row + 2, col]),
                      best_radius[row, col], (best[row, col] - np.median(scores)) / spread))
    return found


def _candidates(image, reference, radii, count=3, near=None, within=None):
    maps, inside, lit = _ridges(image, reference)
    found = sorted(((np.array(c[:3]), kind, c[3]) for kind in maps
                    for c in _circles(maps[kind], inside, lit, radii, count, near, within)), key=lambda c: -c[2])
    kept = []
    for circle, kind, score in found:
        if all(np.hypot(*(circle[:2] - other[:2])) > 10 for other, _, _ in kept):
            kept.append((circle, kind, score))
    return kept[:count]


def _same_ring(ridges, kind, circle, near, within):
    """The circle of `circle`'s kind and radius (+-2 px) in `ridges` (_ridges) within `within` px of `near`, or None."""
    found = _circles(ridges[0][kind], *ridges[1:], np.arange(circle[2] - 2, circle[2] + 2.5), 1, near, within)
    return np.array(found[0][:3]) if found else None


def beamtime(image, reference, frame, size=0.1):
    """Strongest circle of the expected radius (+-`size`) in image / reference, dark or bright."""
    radius = frame.expected_radius_px
    found = _candidates(image, reference, np.arange((1 - size) * radius, (1 + size) * radius, 1.0), 1)
    return found[0][0] if found else None


# -- "repo": protocols/center_rings.find_ring, as tuned on the twin -------------------------------

def repo(image, reference, frame):
    """find_ring from this repo, default parameters (tuned on 256x256 twin images). No prior on the radius."""
    return find_ring(image)


METHODS = {
    "beamtime": beamtime,
    "repo": repo,
}

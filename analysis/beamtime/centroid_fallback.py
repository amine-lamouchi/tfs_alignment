"""
Centroid fallback for a lens with no ring (tfs_08, aligned with tfs_06 in), tested on the recorded images.

The fallback: target = the beam centroid with the partner (tfs_06) alone. Insert tfs_08, measure the centroid,
step x then y by STEP mm to measure the 2x2 gain M (px per mm), move by M^-1 (target - centroid) (at most MAX_MOVE mm
per move), repeat until the centroid is on the target. Centroid = tfs/align.py's _centroid (protocols.center_lenses).

On the recorded tfs_08 images of both runs:
  1. linearity: affine fit of centroid vs (x, y) on all images; leave-one-out prediction error;
  2. calibration: M from the first three images (start, x step, y step: 0.2 mm, as proposed) vs the full fit;
  3. first move: where the fallback would send tfs_08 from the start image, vs where the full fit puts the
     centroid on the target;
  4. noise: the same configuration imaged twice (tfs_06 alone, at the start of its segment and just before tfs_08).
Then a modelled closed loop on the fitted model, with that noise scaled to N frames per measurement (assumes
shot-to-shot jitter, no drift): final distance from the fitted centred position, and the number of moves.

    python analysis/beamtime/centroid_fallback.py      # a few seconds
"""
import numpy as np

from beamtime import DATA, load_runs, positions, segment_frames
from protocols.center_lenses import centroid

MAX_MOVE = 0.2  # mm per move, as tfs/align.py
ITERATIONS = 6
FRAMES_PER_IMAGE = 5  # the recorded images are 5-frame averages
TARGET_FRAMES = 50  # the target averaged like the lenses-out spot
TRIALS = 2000


def affine(P, C):
    """C ~ c0 + P @ M.T: returns c0 (2,), M (2x2: [[dcol/dx, dcol/dy], [drow/dx, drow/dy]]), residuals (px)."""
    A = np.column_stack([np.ones(len(P)), P])
    coef, *_ = np.linalg.lstsq(A, C, rcond=None)
    c0, M = coef[0], coef[1:].T
    return c0, M, np.hypot(*(C - (c0 + P @ M.T)).T)


def simulate(c0, M, p_start, target, sigma5, frames, step, rng):
    """The fallback on the linear model c(p) = c0 + M p, with noise sigma5 * sqrt(5 / frames) per measurement."""
    sigma = sigma5 * np.sqrt(FRAMES_PER_IMAGE / frames)
    sigma_t = sigma5 * np.sqrt(FRAMES_PER_IMAGE / TARGET_FRAMES)
    p_star = np.linalg.solve(M, target - c0)
    errors, moves = [], []
    for _ in range(TRIALS):
        meas = lambda p: c0 + M @ p + rng.normal(0, sigma, 2)  # noqa: E731
        t = target + rng.normal(0, sigma_t, 2)
        p = p_start.copy()
        c = meas(p)
        cx, cy = meas(p + [step, 0]), meas(p + [0, step])
        Mc = np.column_stack([(cx - c) / step, (cy - c) / step])
        n = 0
        for n in range(1, ITERATIONS + 1):
            p = p + np.clip(np.linalg.solve(Mc, t - c), -MAX_MOVE, MAX_MOVE)
            c = meas(p)
            if np.all(np.abs(t - c) < 2 * sigma):  # on target within the noise
                break
        errors.append(np.hypot(*(p - p_star)) * 1e3)
        moves.append(n)
    return np.median(errors), np.percentile(errors, 90), np.median(moves)


rng = np.random.default_rng(0)
noise = []
models = {}
for run in [r for r in load_runs(DATA) if r.lens_frames()]:
    print(f"\n===== {run.name[-6:]}")
    tfs06 = [f for f in run.frames if f.lens == "tfs_06"]
    partner, first06 = tfs06[-1], tfs06[0]
    target = centroid(partner.image.copy())
    repeat = np.hypot(*(centroid(first06.image.copy()) - target))
    noise.append(repeat / np.sqrt(2))
    print(f"  target (centroid, tfs_06 alone, image {partner.index}): ({target[0]:.1f}, {target[1]:.1f})")
    print(f"  noise: tfs_06 alone imaged twice (images {first06.index} and {partner.index}, same position within "
          f"{abs(first06.y - partner.y) * 1e3:.0f} um): centroids {repeat:.1f} px apart -> {repeat / np.sqrt(2):.1f} px per image")

    frames = segment_frames(run, "tfs_08")
    x, y = positions(frames, 0.2)
    P = np.column_stack([x, y])
    C = np.array([centroid(f.image.copy()) for f in frames])

    c0, M, res = affine(P, C)
    loo = []
    for i in range(len(P)):
        keep = np.arange(len(P)) != i
        c0i, Mi, _ = affine(P[keep], C[keep])
        loo.append(np.hypot(*(C[i] - (c0i + Mi @ P[i]))))
    p_star = np.linalg.solve(M, target - c0)
    print(f"  1. linearity, all {len(P)} images: gains dcol/dx {M[0, 0]:+.0f}, drow/dy {M[1, 1]:+.0f} "
          f"(cross {M[0, 1]:+.0f}, {M[1, 0]:+.0f}) px/mm; residuals rms {np.sqrt(np.mean(res ** 2)):.1f} px; "
          f"leave-one-out error median {np.median(loo):.1f}, max {np.max(loo):.1f} px")
    print(f"     centroid on target with tfs_08 at x {p_star[0]:+.3f}, y {p_star[1]:+.3f} mm")

    dP = np.column_stack([P[1] - P[0], P[2] - P[0]])
    dC = np.column_stack([C[1] - C[0], C[2] - C[0]])
    Mc = dC @ np.linalg.inv(dP)
    print(f"  2. calibration from images {frames[0].index}-{frames[2].index} (steps x {dP[0, 0]:+.3f}, y {dP[1, 1]:+.3f} mm): "
          f"dcol/dx {Mc[0, 0]:+.0f}, drow/dy {Mc[1, 1]:+.0f} px/mm "
          f"({Mc[0, 0] / M[0, 0] - 1:+.0%}, {Mc[1, 1] / M[1, 1] - 1:+.0%} from the full fit)")

    p1 = P[0] + np.linalg.solve(Mc, target - C[0])
    nearest = int(np.argmin(np.hypot(*(P - p1).T)))
    print(f"  3. first move from image {frames[0].index} (x {P[0, 0]:+.3f}, y {P[0, 1]:+.3f}): to x {p1[0]:+.3f}, y {p1[1]:+.3f} mm, "
          f"{np.hypot(*(p1 - p_star)) * 1e3:.0f} um from the full fit's centred position "
          f"(nearest recorded image {frames[nearest].index}, {np.hypot(*(P[nearest] - p1)) * 1e3:.0f} um away, "
          f"its centroid {np.hypot(*(C[nearest] - target)):.1f} px from the target)")
    models[run.name[-6:]] = (c0, M, P[0], target)

sigma5 = float(np.mean(noise))
print(f"\n===== 4. modelled closed loop (fitted model of each run, noise {sigma5:.1f} px per 5-frame image, "
      f"target from {TARGET_FRAMES} frames, at most {MAX_MOVE} mm per move, {ITERATIONS} moves)")
print(f"  {'run':6s} {'step mm':>8s} {'frames':>7s}   final error from the centred position: median / 90%     moves")
for name, (c0, M, p_start, target) in models.items():
    for step in (0.02, 0.2):
        for frames in (5, 20, 50):
            med, p90, moves = simulate(c0, M, p_start, target, sigma5, frames, step, rng)
            print(f"  {name:6s} {step:8.2f} {frames:7d}   {med:6.0f} / {p90:4.0f} um{'':27s}{moves:.0f}")

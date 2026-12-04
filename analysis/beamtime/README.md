# TFS ring alignment: what the Nov 20 beamtime data shows

**Data:** DG2 images and motor logs of `tfs/align.py` (pcdshub/mfx PR #322, commit fed1e45, ring method) at
9.85 keV, no prefocus lens. Two runs:

- **07:30:** tfs_04, tfs_06, tfs_08
- **07:51:** tfs_02, tfs_04, tfs_06, tfs_08

Each run starts with one lenses-out image. Every image is matched to the motor readbacks.

## The runs

**How to read a frame:**

- **Left:** the DG2 image. The `+` and `−` marks are fixed marks on the YAG.
- **Middle:** the image divided by the lenses-out image, which shows only what the lens changed.
  The ring is easiest to see here.
- **Right:** the x/y path of the lens being aligned.
- **Green `+`:** the target, the beam's centre with all lenses out.
- **Orange dashed circle:** the beamtime detector run on that image alone.

For each lens, the first three images are the calibration (start, x step, y step). They are followed by
up to six correction moves.

**07:51:**

![07:51 run](gifs/tfs_align_20261120_075108.gif)

- **Images 1–9, tfs_02:** a thin dark ring around the beam. y zig-zags between −0.14 and −0.25 mm.
- **Images 10–18, tfs_04:** small moves, then "converged", but not on its ring (see below).
- **Images 19–27, tfs_06:** a straight path to x −1.16 mm. The lens slides off the beam.
- **Images 29–37, tfs_08 (with tfs_06 in):** a small focused spot that turns into a crescent. No clear ring.

**07:30:**

![07:30 run](gifs/tfs_align_20261120_073042.gif)

- **Images 1–9, tfs_04:** x jumps to ~0.35 mm and "converges" there. At 07:51 it stopped at x ≈ 0.14.
- **Images 10–18, tfs_06:** the same runaway, but in another direction (y −0.96 instead of +0.67 mm).

Slower GIFs (2.5 s per image) and every frame as a PNG: `python analysis/beamtime/make_gifs.py --frame-ms 2500 --suffix _slow --png`.

## How the failures were found

`replay.py` re-runs `align.py`'s ring pick and tracking on the recorded images. It reproduces the logged
candidate circles to within ~1 px. The moves it asks for match the motor log to within the motors' accuracy
(~5–25 µm). So it shows what the beamline actually tracked, image by image.

## Results per lens

Lens make-ups are from `MFX_transfocator_CRL_reference.pdf`.

| Lens | Make-up (aperture Ø) | Ring searched at the beamtime | Real ring | What went wrong |
|---|---|---|---|---|
| **tfs_02** | 1 × 500 µm (1414 µm) | 184 px ±10% | ~180 px ✓ | right ring. The tracking alternated between two circles 24 px apart, so y oscillated and never converged |
| **tfs_04** | 2 × 500 µm (1414 µm) | 128 px ±10% | **~170 px** | its ring was outside the search window, so it picked other circles. Neither "convergence" was on its ring. At 07:30 the tracking also jumped to a circle on the target: a false convergence |
| **tfs_06** | 4 × 500 µm (1414 µm) | 87 px ±10% | **~170–180 px** | its ring was outside the search window, so only wrong circles could be picked. The lens was driven 1.2 mm away in both runs |
| **tfs_08** | 1 × 50 µm (450 µm) | 72 px ±10% (tfs_06's ring, shrunk) | not found | its target, tfs_06's ring, was found with tfs_06's wrong radius, ~75 px off. Its ring is not found even at the corrected radius |

![tfs_04 at 07:30: tracked circle (orange) against where the picked ring should be (blue)](figures/replay_073042_tfs_04.png)

![tfs_02 at 07:51: the tracked circle alternates between two circles](figures/replay_075108_tfs_02.png)

## Main issues

1. **The predicted ring radius is wrong for the multi-lens stacks.** TFS 04, 06 and 07 are stacks of 500 µm
   lenslets (2×, 4×, 8×), so their aperture is 1414 µm, the same as tfs_02's.
   - **The mistake:** `align.py` and the simulator compute the aperture from the effective radius,
     2√(R_eff × 1 mm), which gives 1000, 707 and 500 µm.
   - **The result:** the predicted rings were 128 px (tfs_04) and 87 px (tfs_06) instead of ~181 and ~174 px,
     so the real rings were outside the ±10% search windows. tfs_08's target (tfs_06's ring) was wrong for the
     same reason.

   **Test with the corrected radii.** This is the same detector with the same ±10% window, run on each image
   on its own. Only images within 0.45 mm of the start count; further out, the ring leaves the beam.

   | Lens | Run | Radius (old → corrected) | Images whose ring follows the lens (old → corrected) | Lens centred at (mm) |
   |---|---|---|---|---|
   | tfs_04 | 07:30 | 128 → 181 px | 5/9 → **9/9** | (0.217, −0.190) |
   | tfs_04 | 07:51 | 128 → 181 px | 5/9 → **8/9** | (0.191, −0.169) |
   | tfs_06 | 07:30 | 87 → 174 px | 0/5 → **5/5** | (0.293, −0.152) |
   | tfs_06 | 07:51 | 87 → 174 px | 0/5 → **4/5** | (0.266, −0.176) |
   | tfs_08 | 07:30 | 72 → 144 px | 0/7 → 0/7 | – |
   | tfs_08 | 07:51 | 72 → 144 px | 3/6 → 0/6 | – |

   - **The two runs agree.** After the beam's 0.035 mm shift in x between them, they match to ~10 µm in x
     and ~20–25 µm in y.
   - **The beamtime's tfs_04 results were off its ring.** It stopped at (0.365, −0.104) and (0.140, +0.029).
2. **The detected circle changes a lot from one image to the next.** With the beamtime radii, the detector's
   circle on each image alone follows the lens on only some of the images:

   | Lens | 07:30 | 07:51 |
   |---|---|---|
   | tfs_02 | – | 3/9 |
   | tfs_04 | 5/8 | 6/8 |
   | tfs_06 | 1/10 | 0/10 |
   | tfs_08 | 1/9 | 0/9 |

   The corrected radii make tfs_04 and tfs_06 stable (see the table above). tfs_02's radius was already
   right, but its strongest circle switches between nearby circles of the same size, such as the dark and
   bright lines of its edge ~12 px apart.
   - **`align.py`'s tracking never checks the move.** After each move it takes the strongest circle within
     ~90 px of the last one. Jumps of 24–110 px went unnoticed (tfs_02, tfs_04 at 07:30, tfs_06).
   - **`align.py`'s calibration step is too small.** Its 0.05 mm step moves a ring only ~13 px, while
     competing circles are 10–25 px apart, so its start-up test can pass a wrong circle.
3. **There is no fallback.** A lens with no ring is put back where it started. The centroid method exists,
   but only as a mode for all lenses.

## The fixes (`protocols/align.py`)

`protocols/align.py` is `tfs/align.py` as it ran, plus two fixes, one commit each, so each one shows as a diff.

1. **A stack's aperture is its lenslets'** (`LENSLETS`, `_aperture()`). `_expected_ring` with the twin's lenses at
   9.85 keV:

   | Ring (lens moved) | Without the fix (what it printed on Nov 20) | With it |
   |---|---|---|
   | tfs_02 | 184 px | 184 px |
   | tfs_04 | 128 px | **181 px** |
   | tfs_06 | 87 px | **175 px** |
   | tfs_06's (tfs_08 moved, tfs_06 in) | 72 px | **145 px** |

   On the recorded images these radii find the rings of tfs_04 and tfs_06 (Main issues, point 1).
2. **Fall back on the centroid** (`_centroid_fallback()`). This applies when no ring is found or it does not
   converge, and only if the lens moves the centroid at least 10 px per 0.2 mm step. Each centroid is the mean of
   50 frames. The target is the centroid without the lens: the spot, or the centroid with the partner alone for
   tfs_08.
   - **On the recorded tfs_08 images** (`centroid_fallback.py`):
     - the centroid moves 121–135 (x) and 95–104 (y) px/mm, against 3–7 px of noise per 5-frame image;
     - the gains from the beamline's own 0.2 mm calibration steps are within 10–19% of a fit on all images;
     - the first move lands 19 µm (07:30) and 58 µm (07:51) from where the centroid is on target.
   - **A modelled loop on that fit:**
     - 0.2 mm steps converge in one move, to 22–26 µm with 50 frames per centroid;
     - `_align_centroid`'s 0.02 mm steps move the centroid less than the noise and end up to 1.5–1.8 mm off (90th
       percentile).
   - **On the twin** (`check_align_fixes.py`, with `align.py`'s EPICS helpers swapped for the twin's):
     - tfs_08 goes from 141 µm to 2.3 µm off the beam axis;
     - tfs_02 moves the centroid only 7–8 px per step, so it is left where it was.

Neither fix has been run end to end: `align.py` needs MFX's EPICS PVs, so it runs in hutch-python, not on the twin.

## Files

| File | What |
|---|---|
| `beamtime.py` | loads a run: images, lenses in, motor readbacks, the optics' expected ring |
| `make_gifs.py` | the GIFs (`--frame-ms 2500 --suffix _slow --png` for slower ones and every frame as a PNG) |
| `replay.py` | replays `align.py`'s pick and tracking on the recorded images |
| `methods.py`, `evaluate.py` | ring detectors (`detect(image, reference, frame)`, including `align.py`'s) and their score on the data |
| `fix_radius_test.py` | `align.py`'s detector with the corrected radii, on the recorded images (~1 min) |
| `centroid_fallback.py` | the centroid fallback on the recorded tfs_08 images, and the modelled loop (seconds) |
| `check_align_fixes.py` | both fixes in `protocols/align.py` on the twin (~1 min) |

The data, Amine's `beamtime_2026-11-20.zip` unpacked into `data/beamtime_2026-11-20/` (72 MB), is not in git.

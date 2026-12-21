# tobii_adapt

Gaze-adaptive learning materials for physics education research. While a
student works on a task, real-time eye-tracking data (Tobii Pro Fusion)
triggers hints. Tobii Pro Lab records the session through an
**External Presenter** project.

The decisions and their reasons are in [design_notes.md](design_notes.md).

## Development (Linux or Windows, no tracker needed)

Requires [uv](https://docs.astral.sh/uv/). Python 3.10 is installed automatically.

```bash
uv sync
uv run python -m tobii_adapt            # start dialog; the mouse stands in for gaze
uv run python -m tobii_adapt --debug    # with AOI/gaze overlay (toggle with D)
uv run pytest                           # tests (headless)
```

In the window, press **SPACE** to start or go to the next stimulus, **D** to toggle the debug overlay, and **Esc** twice to abort.

Session data goes to `~/Documents/tobii_adapt/sessions/<participant>_<time>/`
(override with `TOBII_ADAPT_DATA`):

| File | Content |
|---|---|
| `meta.json` | App version, settings, screen, tracker, calibration, Pro Lab info and errors |
| `gaze.csv` | Every gaze sample, with the stimulus and hint on screen at the time |
| `events.csv` | Stimulus start/end, AOI enter/exit with dwell, hint show/hide, displayed media, keys; with a metric also every fixation, saccade and the final score (`metric_result`) |
| `answers.csv` | Sessions with tasks: one row per task with answer, correctness, answer time, hint start/end and the trigger decision |
| `hint_schedule.json` | Complete IG sessions: the hints as shown, for the yoked KG1 partner |
| `media/` | The exact screen images shown (also uploaded to Pro Lab) |
| `config/` | Copies of the session and stimulus YAML files used |

## Playing with a webcam (experimental)

Medusa can be played with an ordinary webcam instead of an eye tracker. This is
for fun, not for collecting data. It only works when run from source; the
installed app does not include it.

```bash
uv sync --extra webcam
uv run python -m tobii_adapt --source webcam     # or choose "Webcam" in the start dialog
uv run python tools/webcam_accuracy.py           # optional: measure the accuracy (about a minute)
```

The calibration takes about 30 s. Light on your face and a still head matter
most. Because webcam gaze is off by 1-3°, areas count as 2-3° wider on each side
(press **D** to see them); the stimulus files are the same as for the eye tracker.
A ring shows where the webcam thinks you are looking: an area counts as soon as the
ring touches it. If the ring is clearly off, restart and calibrate again.
Images are processed on your computer and never stored. On first use, the face
model is downloaded from Google.

## The study: partial derivatives

Two sessions, run one after the other with the **same participant ID**:

1. **Partielle Ableitungen 1: Lernphase**: 12 Cartesian fields. Choose the group in the start dialog (or `--group`):
   - **IG**: a row or column is highlighted if the gaze shows too few saccades along the axis of the derivative.
   - **KG1**: the same highlights, at the same times and in the same task order, as a randomly drawn IG participant.
   - **KG2**: no highlights.
2. **Partielle Ableitungen 2: Transfer**: 12 fields with inverted or rotated axes, then 12 in polar coordinates, without help. The same for everyone.

Each task: fixation cross, field for a fixed time, then the answer with **1** (negative), **2** (zero) or **3** (positive) and SPACE to confirm.

A KG1 participant needs a finished IG session that nobody else has used, made on the same PC with the same
stimuli, settings and gaze source. Otherwise the app says so and does not start.
To try it with the mouse, run IG first, then KG1 with another participant ID:

```bash
uv run python -m tobii_adapt --session stimuli/partial_derivatives_1_learning.yaml --group IG --debug
```

The times and thresholds are at the top of `stimuli/partial_derivatives_1_learning.yaml`. They are **assumptions**, not
based on gaze data. `tools/simulate_trigger.py` shows how often artificial viewers would get a highlight.
The fields and instruction pages come from `tools/make_partial_derivative_stimuli.py`.

## Making stimuli

A stimulus is a folder in `stimuli/` with an image and a `stimulus.yaml`; add
it to a session file such as `stimuli/medusa.yaml` (the default the launcher
offers). Coordinates are **normalized to the image** (0..1, origin top-left):

```yaml
id: my_task
image: task.png
advance: key                  # or {after_s: 60}
aois:
  - id: y_axis
    rect: [0.07, 0.20, 0.08, 0.68]          # x, y, width, height
  - id: curve
    polygon: [[0.15, 0.68], [0.66, 0.36], [0.66, 0.41], [0.15, 0.73]]
hints:
  - id: slope
    text: Velocity is the slope of the x–t graph.
    box: [0.71, 0.28, 0.25, 0.30]           # where the hint appears
    trigger: {aoi: y_axis, dwell_ms: 800}
    once: true                              # false: may fire again after gaze left the AOI
    hide_after_s: null                      # null: stays until the stimulus ends
```

Use `--debug` with the mouse source to check that AOIs line up with the image.
`tools/make_example_stimulus.py` shows how the example was generated.

Session files directly in `stimuli/` appear in the launcher's *Session* list under their `title`.

### Gaze score and feedback box

A stimulus can also score how strictly the saccades follow the horizontal and
vertical directions (example: `stimuli/divergence/`, session `divergence.yaml`):

```yaml
metrics:                                    # at most one per stimulus so far
  - id: axis_alignment
    type: saccade_alignment
    aoi: field                              # only saccades within this AOI count
    min_saccade_deg: 1.5                    # shorter ones are ignored
    window: null                            # N: only the last N saccades
feedback:                                   # optional; shown when the stimulus ends, SPACE continues
  box: [0.70, 0.36, 0.28, 0.41]
  text: "Score: {score}, horizontal {horizontal} %, vertical {vertical} %, n = {n}"
```

1 means purely horizontal/vertical, 0 purely diagonal, and **random looking gives about 0.5**.
Horizontal scanning alone already gives 1, so read the score together with the shares
(random looking: 25 % horizontal, 25 % vertical, 50 % oblique).
While the feedback box is shown, gaze is logged (marked `feedback`) but not scored.

The detection works in degrees of visual angle. Set `viewing_distance_cm` in the session
file (default 65); the screen width comes from the tracker's display setup, or from the
monitor. `meta.json` records the values used (`visual_angle`).

### Gaze trigger, highlight and task

These parts belong together (example: `stimuli/partial_derivatives/learn_*`):

```yaml
image: field.png                            # needs a transparent background for highlights
task: {quantity: dFx_dy, correct: positive} # adds fixation cross and answer screen; negative | zero | positive
metrics:
  - {id: comparisons, type: axis_saccades, aoi: field, axis: vertical}  # or horizontal, radial, azimuthal (with center)
hints:
  - id: cue
    highlight: [0.48, 0.19, 0.05, 0.74]     # band behind the image, instead of box and text
    trigger: {metric: comparisons}          # after_s, fewer_than, min_valid, hide_after_s: see defaults.gaze_trigger
```

The session file needs an `answer` section. A stimulus with a gaze trigger must have a fixed viewing time.

## On the lab PC

One-time setup:

1. Install **Tobii Pro Eye Tracker Manager**. Update the Fusion's firmware and run **display setup** for the monitor used.
2. Install tobii_adapt from the latest GitHub release (`tobii_adapt-X.Y.Z-setup.exe`). No admin rights are needed.

Each session:

1. Open Pro Lab with an **External Presenter** project and go to the **Record** tab.
2. Start tobii_adapt. Enter the participant, choose source "Tobii eye tracker", keep "Record in Pro Lab" checked, and pick the screen.
3. Calibrate: follow the dots, check the result plot, then press SPACE to accept or R to redo.
4. Press SPACE to start the recording. The stimuli follow.
5. Afterwards, the recording is in Pro Lab's Analyze tab, with every screen state as its own medium and AOIs already defined.

## Releases and updates

1. Bump `__version__` in `src/tobii_adapt/__init__.py`, then commit.
2. `git tag v0.2.0 && git push --tags`
3. GitHub Actions ([release.yml](.github/workflows/release.yml)) tests, builds and self-tests the app, builds the installer and publishes a release with `SHA256SUMS.txt`.

At startup, the installed app checks for a newer release and offers to install it. It verifies the checksum, runs the installer silently and restarts.
Set `GITHUB_REPO` in `src/tobii_adapt/__init__.py` to the repository (`owner/name`) first.
For a private repository, set `TOBII_ADAPT_GITHUB_TOKEN` on the lab PC to a read-only token.
Offline PCs: Updates → *Install from file…*.
Versions up to 0.3.1 can fail with `CERTIFICATE_VERIFY_FAILED` on a fresh Windows PC: download the installer from the releases page once and run it by hand.

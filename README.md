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
| `events.csv` | Stimulus start/end, AOI enter/exit with dwell, hint show/hide, displayed media, keys |
| `media/` | The exact screen images shown (also uploaded to Pro Lab) |
| `config/` | Copies of the session and stimulus YAML files used |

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

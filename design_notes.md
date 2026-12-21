# Design notes: tobii_adapt

Gaze-adaptive learning materials: while a student works on a physics task,
real-time eye-tracking data triggers hints. Tobii Pro Lab records the session
in parallel, so the usual analysis workflow stays available.

Status: prototype, first working version of the study (section 3). Last updated: 2026-12-22.

---

## 1. Decisions

| # | Decision | Why |
|---|----------|-----|
| D1 | **Hardware: Tobii Pro Fusion** (screen-based) | Available in the group. |
| D2 | **Pro Lab project type: External Presenter.** Our app shows the stimuli and reports to Pro Lab what was on screen and when. | We keep Pro Lab's analysis (AOIs, heatmaps, metrics) for media Pro Lab knows. A Screen Recording project would only give a video. |
| D3 | **Our app reads gaze directly through the Tobii Pro SDK** (`tobii-research`), alongside Pro Lab. | Pro Lab has no real-time gaze output for us. Several clients can connect to a Pro tracker at the same time. |
| D4 | **Our app does the calibration** (Pro SDK screen-based calibration). | In the External Presenter workflow the presenting app calibrates. The calibration is stored on the tracker, so Pro Lab's recording uses it too. |
| D5 | **Every screen state is its own Pro Lab medium.** "Stimulus without hint" and "stimulus with hint X" are rendered as separate full-screen images, uploaded with their AOIs, and switched on Pro Lab's timeline. One exception: a `{time}` placeholder in a hint text is filled in live on screen, while the Pro Lab medium shows `--` there (see "Dwell and hint rules"). | Pro Lab maps gaze onto the medium it believes is visible. If a hint were drawn over the image without telling Pro Lab, gaze on the hint would count as gaze on whatever is underneath. The `{time}` exception only changes text inside the hint box, which is its own AOI, so gaze mapping is unaffected. |
| D6 | **First stimulus: one image with AOIs; dwell on an AOI triggers a hint.** | Simplest case that runs the whole pipeline end to end. More stimulus types come later. |
| D7 | **Stimuli are data, not code.** One folder per stimulus with an image and a `stimulus.yaml` (AOIs, hints, trigger rules); a `session.yaml` lists them in order. | New stimuli or tuning need no programming and no new release logic. |
| D8 | **The app writes its own log** (gaze, AOI visits, hint decisions, displayed media, app version, config copy) independently of Pro Lab. | Evaluating the adaptive logic needs to know what the algorithm saw and decided. Pro Lab doesn't store that. |
| D9 | **Gaze sources behind one interface:** Tobii, webcam (D17), mouse (development), replay of a recorded `gaze.csv`. | Development happens on Linux without a tracker; replay allows tuning triggers on real data. |
| D10 | **Python 3.10 + PySide6 (Qt).** | `tobii-research` only ships wheels for CPython 3.10 (checked Dec 2026, v2.1.0). Qt gives precise full-screen rendering and packages well. PsychoPy was avoided because it packages badly. |
| D11 | **Windows installer built by GitHub Actions** (PyInstaller one-folder build, then Inno Setup), triggered by a tag `vX.Y.Z`. CI also self-tests the built `.exe`. | Lab PC runs Windows (Pro Lab is Windows-only); development is on Linux. |
| D12 | **In-app updates from GitHub Releases**, offered only at startup and only after confirmation. The download is verified against `SHA256SUMS.txt`, then the installer runs silently. Certificates are checked by Windows itself (`truststore`), because Python alone misses root certificates that Windows has not downloaded yet; `certifi` is the fallback. "Install from file…" exists for offline PCs. | Easy updates on the lab PC, without ever updating mid-session. |
| D13 | **Per-user installation** (no admin rights). | Updates work on lab PCs without IT involvement. |
| D14 | **Gaze metrics are a second kind of tracker in the engine,** next to the AOI dwell trackers and fed by the same samples. First metric: axis alignment of saccades. For now it is only logged and shown, and triggers no hints. | Collect expert and novice data first; a threshold without data would be arbitrary. |
| D15 | **Score = mean of (cos 4θ + 1) / 2** over saccades within the vector field, always shown with the horizontal / vertical / oblique shares. | 0..1 without an arbitrary angle cutoff. The shares are needed because horizontal scanning alone gives 1. |
| D16 | **Optional feedback phase:** SPACE freezes the evaluation and shows a box (e.g. the score); SPACE continues. It is a separate Pro Lab medium, with `--` in place of the live values. | Pro Lab's timeline must stay gap-free, and gaze on the box must not count as gaze on the field. |
| D17 | **Webcam as an optional gaze source, for playing only** (EyeTrax). AOIs are widened at run time by a tolerance that belongs to the gaze source, not to the stimulus. Not in the installer, no Pro Lab, no sessions with a score. | One `stimulus.yaml` for all devices. Webcam gaze is off by 1-3°, too much for data collection. |
| D18 | **Study as two sessions** (learning, transfer) with the same participant ID, not one. | Each start calibrates, so the tracker is recalibrated before the transfer. Medusa and divergence stay as they are. |
| D19 | **Fixed viewing time, answer afterwards on a separate screen.** | With self-paced tasks a KG1 participant could finish before the partner's hint is due, and time on task would differ between groups. |
| D20 | **One check per task at a fixed time, not a sliding window.** Consequence: hints always start at about the same time, so yoking mainly transfers *which* tasks get one. | A sliding window would also fire for people who have finished comparing and just wait. |
| D21 | **The highlight shows only the direction:** one row or column, same look every time, fixed per task. | It must reveal neither component nor sign. Its position is balanced across the signs. |
| D22 | **The trigger check runs and is logged in all groups.** | Shows how often a KG1 hint was needed, and what KG2 would have received. |

## 2. Architecture

```
            ┌──────────────────────────── lab PC (Windows) ────────────────────────────┐
            │                                                                           │
 Pro Fusion ──USB──► Tobii runtime ──► Pro Lab (External Presenter project, Record tab)  │
            │              │                      ▲  WebSocket API (localhost:8080):    │
            │              │ Pro SDK              │  participant, media + AOIs,         │
            │              ▼                      │  start/stop, stimulus & custom      │
            │        tobii_adapt ─────────────────┘  events                             │
            │   gaze ─► engine (AOI dwell → hints) ─► display ─► session log (CSV/JSON) │
            └───────────────────────────────────────────────────────────────────────────┘
```

Code layout (`src/tobii_adapt/`):

| Module | Role |
|---|---|
| `gaze/` | `GazeSource` interface; `TobiiSource`, `WebcamSource`, `MouseSource`, `ReplaySource` |
| `stimuli/model.py` | Load and validate `session.yaml` and `stimulus.yaml` |
| `stimuli/layout.py` | Converts between screen, pixel and image coordinates (letterboxing) |
| `stimuli/engine.py` | Real-time logic: AOI dwell tracking and hint triggering (pure Python, unit-tested) |
| `stimuli/saccades.py` | Online fixation/saccade detection (I-VT) and the axis-alignment score |
| `study.py` | Groups, task order, yoking (which IG session a KG1 participant gets) |
| `stimuli/smoothing.py` | Smooths jittery webcam gaze without blurring eye movements |
| `prolab/` | Pro Lab API client and recorder (keepalive, clock sync, async event sending) |
| `ui/render.py` | Renders every screen state once to an image, used for display, the log and Pro Lab |
| `ui/calibration.py` | Calibration screen via the Pro SDK, with a result plot |
| `ui/webcam_calibration.py` | Calibration screen for the webcam |
| `ui/experiment.py` | Full-screen window: calibration, then ready, then stimuli, then end |
| `ui/launcher.py` | Start dialog and update UI |
| `updater.py` | GitHub Releases check, download, verification, installer launch |
| `datalog.py` | Session folder: `meta.json`, `gaze.csv`, `events.csv`, `answers.csv`, `media/`, `config/` |

### Session flow

1. Start dialog: participant, session file, gaze source, Pro Lab on/off, screen.
2. Render all screen states at the screen's physical resolution and save them to the session folder.
3. Pro Lab: find or create the participant, upload media (only if not already there; the name contains a content hash), add AOIs.
4. Calibration (Tobii only), with a result plot. Accept, recalibrate or abort.
5. "Press SPACE to start": checks that Pro Lab is `ready`, syncs clocks, starts the recording.
6. Stimuli. Each ~8 ms tick: drain gaze samples, update the engine, log, switch the displayed state if a hint appeared or disappeared, and send the media change and a custom event to Pro Lab.
7. End: close the last media segment, stop and finalize the recording, write the log.

### Dwell and hint rules (engine)

- Gaze inside an AOI accumulates dwell time. Sample gaps are capped at 50 ms (webcam: 100 ms), so dropped samples don't count as dwell.
- Leaving for at most `grace_ms` (default 150) keeps the dwell; the time outside isn't counted. Leaving for longer resets it. An AOI can set its own `grace_ms`: a long grace lets separate short glances add up (strict, e.g. "don't look here"), a short one makes only one continuous look count (e.g. "really found it").
- Invalid samples (blinks, lost tracking) pause the dwell clock.
- A hint fires when the dwell on its AOI reaches `dwell_ms`. `once: true` (default) means once per stimulus; with `once: false` it is re-armed after gaze has left the AOI.
- Only one hint is visible at a time; a new one replaces the current one. Optional `hide_after_s`.
- `final: true` on a hint (e.g. game won or lost) disarms all hints once it is shown, so nothing can replace it for the rest of the stimulus.
- `{time}` in a hint text is replaced by the seconds from stimulus onset (first display) to the deciding sample, e.g. "You lasted {time} s.". The value is also logged as `time_s` on the `hint_show` event, and the displayed text as `live_text` on the `display` event. Pro Lab's pre-rendered medium shows `--` there, because the value is unknown before the session.
- Gaze is the average of both valid eyes. Dwell uses raw gaze (webcam: smoothed); only the metrics use fixations.

### Webcam gaze (gaze/webcam.py)

- Calibration: 9 dots train the model, 5 more measure the remaining error. Their average offset is subtracted as a constant shift. One dot is not enough for that: each has its own local error, and in the second test run a one-dot correction made things worse (1.2° to 1.6°).
- The AOI tolerance is the error left after that, limited to 2-3°. Only dwell uses it.
- Smoothing (`stimuli/smoothing.py`): average over 1 s, restarted when gaze jumps by more than 2°. Used for dwell and the debug overlay; `gaze.csv` keeps the raw gaze. In a simulation with the measured jitter, sample-to-sample movement fell from 0.63° to 0.06° while the game reacted as before. A plain 1 s average missed every 0.3 s look at Medusa's eyes and lost every careful search, because it drifts across her face when gaze jumps from one side to the other.
- Two test runs (one person, 38 cm wide screen, 15 images/s): 2.3° and 1.2° mean error; about 1.3° in both after the shift correction. With these errors and 2° tolerance, a simulation of Medusa gave 98-99 % detected looks at the eyes, 98-100 % wins when looking at the shield, and at most 1 % unfair losses in 20 s. **Not yet checked with real players.**
- The player always sees a ring at the (smoothed) gaze point, so that losses make sense despite the inaccuracy. Its radius is the AOI tolerance, so an AOI counts exactly when the ring touches it. A ring rather than a dot: it does not claim more precision than there is, does not cover the target, and tempts the eyes less to chase it. It makes the game somewhat easier. Eye tracker and mouse show nothing.
- MediaPipe is pinned to 0.10.21: version 1.5.0 connects to Google while running, 0.10.21 does not (checked with strace).

### Axis-alignment score (saccades.py)

- Background: Klein et al. (2018) found that the best students made mainly horizontal and vertical saccades when evaluating divergence through partial derivatives; Klein, Viiri & Kuhn (2019) replicated it. As there, a saccade is the direction between two consecutive fixations inside the plot.
- Limits reported in the 2018 paper: the contrast is between the 2 best and 3 worst performers; for single fields, correct and incorrect answers mostly did not differ; horizontal saccades dominate in general, so vertical ones are more informative. The score describes a scanning strategy, not expertise.
- Fixations: I-VT, 30°/s (mouse: 5°/s), velocity over 20 ms on lightly smoothed positions, at least 60 ms long, fragments closer than 0.5° and 75 ms are merged. Klein et al. also used an acceleration criterion; we don't.
- In simulations with 60-250 Hz and noise up to 0.2° (SD per axis), all fixations were found and the score was off by at most 0.005. **Not yet checked on real gaze data.**
- Ignored saccades: a fixation outside the AOI, shorter than `min_saccade_deg`, or more than 500 ms between the fixations. `events.csv` lists them with the reason.
- With n saccades, chance variation of the score is about 0.35/√n (n = 20: ±0.08).

### Timing

- All app timestamps use the Tobii SDK system clock (`tr.get_system_time_stamp()`, µs), the same clock as the gaze samples.
- Offset to Pro Lab's clock: measured when the recording starts. The round trip with the smallest RTT out of 7 is used; offset and RTT are stored in `meta.json`.
- Hint events carry the time of the deciding sample. Display changes are timestamped right after the repaint. Hint latency is roughly tracker latency + ≤ 8 ms tick + rendering + monitor; **not measured yet.**

## 3. Study: partial derivatives

Question: how often do students determine the sign of partial derivatives correctly in *new* vector fields,
after practising with gaze-adaptive help (IG), with the same help on another person's schedule (KG1, yoked)
or without help (KG2)?

### Assumptions in this version

None of these are based on data. They are set in the session files, unless noted.

| Setting | Value | Reasoning |
|---|---|---|
| Viewing time per field | 20 s | Guess; 12 tasks take about 5 minutes. |
| Gaze check | 8 s after onset | Reading the question takes about 1.5 s; leaves 12 s, 7 s of them after the highlight. |
| Too few saccades | < 8 horizontal (∂x), < 6 vertical (∂y) | Simulation below. |
| Minimum valid gaze | 50 % | Otherwise no decision and no highlight: lost tracking looks like missing saccades. |
| Highlight duration | 5 s | Enough to scan 8 arrows once or twice. |
| Counted saccade | at least 1.5°, within ±22.5° of the axis | Neighbouring arrows are about 2.4° apart. |
| IG session usable as partner | at most 2 of 12 tasks without a decision | In `study.py`. |

Simulated viewers (`tools/simulate_trigger.py`, 120 Hz, 0.15° noise, 5 % data loss), share of tasks with a highlight:

| Viewer | ∂x (< 8) | ∂y (< 6) |
|---|---|---|
| 70 % of jumps along the asked axis | 0 % | 0 % |
| 35 % | 4 % | 9 % |
| none on purpose, habit only (45 % horizontal, 20 % vertical) | 48 % | 88 % |

Even with separate thresholds, ∂x tasks trigger less often: horizontal scanning out of habit cannot be told apart from
comparing on purpose. Real viewers also look at the question and the axes more often, so expect more highlights than here.

### Work package: thresholds from gaze data

1. Record the learning session without help (KG2) with some students; the check is logged anyway.
2. Recompute the check for other times and thresholds, separately for ∂x and ∂y, with the app's own saccade detection.
3. Choose by a criterion fixed beforehand (e.g. at most 20 % of tasks solved correctly get a highlight) and test it on
   people not used for choosing.
4. Set the highlight duration: at least the time people need to scan a row or column.
5. Freeze values and app version. These recordings do not belong to the main study.

### Items

- All fields are linear, so each derivative has one sign everywhere. The generator checks this and that typical mix-ups
  (wrong direction, wrong component, component's sign instead of its change in about half of the tasks) lead to another answer.
- Inverting x flips the direction *and* the component: ∂x Fx and ∂y Fy keep their sign. Inverted axes are therefore only
  used for ∂x Fy and ∂y Fx, rotated axes for the rest. Every axes task has a different answer if the axes are ignored.
- Polar fields cover a quarter circle, because around a full circle no component can keep increasing.

### Not done yet

- Random assignment to groups. The operator chooses the group and sees it.
- Phase 01 (introduction, pretest?) and the wording of the instruction pages, which are drafts. They do not mention the
  highlight, as KG2 never sees one.
- KG1 needs the IG session folders on the same PC.
- *Replay* of a learning session does not match: the task order is random and answer times vary.

## 4. Open questions (to settle with the team or check on the lab PC)

1. **Pro Lab license edition:** does ours include External Presenter projects?
2. **External Presenter workflow on the real setup:** a first test with the Fusion and Pro Lab on 2026-12-21 worked without problems. To check in detail: state `ready` in the Record tab, AOI import via the API (`AddAois`), media naming, gap-free timeline, and that our calibration is used for Pro Lab's recording.
3. **Tobii Pro SDK license:** check that shipping the SDK's binaries inside our installer is allowed for internal research use. Also check whether the Fusion needs a license key for SDK use (we believe not).
4. **Repository public or private?** Stimuli (test items) would be public in a public repo. A private repo means the updater needs a read-only token on the lab PC (`TOBII_ADAPT_GITHUB_TOKEN`).
5. **Is the lab PC online?** If not, use "Install from file…".
6. **Code signing:** unsigned installers trigger Windows SmartScreen warnings. Ask IT whether they're allowed, or whether a signing certificate is available.
7. **Version freeze:** fix one app version per study and note it in the protocol. Each session's `meta.json` records the version.
8. **Which gaze patterns count as "wrong"?** For the study see section 3. The rules in the example stimulus are placeholders, not validated indicators. This is the research question.

## 5. Next steps

- [x] First run on the lab PC with the Fusion and Pro Lab (2026-12-21).
- [ ] Run IG and then KG1 of the learning session on the lab PC; compare the highlight times in both `answers.csv`.
- [ ] Thresholds from gaze data (section 3).
- [ ] Measure the end-to-end hint latency (for example, photodiode or high-speed camera); set Pro Lab's `screen_latency` accordingly (currently 10 ms).
- [ ] Add a calibration **validation** step (accuracy and precision in degrees), plus a head-position guide (Pro SDK user position guide).
- [ ] Compare the app's fixations with Pro Lab's for the same recording.
- [ ] Record experts and novices on the divergence session; check whether score or vertical share separate them.
- [ ] Then: hints triggered by the score (`trigger: {metric: ..., below: ..., min_saccades: ...}`).
- [ ] Replace raw dwell with an online fixation filter (I-VT) where useful.
- [x] Participant answers (three options), logged and sent to Pro Lab.
- [ ] More stimulus types, for example multi-page tasks, or hints triggered by gaze sequences between AOIs.
- [ ] An analysis script that reads `events.csv` and `gaze.csv` across sessions.

## 6. References

- Tobii Pro SDK (Python): <https://developer.tobiipro.com/python.html>
- Tobii Pro Lab API (External Presenter): documented in the Pro Lab user manual and API documentation
- Titta toolbox (Niehorster et al.), including the reference Pro Lab client `TalkToProLab`: <https://github.com/marcus-nystrom/Titta>
- Klein, Viiri, Mozaffari, Dengel & Kuhn (2018). Instruction-based clinical eye-tracking study on the visual interpretation of divergence: How do students look at vector field plots? *Phys. Rev. Phys. Educ. Res.* 14, 010116. <https://doi.org/10.1103/PhysRevPhysEducRes.14.010116>
- Klein, Viiri & Kuhn (2019). Visual cues improve students' understanding of divergence and curl: Evidence from eye movements during reading and problem solving. *Phys. Rev. Phys. Educ. Res.* 15, 010126. <https://doi.org/10.1103/PhysRevPhysEducRes.15.010126>
- Madsen, Rouinfar, Larson, Loschky & Rebello (2013). Can short duration visual cues influence students' reasoning and eye movements in physics problems? *Phys. Rev. ST Phys. Educ. Res.* 9, 020104.

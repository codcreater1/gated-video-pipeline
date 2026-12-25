# Design notes

Why the pipeline is built this way, including what went wrong. The [README](../README.md) has the overview.

## Engineering constraints

Every architectural decision here traces back to one reference machine: i5-9300H (4c/8t), 16 GB RAM, GTX 1650 with **4 GB VRAM**, 17 GB free on the system SSD, 1.4 TB on an external exFAT drive.

**No Docker.** WSL is broken on this machine (`REGDB_E_CLASSNOTREG`) and Docker Desktop wants ~10 GB that the system drive does not have. n8n is installed via npm — an officially supported path.

**Kokoro-ONNX, not PyTorch.** 82M parameters, ~300 MB of runtime, comfortable on CPU at roughly 1.0× realtime. PyTorch + CUDA would have wanted ~4 GB of disk, and Chatterbox does not fit in 4 GB of VRAM. Cost per minute of narration: **$0**.

**Long-form is concatenated, never rendered.** 8–12 minute episodes render in Remotion at a measured 13.3 fps; 40–60 minute compilations are stitched from them with `ffmpeg concat` in seconds. Rendering a 60-minute piece in one pass would take ~2.3 hours.

**Code on the internal drive, data on the external one — no exceptions.** This rule was broken exactly once and the cost was measured: installing n8n's dependency tree (232,320 files) onto the exFAT external drive wrote **31 MB in 45 minutes** before being cancelled. The same install on the internal NVMe finished in minutes. Small-file workloads and USB exFAT are incompatible in practice; large render outputs and model weights are exactly what the external drive is for.

Measured numbers live in [docs/benchmarks.md](benchmarks.md).

## Channels

|  | Channel A — Bedtime | Channel B — Story Time |
|---|---|---|
| Audience age | 2–5 | 5–10 |
| Made for Kids | Yes | Yes |
| Length | 8–12 min episodes → 40–60 min compilations | 10–20 min |
| Pacing | Slow, calm (`speech_rate=0.82`) | Normal narration |
| Status | Active | Inactive until phase 4 |

Both channels are marked Made for Kids because both target audiences are under 13, which is the point at which COPPA stops being a preference. Channel B has the better RPM if it is *not* marked MFK, and that is precisely the trade this codebase refuses to make — [`core/config.py`](../core/config.py) hard-codes it and `config.validate()` raises if any channel targeting under-13s is left unmarked. See [docs/content-guidelines.md §1](content-guidelines.md).

Channel B stays inactive until Channel A has 30+ videos and real retention data. One channel is faster to learn from and presents a smaller policy surface.

Both produce in **English**; YouTube's auto-dubbing (27 languages) covers ES / PT-BR / HI / ID / AR.

## Publishing

[`core/publish.py`](../core/publish.py) is the pipeline's only irreversible operation, and it is written to behave like it. Everything before it can be undone: a rejected job returns to the queue, a failed render is retried. A video that reaches YouTube becomes part of the channel's policy surface permanently.

So it produces nothing. It moves an already-approved file and re-verifies three things on the way:

- **Approval.** `approval.assert_publishable()` is called — a contract [`core/approval.py`](../core/approval.py) states explicitly.
- **The daily cap**, for the reason above.
- **The Made for Kids flag.** `config.validate()` holds this at the configuration level, but the value that reaches the API is built here. The upload body sets `selfDeclaredMadeForKids` — the writable field; `madeForKids` is read-only and sending it would leave the flag silently unset.

The variation fingerprint is committed *after* a successful upload, never at generation time, so unpublished attempts never pollute the comparison window.

Uploads are resumable in 4 MB chunks with exponential backoff on 5xx — a 40 MB episode that drops at 90% resumes instead of restarting. If the upload fails, the job stays `approved` and can be retried.

`snippet.defaultAudioLanguage` is set explicitly: YouTube's auto-dubbing does nothing without it, and leaving it empty would silently cancel the entire 27-language plan.

## The feedback loop, and why it is deliberately weak

[`core/analytics.py`](../core/analytics.py) closes the only loop in the system: it reads retention for published episodes and weights `ideation`'s axis selection accordingly. Settings, companions and narrative shapes that held attention get picked more often.

The interesting constraint is that **this feature must not work too well.** "Do more of what performed" is the instinct behind every recommendation-driven content operation, and followed honestly it converges on one setting, one companion, one shape — which is the exact pattern the variation gate rejects and the exact pattern the inauthentic-content policy targets. An unbounded optimizer here does not grow the channel; it terminates it.

So the weighting is clamped in three places:

| Bound | Value | What it prevents |
|---|---|---|
| Minimum samples before a value's weight moves | 3 episodes | One lucky video dominating the pool |
| Weight range | `0.5 – 2.0` | The best value is at most twice as likely as neutral — never exclusive |
| Floor above zero | no value reaches 0 | Feedback can bias the pool, never prune it |

Measurement uses `averageViewPercentage`, not views. Views scale with subscriber count and whatever YouTube's distribution did that day; they say little about whether a given episode held attention. Nothing is measured until an episode is at least 7 days old — the first days are a notification wave, not performance.

A test asserts that with the maximum weight applied, **every** value in the pool is still reachable. That test exists because the failure it guards against is silent: a pipeline that slowly narrows until the variation gate stops it.

## The asset pack, and a gate that was measuring nothing

`storyboard.py` derives an asset identifier for every scene — `bg/kar_altinda_cam_ormani/dusk`, `char/uzun_bacakli_balikcil/standing` — and the variation gate's visual axis compares those identifiers between episodes.

For a while, `SceneView.tsx` never read the background identifier. Whether the scene was a snowy pine forest, a beach or a bamboo grove, it drew the same treeline and the same stream. The identifiers differed, so the gate reported variation; the screen showed none. **The gate was measuring something that did not exist.**

[`remotion/src/backgrounds/`](../remotion/src/backgrounds/) closes that gap. Each of the 12 settings resolves to its own terrain — and the pack is code, not files, because `docs/content-guidelines.md §4` requires consistency *by construction*: the same identifier renders the same place in every episode, with no image model and no per-frame cost.

| | |
|:--:|:--:|
| ![Snowy pine forest](images/settings/kar_altinda_cam_ormani.png) | ![Bamboo grove](images/settings/bambu_korusu.png) |
| *snowy pine forest* | *bamboo grove* |
| ![Shore](images/settings/sahil_kumsali.png) | ![Tree hollow](images/settings/buyuk_bir_agacin_kovugu.png) |
| *shore* | *inside a tree hollow* |

Water only appears where it belongs — a stream for Fen's home, a moonlit lake, surf at the shore, and nothing at all in a meadow. Drawing the same water strip into every scene was the single biggest reason the settings looked alike.

### Keeping two languages in sync

Identifiers are generated in Python and resolved in TypeScript, in separate files that no compiler checks together. That produces a silent failure: add a setting to the pool, forget the renderer, and it quietly falls back to the default terrain — recreating the exact bug above.

So [`tests/test_backgrounds.py`](../tests/test_backgrounds.py) parses the TypeScript keyword tables and asserts against the Python pools: every setting resolves, every companion resolves, and **no two settings collapse onto the same terrain**. It also pins the ordering that makes `kar_altinda_cam_ormani` match snow rather than plain forest — it contains both keywords, and the wrong order silently drops the snow.

## Three formats, two of them derived

The episode is the only thing the pipeline generates from scratch. The other two formats are built from episodes that have already been published — which means they already cleared every gate.

| Format | How it is made | LLM cost |
|---|---|---|
| **Episode** (8–12 min) | Generated: idea → script → storyboard → narration → render | metered, capped at $4 |
| **Short** (20–59 s) | [`shorts.py`](../core/shorts.py) — one scene of a published episode, narration trimmed at a sentence boundary, re-rendered vertically | **$0** |
| **Compilation** (40–60 min) | [`compilation.py`](../core/compilation.py) — published episodes concatenated with `ffmpeg`, stream-copied | **$0** |

<img src="images/settings/short_vertical.png" width="270" align="right" alt="A vertical Short rendered at 1080×1920">

Shorts matter more than their length suggests. [`docs/content-guidelines.md §1`](content-guidelines.md) works through what Made for Kids turns off: Super Thanks, channel memberships, end screens, cards, comments, personalized ads. What survives is **Shorts revenue sharing** — so on an MFK channel, Shorts are the format that actually earns.

Deriving rather than generating is also the cheaper answer to variation. A Short inherits the variety of the episode it came from, and that episode already passed the gate.

Compilations are assembled, never rendered: a 60-minute single-pass render measures ~2.3 hours on this hardware, while `ffmpeg concat` with stream copy finishes in seconds because every episode shares one codec, resolution and frame rate.

<br clear="right">

### The variation gate needed a format lane

A Short takes its text from its parent episode. Compared against that episode, script similarity saturates and **no Short could ever pass the gate** — and it would fail quietly, because the gate would look like it was working.

So comparison is now scoped by format: Shorts compete with Shorts, episodes with episodes. This is a lane, not an exemption — a test asserts that two near-identical Shorts are still rejected, and another asserts that removing the lane brings back the original failure. The real question the gate asks is "is this different from the last 50 of *its own kind*".

Compilations get their own rule instead, because measuring script similarity on an assembly of its own members is meaningless. What matters there is whether two compilations share too many episodes: republishing the same twelve episodes in a different order is repetition in its plainest form, so overlap above 50% is refused.

## Scheduling, and the difference between a gate and a fault

The pipeline is driven by n8n, which calls `otomasyon run` on a schedule. That
hand-off is where automating a *gated* pipeline gets interesting.

A scheduler has to answer one question every night: did this go wrong? For most
pipelines a non-zero exit code means yes. Here it usually means the opposite —
the variation gate rejected a near-duplicate, or the daily ceiling was already
reached. **The pipeline worked.** Reporting that as a failure would page someone
every time a gate did its job, and a few weeks later the alerts get muted and a
real fault goes unnoticed.

So `otomasyon run` separates the two cases in its exit code:

| Code | Meaning | Should it alert? |
|---:|---|---|
| `0` | Video produced, waiting for approval | No — notify |
| `10` | A gate stopped it | **No — this is normal operation** |
| `1` | Something broke | Yes |

The distinction lives on `StageResult.halted`, not in string-matching the error
text, so each stage declares which kind of stop it is at the point it happens.
`--json` emits the same classification as a stable object (`outcome`,
`stopped_at`, `reason`, per-stage detail) for the scheduler to branch on.

### The workflows

[`workflows/`](../workflows/) holds three importable n8n exports:

| Workflow | Schedule | What it does |
|---|---|---|
| `production.json` | daily 09:00 | Runs the pipeline, branches three ways on the outcome |
| `publishing.json` | daily 20:00 | Publishes everything a human already approved |
| `analytics.json` | Mondays 08:00 | Refreshes retention, which re-weights ideation |

Every Execute Command node sets `onError: continueRegularOutput`. Without it
n8n treats exit `10` as a failed workflow and aborts — which would undo the
whole point of having a separate code for it. A test asserts this on every
command node, because the symptom is a workflow that looks broken while the
pipeline is working perfectly.

The exports are verified rather than assumed: they were imported into n8n
2.34.5 and exported back, confirming the nodes, connections and `onError`
settings survive the round-trip.

### Keeping the workflows honest

Workflows call the CLI by name from a JSON file no compiler checks. Rename a
command and n8n keeps running while the command fails every night, silently.
[`tests/test_automation.py`](../tests/test_automation.py) parses the exports and
asserts every command they invoke actually exists in the CLI, that all three
outcomes are branched separately, and that the workflows ship inactive so
cloning the repo never starts producing on its own.

## Thumbnails — the one place an image model is allowed

Everything the viewer watches is drawn in code, on purpose: the same component
renders the same character in every episode, so consistency is guaranteed by
construction rather than by prompting. [`core/thumbnail.py`](../core/thumbnail.py)
is the single exception, and the interesting part is the boundary that keeps it
from swallowing the rule.

A thumbnail is not video content. It is the marketing surface — one still per
video, and on a Made-for-Kids channel click-through is the strongest lever left
after retention, because MFK disables most of the others.

But generation is **never free-form**. The model is handed an actual rendered
frame of that episode as a reference and asked to recompose it, because
free-form generation fails twice over:

- It would draw a different otter every episode. Fen being constant is the only
  continuity the brand has.
- A thumbnail that does not represent the video is a misleading-thumbnail
  violation — not something to experiment with on a children's channel.

The prompt is built from that episode's own premise (setting, companion), carries
the channel's visual language, and explicitly excludes the banned topics from
[content-guidelines §3](content-guidelines.md). Tests assert all of it
without calling the API.

Two smaller decisions worth naming:

**It runs before approval, not at publish.** A thumbnail generated at upload time
is a thumbnail nobody looked at. It appears on the review card, so the human
approving the video approves the thumbnail with it.

**Cost is recorded, not estimated.** OpenRouter prices image output per token, so
there is no fixed per-image price to hard-code. The budget gate pre-checks with a
deliberately conservative figure, then the ledger records the real `usage.cost`
the API returns.

![A generated thumbnail: Fen and a fox in a snowy pine forest](images/thumbnail-example.jpg)

<sub>Generated live through OpenRouter for $0.039. Fen's design comes straight from
the episode's own rendered frame — the model recomposed it rather than inventing
an otter.</sub>

### Two things the live call taught us

**The reference frame is cropped before it is sent.** Reference-guided generation
preserves the reference's layout, so "crop in tight" was only half-obeyed and the
characters stayed too small to read at 320px. Fighting that with a stronger prompt
did not work. Cropping the source instead turns the model's layout-preservation
from a liability into the mechanism — and where to crop is not a guess, because
`SceneView` places the characters at fixed positions.

**The output format is read from the bytes, not from the request.** The API was
asked for `jpeg` and returned PNG. Saving that as `.jpg` and uploading it to
YouTube as `image/jpeg` would have had the thumbnail rejected. `detect_format()`
inspects the magic bytes and picks both the extension and the mimetype from what
actually arrived.

Neither was visible from the documentation or from the mocked tests. They only
appeared on the first real call — which is the argument for making that call
before shipping, not after.

### The test suite must not be able to spend money

Once a real key was present in `.env`, the pipeline's thumbnail stage started
making live calls **inside the test suite**: a full run went from 50 seconds to
287, quietly buying a thumbnail for every test that exercised the pipeline.

`tests/conftest.py` now blanks every paid-API key for the duration of every test,
and a test asserts that guard holds. A "forgot to inject the fake" mistake should
surface as a failure, not as a bill.

If `OPENROUTER_API_KEY` is unset the step is skipped and the pipeline continues —
a missing thumbnail is not a reason to consider a video unproduced.

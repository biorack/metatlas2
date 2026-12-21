# Progress Tracking ("Metabolomics_Tracking" sheet)

**Sheet:** [Metabolomics_Tracking](https://docs.google.com/spreadsheets/d/1cREKk1Z53ovr1Xa0tkmv_ecnT0vgTJ9HAlo1GQc30bE).

The targeted, untargeted and standards-annotation workflows record their own checkpoints. A job that runs every 15 minutes writes them to the **"Metabolomics_Tracking"** Google Sheet, so a supervisor can see where every project is without asking.

- Nothing to do in the notebooks or on the command line: the workflows record progress on their own (NERSC only).
- Only jobs started after go-live are tracked. There is no backfill.
- The sheet has one row per project (Projects), per project and polarity (Untargeted), per RTA/TGA analysis (Targeted, Custom), or per standards run (Standards).
- People can edit their own columns freely. The sync never overwrites them (see [Who owns which column](#who-owns-which-column)).
- Jira is still updated by hand. Type the ticket number (for example `374`) once in the Projects tab's **Ticket No.** column (in the **Jira** section). The sync turns it into a link to `USA-374`, and the other tabs show the same link.

---

## Reading the sheet

### Status values

Every step cell holds one of these values:

| Value | Meaning |
|---|---|
| `not-started` | No event for this step yet |
| `in-progress` | The step started (or was submitted) and has not finished |
| `done` | Finished successfully |
| `failed` | Finished with an error. The hover note says why |
| `na` | Does not apply (for example, a polarity with no files, or upload turned off) |

Hover over a step cell to see its note: status, time, user and details (error message, feature counts, GNPS2 task ID and so on).

### Tabs

| Tab | One row per | Step columns |
|---|---|---|
| **Projects** | Project (one chromatography run) of owners JGI, EB and EGSB | One section each for Untargeted, Targeted, Custom and Standards ([below](#the-projects-tab)) |
| **Untargeted** | Project × polarity | MZmine, FBMN, EB, GNPS2 download, Upload |
| **Targeted** | Project × RTA × TGA × polarity × atlas | Setup, RT align, Auto-ID, Curation, Summary, Upload |
| **Custom** | Same as Targeted, for [custom analyses](#custom-analyses) | Same as Targeted |
| **Standards** | Standards run (`standards_run_name`) | Setup, Annotation, RT align, Deposit Review, Deposit |

New rows are added at the top. Every RTA/TGA gets its own rows. Delete old rows if you don't need them: a deleted row comes back only if that analysis has new activity.

### The Projects tab

The Projects tab has two header rows: section names above column names.

| Section | Columns |
|---|---|
| Jira | Ticket No., Priority |
| Project Details | Project, Owner, Acquired, Proposal, PI, Chrom |
| Untargeted | Status, Detail, Sent to User |
| Targeted | Status, Detail, Review, Sent to User |
| Custom | Status, Detail, Sent to User |
| Standards | Status, Detail, Sent to User |

Notes, Pending tasks and Updated follow, outside any section.

**Untargeted and Targeted Status** combine the steps or rows of their tab:

- `failed` if any of them failed;
- `done` if all are `done` or `na`;
- `in-progress` if any has started;
- `none to do` if nothing applies (for example, no files in either polarity);
- otherwise `not-started`.

**Custom and Standards Status** start as `not yet determined`. The supervisor decides and sets `none to do` or `yes (not started)`. Once the project has rows on the Custom or Standards tab, the sync replaces that with their rollup: `in-progress`, `done` or `failed`.

| Section | Status rolls up | Detail |
|---|---|---|
| Untargeted | All step columns of the project's two Untargeted rows (Everything Bagel included) | Per polarity, how many of MZmine, FBMN and EB are `done`, out of those that apply: `NEG: 1/3 · POS: 2/2`. A step that is `na` (for example, EB submission off) is left out of the count. A polarity shows `error` if any of the three failed, and `na` if none applies |
| Targeted | Targeted rows with **Rollup** ticked | `RTA0+TGA1 · curation · 2/4`: the ticked runs, the first step not finished on all rows, and how many rows are finished |
| Custom | Custom rows with **Rollup** ticked | Same as Targeted |
| Standards | Standards rows whose Project lists the project | `SA1+RTA2 · deposit review · 4/6`: the annotation version (SA = annotation run, RTA = RT alignment run), the first stage not finished, and how many of the six stages are finished |

The six standards stages are the Standards tab's Setup, Annotation, Annotation Review, RT align, Deposit Review and Deposit. Annotation Review counts once it is `reviewed`. A deposit made without a preview finishes Deposit Review too. With several standards runs for one project, a stage counts once it is finished on all of them.

**Targeted › Review** turns from `not-ready` to `ready-for-review` once Untargeted and Targeted Status are both `done` (or one is `done` and the other `none to do`): every step of both polarities and of every ticked atlas, Google Drive uploads included. Custom and Standards are not waited for. Then set it to `reviewed` or `changes-requested` yourself, and write what needs changing in the **Changes Requested** column of the Targeted rows.

**Sent to User** (`no` / `yes` / `na`): set it to `yes` when that section's results have gone to the user. Until then the sync keeps it at `na` while the section's Status is `none to do`, and at `no` otherwise.

### Who owns which column

| Owner | Columns | What the sync does |
|---|---|---|
| **M** (machine) | Step columns, Projects Untargeted and Targeted Status, every Detail, links, Analyst, Updated, Standards Project and Annotation version | Rewrites them. Edits are overwritten at the next sync of that row (Projects: at every sync) |
| **H** (human) | Projects: Notes, Pending tasks. Targeted/Custom: Changes Requested. Standards: Reviewer Notes, Other Notes | Never touches them |
| **H\*** (human, with one automatic change) | See below | Writes them only at the moment listed |

| H\* column | Automatic change |
|---|---|
| Projects **Owner**, **Acquired**, **Proposal**, **PI**, **Chrom** | Filled in from the project name when the row is created (PI is the third field, after the owner) |
| Projects **Priority** (`high` / `medium` / `low` / `na`) | Starts as `na`. Set it from the Jira ticket |
| Projects **Ticket No.** | A ticket number you type (`374` or `USA-374`) becomes a link to the issue at the next sync. Anything else is left as typed |
| Projects **Targeted › Review** | `not-ready` → `ready-for-review` (above) |
| Projects **Custom › Status**, **Standards › Status** | Start as `not yet determined`. Replaced by the rollup once the project has rows on that tab (above) |
| Projects **Sent to User** (every section) | `na` while the section's Status is `none to do`, otherwise `no`, until you set `yes` |
| Untargeted **in_user_folder** (`yes` / `no` / `na`) | Starts as `na`; becomes `no` when Upload turns `done`. Set `yes` on both polarity rows after moving the zip to the user's folder |
| Standards **Annotation Review** | `not-ready` → `ready-for-review` when an annotation run is frozen |
| Targeted/Custom **Type** (`standard` / `custom`) | Set when the row is created. Changing it moves the row (see [Custom analyses](#custom-analyses)) |
| Targeted/Custom **Rollup** (checkbox) | Ticked on the newest RTA/TGA of each analysis (see [Which rows count](#which-rows-count-toward-the-rollup)) |
| Untargeted/Targeted/Custom/Standards **Jira** | A formula that looks the row's Project up in the Projects tab and shows its ticket as a link. You can type over it |

You can reorder columns, hide them or add your own: the sync finds columns by their header text. Do not rename the headers. On the Projects tab, Status, Detail and Sent to User are told apart by the section name above them, so keep them inside their section.

---

## What each workflow records

### Targeted (`metatlas2.sh run` / `submit` and the curation notebooks)

| Column | Recorded by | Notes |
|---|---|---|
| Setup | Project setup | `failed` also when the config or paths are invalid |
| RT align | RT alignment | `na` with `--skip-rt-align`. The detail says when an existing alignment was reused |
| Auto-ID | Auto identification, per analysis | `failed` if the analysis has no RT-aligned atlas |
| Curation | The GUI cell | `in-progress` while the GUI is open; `done` after **Save & exit**; `failed` if curation data could not be saved (`DB_ERR`). `na` with `--skip-curation` |
| Summary | The Summary cell | |
| Upload | The Summary cell's Google Drive upload | `na` when `upload_to_gdrive` is off. The hover note holds the Jira release text, and **Results link** the Drive folder |

### Untargeted (`metatlas2.sh untargeted run`)

The two **Untargeted** rows (NEG and POS) are created when Step 1 discovers the project. After that, every LIMS status change becomes an event:

| Column | `in-progress` | `done` / `failed` / `na` |
|---|---|---|
| MZmine | MZmine queued (LIMS `04 running`) | LIMS `07 complete` (feature counts in the note), `09 error`, `12 not relevant` |
| FBMN | FBMN submitted (**FBMN link**: the GNPS2 task) | LIMS `07 complete`, `09 error`, `12 not relevant` |
| EB | Everything Bagel submitted (**EB link**) | GNPS2 DONE or FAILED, polled by Step 5 (`EB_Status`). `na` if EB submission is off |
| GNPS2 download | — | Network and library results downloaded, or the download failed |
| Upload | — | Zip on Google Drive (**Gdrive link**). `na` when the project has too few features or upload is off. One zip holds both polarities, so both rows show it |

A polarity that is `12 not relevant` for MZmine is also `na` for FBMN, EB and GNPS2 download.

### Standards annotation

| Column | Recorded by |
|---|---|
| Project | The `project_name` values of the input CSV (comma-separated if there are several), recorded at setup. Jira is looked up with it, and each listed project shows the run in its Projects **Standards** section (getting a Projects row if it has none) |
| Setup | `metatlas2.sh standards-annotation`. The note lists extraction groups that failed; `failed` if no group produced data |
| Annotation | `in-progress` when the GUI opens a draft run; `done` when the summary freezes it (with the Drive link) |
| Annotation Review (H\*) | Set to `ready-for-review` when Annotation turns done |
| RT align | The reverse RT alignment cell |
| Deposit Review | The deposit cell with `DRY_RUN = True` (a deposit preview) |
| Deposit | The deposit cell with `DRY_RUN = False`. The note lists the compounds, atlas and MS/MS stage outcomes |
| Annotation version | `N-M`: annotation run N and alignment run M of the latest step. Just `N` until that annotation run is aligned |

---

## Custom analyses

A custom analysis is a targeted RTA/TGA run done for a special request. Its rows go to the **Custom** tab instead of Targeted, and the Projects tab rolls it up separately in its **Custom** section.

Mark a run as custom in either place (either is enough):

- `custom_analysis: true` in the `GENERAL` section of the analysis config;
- `--custom_analysis` on `metatlas2.sh run` or `submit`.

The value is saved with the RTA/TGA, so curation and summary events from its notebooks go to the Custom tab without any flag.

**Forgot the flag?** Change the row's **Type** to `custom` (or back to `standard`). At the next sync the row moves to the other tab with its values and notes. Later events for that analysis follow it. From the terminal:

```bash
# A whole RTA/TGA run
metatlas2.sh progress set-type custom --project PROJECT --rta 0 --tga 2
# A single analysis
metatlas2.sh progress set-type custom --project PROJECT --rta 0 --tga 2 --polarity NEG --atlas EMA
```

### Which rows count toward the rollup

An *analysis* is project × polarity × atlas. Within each tab, the **Rollup** box decides which of its RTA/TGA rows count:

- When a newer RTA/TGA of an analysis appears, its row is ticked and the older rows of that analysis are unticked.
- When a row moves to the other tab and leaves no ticked row behind, the newest remaining row is ticked. For example, if you move TGA2 to Custom, TGA1 is ticked again on Targeted.
- Otherwise your ticks stay as you set them.
- An analysis with no ticked row is left out of the rollup.

---

## Commands

All `progress` commands are NERSC only.

| Command | What it does |
|---|---|
| `metatlas2.sh progress sync` | Fold new events and update the sheet. Run by scron every 15 minutes |
| `metatlas2.sh progress sync --dry-run` | Print what would change; write nothing |
| `metatlas2.sh progress sync --all` | Rewrite every tracked row, including rows people deleted (for example, after creating a fresh sheet) |
| `metatlas2.sh progress setup-sheet [--spreadsheet-id ID]` | Create or repair the tabs: headers, dropdowns, colours, protected header rows, per-owner filter views. Safe to rerun |
| `metatlas2.sh progress set-type {custom\|standard} ...` | Move a targeted run or analysis between Targeted and Custom |
| `metatlas2.sh progress show UNIT` | Print the latest status of each step of a project or standards run, including events not synced yet |

### Environment variables

| Variable | Effect |
|---|---|
| `METATLAS2_PROGRESS=off` | Record nothing (for example, for test runs on production data) |
| `METATLAS2_PROGRESS_DIR=DIR` | Write events and sync state to `DIR` instead of `$METATLAS_DATA_DIR/progress` (trials). Also turns recording on in portable mode |
| `METATLAS2_PROGRESS_SHEET_ID=ID` | Sync to another spreadsheet, for example a copy for a trial |

Off NERSC (Docker, Apptainer, the sandbox) nothing is recorded unless `METATLAS2_PROGRESS_DIR` is set.

---

## How it works

```
workflow code ──record()──▶ $METATLAS_DATA_DIR/progress/events/YYYY/MM/*.json   (one file per event)
                                          │
scron, every 15 min: metatlas2.sh progress sync
                                          ├─ folds new events into progress/state.json
                                          ▼
                     "Metabolomics_Tracking" sheet: Projects · Untargeted · Targeted · Custom · Standards
```

- Recording an event only writes a small JSON file. It never fails or slows a workflow: if the folder can't be written, the workflow logs one warning and carries on.
- The event folder belongs to group `metatlas` (setgid, mode 2775), so every analyst can write to it.
- The sync is the only process that writes to the sheet. It takes a lock (`progress/sync.lock`), so overlapping scron runs skip instead of colliding.
- The sync updates only the rows touched by events since its last run. It saves its place only after the sheet write succeeds, so a failed run is retried in full.
- A row is created only after its unit's first event: untargeted discovery, targeted setup or standards setup. Projects that were already under way at go-live therefore don't show up as half-filled rows.

Code: `metatlas2/progress/` (`events.py` records, `state.py` folds, `sheet.py` writes the sheet, `run_progress.py` is the CLI).

---

## Setup (administrators)

The production sheet is already set up. To start over with a new one:

1. Create a blank Google Sheet. Share it as **Editor** with the metatlas service account (the one the centralized atlas sheet uses). Running `progress setup-sheet` without access prints the service account's address.
2. Put the spreadsheet ID in `SPREADSHEET_ID` in `metatlas2/progress/config.py`.
3. Build the tabs:

   ```bash
   metatlas2.sh progress setup-sheet
   ```

4. Fill it with everything recorded so far: `metatlas2.sh progress sync --all`.
5. Add the sync to the `msdata` scrontab:

   ```bash
   #SCRON -A m2650 -q cron -t 00:10:00 --job-name metatlas2_progress_sync
   #SCRON -o /global/cfs/cdirs/m2650/untargeted_logs/progress_sync_scron.out
   */15 * * * * METATLAS_DATA_DIR=/global/cfs/cdirs/metatlas /path/to/metatlas2/scripts/metatlas2.sh --dev progress sync
   ```

To trial changes, point a run at a scratch event folder and a copy of the sheet:

```bash
export METATLAS2_PROGRESS_DIR=$SCRATCH/progress_trial
export METATLAS2_PROGRESS_SHEET_ID=<id of the copy>
metatlas2.sh progress setup-sheet
# ... run some workflows ...
metatlas2.sh progress sync --dry-run
metatlas2.sh progress sync
```

---

## Troubleshooting

| Symptom | Check |
|---|---|
| A project never appears | Was it started after go-live? Projects only appear after their first event: untargeted discovery, targeted setup, or the setup of a standards run that lists the project. Run `metatlas2.sh progress show PROJECT` to see what it has recorded |
| A step stays `in-progress` | The job may have been killed before it could record its outcome (for example, the notebook kernel was stopped). Rerun the step. A hand edit of a step cell lasts only until that row's next event, because step columns belong to the sync |
| The sheet stopped updating | Read the scron output file. A sync that is already running makes the next one skip; a sheet error leaves the events in place for the next run |
| A row I deleted came back | That analysis had new activity, such as a rerun summary |
| "No tracking spreadsheet configured" | Set `SPREADSHEET_ID` in `metatlas2/progress/config.py` or `METATLAS2_PROGRESS_SHEET_ID` |

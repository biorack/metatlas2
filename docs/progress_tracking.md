# Progress Tracking ("Metabolomics_Tracking" sheet)

**Sheet:** [Metabolomics_Tracking](https://docs.google.com/spreadsheets/d/1cREKk1Z53ovr1Xa0tkmv_ecnT0vgTJ9HAlo1GQc30bE)

The targeted, untargeted, custom analysis, and new reference standards annotation workflows record their progress as they run. Every 15 minutes a sync job writes that progress to the "Metabolomics_Tracking" Google Sheet, so anyone can see where each project stands.

- [Part 1: Reading the sheet](#part-1-reading-the-sheet) is for supervisors and anyone who reviews or reports on projects.
- [Part 2: How the tracker works](#part-2-how-the-tracker-works) is for developers and analysts who run the workflows.

---

# Part 1: Reading the sheet

## Tabs

| Tab | One row per | Use it to |
|---|---|---|
| **Projects** | Project (one chromatography run) | See every project at a glance and record decisions, reviews, and deliveries |
| **Untargeted** | Project × polarity | Follow MZmine, FBMN, Everything Bagel, GNPS2 download, and upload |
| **Targeted** | Project × RTA × TGA × polarity × atlas | Follow setup, RT alignment, auto-ID, curation, summary, and upload |
| **Custom** | Same as Targeted, for custom analyses | Same as Targeted |
| **Standards** | Standards annotation run | Follow setup, annotation, review, RT alignment, and deposit |

New rows appear at the top. You can delete rows you don't need; a deleted row only comes back if that analysis has new activity.

## Status values

Each step cell on the Untargeted, Targeted, Custom, and Standards tabs shows one of these:

| Value | Meaning |
|---|---|
| `not-started` | Nothing has happened for this step yet |
| `in-progress` | The step has started and not finished |
| `done` | Finished successfully |
| `failed` | Finished with an error |
| `na` | Doesn't apply (for example, a polarity with no files, or upload turned off) |

Hover over a step cell to see when it changed, who ran it, and any details, such as the error message or feature counts.

## The Projects tab

The Projects tab has two header rows: section names on top, column names underneath.

| Section | Columns |
|---|---|
| **Jira** | Ticket No., Priority |
| **Project Details** | Project, Owner, Acquired, Proposal, PI, Chrom |
| **Untargeted** | Status, Detail, Sent to User |
| **Targeted** | Status, Detail, Review, Sent to User |
| **Custom** | Status, Detail, Sent to User |
| **Standards** | Status, Detail, Sent to User |

Notes, Pending tasks, and Updated come last, outside any section.

### Jira and Project Details

- **Ticket No.**: type the Jira ticket number (for example `374`). It becomes a link to `USA-374`, and the other tabs show the same link.
- **Priority**: `high`, `medium`, `low`, or `na` (the starting value). Set it from the Jira ticket.
- **Owner, Acquired, Proposal, PI, and Chrom**: filled in from the project name when the row is created. You can correct them.

### Status

**Untargeted and Targeted** are filled in automatically from their tabs:

| Status | Meaning |
|---|---|
| `not-started` | No work has started yet |
| `in-progress` | At least one step has started |
| `done` | Every step is `done` (or `na`) |
| `failed` | At least one step failed |
| `none to do` | There's nothing to process (for example, no files in either polarity) |

**Custom and Standards** need a decision from you first, because only a person knows whether a project needs them:

| Status | Set by |
|---|---|
| `not yet determined` | Starting value |
| `none to do` | You: the project doesn't need this |
| `yes (not started)` | You: the project needs this, but work hasn't started |
| `in-progress`, `done`, or `failed` | Set automatically once the project has rows on the Custom or Standards tab |

### Detail

| Section | Example | What it shows |
|---|---|---|
| Untargeted | `NEG: 1/3 · POS: 2/2` | For each polarity, how many of MZmine, FBMN, and EB are done, out of those that apply. `error` if any failed |
| Targeted | `RTA0+TGA1 · curation · 2/4` | The runs being tracked, the first step not yet finished, and how many rows are finished |
| Custom | Same as Targeted | Same as Targeted |
| Standards | `SA1+RTA2+DEP1 · deposit · 5/6` | The annotation version (SA = annotation run, RTA = RT alignment run, DEP = deposit), the current stage, and how many of the six stages are finished |

The six standards stages are Setup, Annotation, Annotation Review, RT align, Deposit Review, and Deposit. Annotation Review counts as finished once it's set to `reviewed`.

### Review

**Targeted › Review** (`not-ready`, `ready-for-review`, `reviewed`, or `changes-requested`) starts as `not-ready` and changes to `ready-for-review` on its own once the project's untargeted and targeted work is finished (both `done`, or one `done` and the other `none to do`). Custom and Standards aren't waited for.

After reviewing, set it to:

- `reviewed`, or
- `changes-requested`, and describe the changes in the **Changes Requested** column of the matching rows on the Targeted (or Custom) tab.

### Sent to User

Each section has a **Sent to User** column (`no`, `yes`, or `na`). It shows `na` when that section's Status is `none to do` and `no` otherwise. Set it to `yes` when the results for that section have gone to the user.

## The other tabs

**Untargeted.** Step columns MZmine, FBMN, EB, GNPS2 download, and Upload, plus links to the FBMN job, the EB job, and the zip on Google Drive. **in_user_folder** (`yes`, `no`, or `na`) starts as `na` and turns `no` when the upload finishes; set it to `yes` on both polarity rows once the zip is in the user's folder.

**Targeted and Custom.** Step columns Setup, RT align, Auto-ID, Curation, Summary, and Upload, plus the Drive **Results link**. Hover over the Upload cell for the Jira release text. Two columns control the rollup:

- **Type** (`standard` or `custom`): which tab the row belongs on. Changing it moves the row to the other tab at the next sync.
- **Rollup** (checkbox): whether the row counts toward the project's Status and Detail. The newest RTA/TGA of each analysis is ticked automatically. Tick a different row if an older run is the one that matters.

**Standards.** Step columns Setup, Annotation, RT align, Deposit Review, and Deposit, plus the run's projects, annotation version (for example `1-2-1`: annotation run 1, RT alignment run 2, and deposit 1), and Drive link. **Annotation Review** (`not-ready`, `ready-for-review`, `reviewed`, or `changes-requested`) starts as `not-ready` and changes to `ready-for-review` when an annotation run is finished; set it to `reviewed` or `changes-requested`, and use **Reviewer Notes** for comments.

## What you can edit

| Columns | What happens to your edits |
|---|---|
| Notes, Pending tasks, Changes Requested, Reviewer Notes, Other Notes, and any columns you add | Never touched by the sync |
| Ticket No., Priority, Project Details, Review, Custom and Standards Status, Sent to User, in_user_folder, Annotation Review, Type, and Rollup | Kept. The sync only changes them at the moments described above |
| Step columns, Untargeted and Targeted Status, every Detail, links, Analyst, and Updated | Overwritten by the sync. Don't edit these |

You can reorder, hide, or add columns. Don't rename the column or section headers: the sync finds columns by their names. Keep Status, Detail, and Sent to User under their own section, since that's how the sync tells them apart.

---

# Part 2: How the tracker works

```
workflow code ──record()──▶ $METATLAS_DATA_DIR/progress/events/YYYY/MM/*.json   (one file per event)
                                          │
scron, every 15 min: metatlas2.sh progress sync
                                          ├─ folds new events into progress/state.json
                                          ▼
                     "Metabolomics_Tracking" sheet: Projects · Untargeted · Targeted · Custom · Standards
```

- Each workflow step writes a small JSON event file. No action is needed from the analyst, and recording never stops or slows a run: if the file can't be written, the workflow logs a warning and carries on.
- The sync job is the only thing that writes to the sheet. It updates just the rows with new events, then saves its place. If a sync fails, the next one retries the same events.
- A row is created only when its first event arrives: untargeted discovery, targeted setup, or standards setup.
- Recording works on NERSC only.

Code lives in `metatlas2/progress/`: `events.py` records events, `state.py` folds them, `sheet.py` writes the sheet, and `run_progress.py` is the command line.

## What each workflow records

### Targeted (`metatlas2.sh run` / `submit` and the curation notebooks)

| Column | Recorded by | Notes |
|---|---|---|
| Setup | Project setup | Also `failed` when the config or paths are invalid |
| RT align | RT alignment | `na` with `--skip-rt-align` |
| Auto-ID | Auto identification, per analysis | |
| Curation | The GUI cell | `in-progress` while the GUI is open, `done` after **Save & exit**. `na` with `--skip-curation` |
| Summary | The summary cell | |
| Upload | The summary cell's Google Drive upload | `na` when `upload_to_gdrive` is off |

### Untargeted (`metatlas2.sh untargeted run`)

The NEG and POS rows are created when Step 1 discovers the project. After that, every status change is recorded:

| Column | `in-progress` | `done` / `failed` / `na` |
|---|---|---|
| MZmine | Job queued | LIMS `07 complete`, `09 error`, or `12 not relevant` |
| FBMN | GNPS2 job submitted | LIMS `07 complete`, `09 error`, or `12 not relevant` |
| EB | Everything Bagel submitted | GNPS2 DONE or FAILED, checked by the `EB_Status` step. `na` if EB submission is off |
| GNPS2 download | | Results downloaded, or the download failed |
| Upload | | Zip on Google Drive. `na` when the project has too few features or upload is off |

### Standards annotation (`metatlas2.sh standards-annotation` and its notebooks)

| Column | Recorded by |
|---|---|
| Project | The `project_name` values of the input CSV, at setup. Each listed project gets a Projects row |
| Setup | `metatlas2.sh standards-annotation`. `failed` if no extraction group produced data |
| Annotation | `in-progress` when the GUI opens a draft run; `done` when the summary freezes it |
| RT align | The reverse RT alignment cell |
| Deposit Review | The deposit cell with `DRY_RUN = True` |
| Deposit | The deposit cell with `DRY_RUN = False` |
| Annotation version | `N-M-K`: annotation run N, alignment run M, and deposit K, matching the output folders `annotation_run_N/rt_alignment_M/deposit_K`. Just `N-M` before a deposit preview, and `N` before alignment |

## Custom analyses

A custom analysis is a targeted RTA/TGA run for a special request. Its rows go to the Custom tab instead of Targeted. Mark a run as custom in either of these ways:

- `custom_analysis: true` in the `GENERAL` section of the analysis config;
- `--custom_analysis` on `metatlas2.sh run` or `submit`.

The setting is saved with the RTA/TGA, so the curation and summary notebooks record to the Custom tab automatically.

If you forgot to mark it, change the row's **Type** in the sheet, or use the terminal:

```bash
# A whole RTA/TGA run
metatlas2.sh progress set-type custom --project PROJECT --rta 0 --tga 2
# One analysis
metatlas2.sh progress set-type custom --project PROJECT --rta 0 --tga 2 --polarity NEG --atlas EMA
```

## Commands

| Command | What it does |
|---|---|
| `metatlas2.sh progress sync` | Fold new events and update the sheet (scron runs this every 15 minutes) |
| `metatlas2.sh progress sync --dry-run` | Show what would change without writing anything |
| `metatlas2.sh progress sync --all` | Rewrite every tracked row, including deleted ones |
| `metatlas2.sh progress setup-sheet` | Create or repair the tabs, headers, dropdowns, colours, and filter views. Safe to rerun |
| `metatlas2.sh progress set-type {custom\|standard} ...` | Move a targeted run between the Targeted and Custom tabs |
| `metatlas2.sh progress show UNIT` | Print the latest status of each step for a project or standards run, including events not synced yet |

## Environment variables

| Variable | Effect |
|---|---|
| `METATLAS2_PROGRESS=off` | Record nothing (for example, for test runs on production data) |
| `METATLAS2_PROGRESS_DIR=DIR` | Write events and sync state to `DIR` instead of `$METATLAS_DATA_DIR/progress` |
| `METATLAS2_PROGRESS_SHEET_ID=ID` | Sync to a different spreadsheet, such as a test copy |

## Setting up a new sheet

1. Create a blank Google Sheet and share it as **Editor** with the metatlas service account. Running `progress setup-sheet` without access prints the account's address.
2. Put the spreadsheet ID in `SPREADSHEET_ID` in `metatlas2/progress/config.py`.
3. Build the tabs and fill them: `metatlas2.sh progress setup-sheet`, then `metatlas2.sh progress sync --all`.
4. The sync runs every 15 minutes as `msdata` (job `status_tracker` in [`scripts/deploy/msdata.scrontab`](../scripts/deploy/msdata.scrontab)), from the production clone and the `latest` image like the other jobs. A change to the sync reaches it after merging to `main`:

   ```bash
   */15 * * * * METATLAS_DATA_DIR=/global/cfs/cdirs/metatlas /global/common/software/m2650/metatlas2/scripts/metatlas2.sh progress sync
   ```

   The hourly health check emails if `progress_sync_scron.out` hasn't been written for an hour ([raw_data_ingest.md](raw_data_ingest.md#health-check)).

To try out changes without touching the real sheet, point `METATLAS2_PROGRESS_DIR` at a scratch folder and `METATLAS2_PROGRESS_SHEET_ID` at a copy of the sheet.

## Troubleshooting

| Problem | What to check |
|---|---|
| A project doesn't appear | Rows appear only after the project's first event (untargeted discovery, targeted setup, or a standards run that lists it). Run `metatlas2.sh progress show PROJECT` to see what was recorded |
| A step is stuck on `in-progress` | The job was probably stopped before it finished (for example, the notebook kernel was shut down). Rerun the step |
| The sheet stopped updating | Read `/global/cfs/cdirs/m2650/untargeted_logs/progress_sync_scron.out`. Events wait safely until the next successful sync |
| A deleted row came back | That analysis had new activity, such as a rerun summary |
| The sync reports missing columns | A header was renamed or deleted. Restore the name; `metatlas2.sh progress setup-sheet` adds a deleted column back at the end |

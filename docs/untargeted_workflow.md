# Untargeted Workflow

The untargeted pipeline turns new LC-MS/MS projects into feature tables, molecular networks and a zip archive on Google Drive, without any per-project input:

1. Find new projects in `raw_data`.
2. Run MZmine feature finding on Slurm.
3. Run Feature-Based Molecular Networking (FBMN) and Everything Bagel on GNPS2, and follow both to completion.
4. Download the results.
5. Zip and upload.

Project state lives in the LIMS list `untargeted_tasks`; outputs go to `/global/cfs/cdirs/metatlas/projects/untargeted_tasks/`.

---

## Running it

```bash
# Normal run (all steps)
metatlas2.sh untargeted run

# Read-only rehearsal: reads LIMS/GNPS2/disk, changes nothing
metatlas2.sh untargeted run --dry_run --log_to_stdout

# Re-run specific projects (bypasses status filters)
metatlas2.sh untargeted run --direct_input PROJ_A,PROJ_B --skip_steps Sync

# Preview what Step 1 builds for a project, even one already tracked (read-only)
metatlas2.sh untargeted run --dry_run --log_to_stdout --direct_input PROJ_A --force_reprocess --skip_steps MZmine_Status,MZmine_Submit,FBMN_Status,EB_Status,FBMN_Submit,FBMN_Download,Zip_and_Upload

# Project status table (used by the weekly email)
metatlas2.sh untargeted status --print_recent 50

# Mirror raw mzML files to GNPS2 by hand
metatlas2.sh untargeted mirror-raw --direct_input PROJ_A --mode soft     # or --mode hard

# Write the default config to edit
metatlas2.sh untargeted write-config my_untargeted.yaml
```

`metatlas2.sh untargeted …` runs `python -m metatlas2.untargeted.run_untargeted_pipeline …` in the metatlas2 container; from the repo venv, run that module directly. Off NERSC (Docker or Apptainer), `--config FILE` and `write-config FILE` take a file name in `$METATLAS_DATA_DIR/configs/` rather than a path (see [portable_mode.md](portable_mode.md#config-files-are-passed-by-name)). When there is no queue file and `sbatch` is on `PATH`, MZmine jobs are submitted directly.

Steps 3 and 6 never resubmit a polarity that is `04 running`, unless you pass `--direct_input` together with `--overwrite_mzmine`. Without `--dry_run`, `--force_reprocess` deletes the project's task directories and inserts a second `untargeted_tasks` row for it.

### Scheduling

`msdata` runs `metatlas2.sh untargeted run --config /global/common/software/m2650/metatlas2/configs/untargeted/untargeted_pipeline.yaml` at :45 every 2 hours (job `run_untargeted_pipeline` in [`scripts/deploy/msdata.scrontab`](../scripts/deploy/msdata.scrontab); see [raw_data_ingest.md](raw_data_ingest.md#scheduled-jobs)). The pipeline logs to `PATHS.log_file` (`/global/cfs/cdirs/m2650/untargeted_logs/untargeted_pipeline.log`); each run starts with `Successfully started run_untargeted_pipeline.py` and ends with `Successfully completed …`, which the health check and the warnings email rely on. The scron `-o` file only gets wrapper output and `sbatch` submissions.

The email reports are in `scripts/untargeted/`:

| Script | Schedule | What it does |
|---|---|---|
| `email_untargeted_pipeline_errors-warnings.sh <runs>` | daily, `5` | Mails WARNING/ERROR/CRITICAL/Traceback lines from the last N runs |
| `email_untargeted_project_report.sh <days> <jgi\|eb>` | weekly, `7 jgi` and `7 eb` (via `scripts/ingest/weekly_reports.sh`) | Mails counts of errored / running / completed-and-uploaded projects |

Recipients are read from `/global/cfs/cdirs/metatlas/raw_data/email_untargeted_*`. Set `UNTARGETED_REPORT_SENDER` to give mailx a reply-to address.

---

## The eight steps

Each run executes all steps in order (minus `--skip_steps`). A project normally needs about three runs to finish, because the steps only *submit* work and the next run picks up the result. A step that raises an exception is logged with its traceback and the remaining steps still run; the run then exits non-zero.

| # | `--skip_steps` name | What happens |
|---|---|---|
| 1 | `Sync` | Find new projects in `raw_data`, write MZmine inputs, insert rows into `untargeted_tasks` |
| 2 | `MZmine_Status` | Finished MZmine jobs become `07 complete`, with feature, control and MS/MS counts and background-filtered tables. Dead jobs become `09 error` |
| 3 | `MZmine_Submit` | Queue MZmine sbatch jobs (new projects; errored jobs with retries left) |
| 4 | `FBMN_Status` | Poll GNPS2 task status pages |
| 5 | `EB_Status` | Poll Everything Bagel tasks that have no final status yet. DONE or FAILED is written to `_gnps2-eb-status.txt` and the [progress tracker](progress_tracking.md), not to LIMS |
| 6 | `FBMN_Submit` | Mirror MZmine results and raw mzML to GNPS2 over SFTP, strip the calibrant from the MGF, submit FBMN and Everything Bagel |
| 7 | `FBMN_Download` | Download the network `.graphml`, library hits `.tsv` and the GNPS2 link |
| 8 | `Zip_and_Upload` | Zip both polarities flat with the GNPS2 guide, shorten file names, and upload with rclone |

Every step also records its checkpoints as progress events for the "Metabolomics_Tracking" sheet; see [progress_tracking.md](progress_tracking.md).

### Step 1: which projects are picked up

Step 1 scans `raw_data/<subdir>/<project>/*.mzML` in every subdirectory of `raw_data`, skipping projects already in `untargeted_tasks`. It reads polarity from file-name field 9, sample group from field 12, and the mzML modification time. The log shows the scan as `Scanned … untracked project(s) with … mzML file(s)`; it takes from a few seconds to about a minute, depending on file-system caching.

A project directory becomes a task when all of these hold:

- it has `POS`/`NEG` mzML files;
- it is not already in `untargeted_tasks`;
- its newest mzML file is more than 3 hours old;
- in `converted_subdirs` (default `jgi` and `egsb`), every `.raw` has its `.h5` or `.failed`, so conversion is finished. The log lists projects still waiting under `Skipping projects whose raw file conversion is not finished`;
- at least one file name contains `MS2`/`MSMS` but not `_MS1_`;
- there is no opt-out file (`NO_UNTARGETED.TXT` or `nountargeted.txt`, any case) in the directory.

Configuration (`PROJECT_SELECTION`):

| Key | Default | Meaning |
|---|---|---|
| `discovery_source` | `disk` | `disk` scans `raw_data`. `lims` reads the LIMS `lcmsrun_plus` view instead, which the nightly LIMS file sync fills, so it finds projects up to a day later (`--discovery_source lims` for one run) |
| `converted_subdirs` | `[jgi, egsb]` | Subdirectories where every `.raw` must be converted before a project is picked up |
| `min_file_age_hours` | `3` | Minimum age of the newest mzML |

The MZmine file list per polarity excludes:

- `QC`, `InjBl` and `ISTD` sample groups (field 12);
- names containing `Blank`, unless `skip_blank_filter` is set.

The MZmine template is chosen from the instrument field (field 6):

| Instrument field contains | Template |
|---|---|
| `iqx`, `idx`, or no match | `IQX-mzmine-3.7.2-batchparams.xml` (LIMS row 5) |
| `exp`, `exploris`, `qe` | `mzmine-3.7.2-batchparams.xml` (LIMS row 2) |

Use `--custom_mzmine_batch_params` (or `MZMINE.custom_batch_params`) to set one template for all projects.

### Step 5: Everything Bagel status

Everything Bagel (EB) is tracked by status only: its results are not downloaded, a failed task is not resubmitted, and the zip and upload depend on FBMN alone.

- Step 5 polls every polarity that has a `_gnps2-eb-task.txt` and no final `_gnps2-eb-status.txt` for that task ID.
- Task files older than `GNPS2.eb_status_max_age_days` (default 30) are not polled.
- Resubmitting EB (Step 6) deletes the old `_gnps2-eb-status.txt`, so the new task is polled.

### Status values (LIMS `untargeted_tasks`)

| Value | Meaning |
|---|---|
| `01 initiation` | MZmine inputs written, not yet submitted |
| `04 running` | MZmine queued/running, or FBMN submitted |
| `07 complete` | Outputs verified |
| `09 error` | Failed (or polarity had a pre-existing directory in Step 1) |
| `12 not relevant` | No files or not enough MS/MS for this polarity |
| `13 waiting` | FBMN waiting for MZmine |
| `08 uploaded` / `14 not uploaded` | Only in the status report (derived from the Drive listing) |

### Files per project polarity

Everything lives in `{output_dir}/{project}_{positive|negative}/`, with names prefixed `{project}_{polarity}`:

| Suffix | Written by |
|---|---|
| `_metadata.tab`, `_batch-params.xml`, `_filelist.txt`, `_mzmine-sbatch.sbatch`, `_mzmine.sh` | Step 1 |
| `_mzmine-queued.txt` | Step 3. One epoch per queueing; also counts retries |
| `_mzmine-job-id.txt` | Host wrapper after `sbatch`, as `{prefix}={jobid}` |
| `_mzmine-status.txt` | The sbatch script: `RUNNING <jobid> <epoch>`, then `DONE <epoch>` or `FAILED <rc> <epoch>` |
| `-mzmine.out/.err`, `.mgf`, `_quant.csv`, `_peak-height.csv` | MZmine |
| `_peak-height-filtered-*.csv`, `_peak-height-filtering-summary.csv` | Step 2 |
| `_gnps2-fbmn-task.txt`, `_gnps2-eb-task.txt` | Step 6 |
| `_gnps2-eb-status.txt` | Step 5: `DONE <epoch> <task_id>` or `FAILED <epoch> <task_id>` |
| `_gnps2-page-link.txt`, `_gnps2-fbmn-network.graphml`, `_gnps2-fbmn-library-results.tsv` | Step 7 |

The zip is written to `{download_dir}/{project}.zip` with Python `zipfile`. The marker files `_mzmine-queued.txt`, `_mzmine-status.txt` and `_gnps2-eb-status.txt` are not included in it.

### Known quirks

These shape existing outputs and are kept on purpose (marked `LEGACY QUIRK` in the code):

- `_metadata.tab` puts the background sample groups in constant columns named `CONTROL`, `CASE` and `ATTRIBUTE_media`, in order of first appearance, whatever they contain. It also lists QC, InjBl and ISTD files that are not in the MZmine file list.
- In the background filter:
  - "sample" columns include `row ID`, `row m/z` and `row retention time`;
  - the first feature is always kept in filtered tables;
  - empty tables drop the `row ID` header;
  - JGI projects never get empty tables written.
- The calibrant filter removes *any* MGF line containing a number within 5 ppm of 202.0777 (positive) or 202.0788 (negative), including header lines.

---

## How Slurm works from the container

`sbatch` and `squeue` don't exist inside the metatlas2 container, so the work is split between the container and the host:

1. In the container, Step 3 sets LIMS to `04 running` and appends `<sbatch>\t<job-id file>\t<prefix>` to a queue file. `metatlas2.sh` creates that file under `~/.metatlas2/untargeted_sbatch_queue/` and passes it with `--sbatch_queue_file`.
2. After the container exits, the wrapper runs `sbatch --parsable` on the host for each queued job and writes `_mzmine-job-id.txt`. It does this even if the container failed.
3. MZmine runs directly on the compute node from `/global/common/software/m2650/mzmine_parameters`, not in a container. The sbatch script records `RUNNING`/`DONE`/`FAILED` in `_mzmine-status.txt`.
4. Step 2 decides from the markers whether a `04 running` job whose outputs are missing is dead:

   | Markers | Verdict |
   |---|---|
   | Status file ends in `FAILED` or `DONE` | Dead |
   | `RUNNING` for longer than the sbatch time limit plus `status_grace_hours` | Dead (killed) |
   | Queued, but no job-id file after `status_grace_hours` | Dead (`sbatch` never ran) |
   | Job-id file but no `RUNNING` after `max_pending_hours` | Dead |
   | Job-id file only (no queue or status marker) | Dead once the file is older than `max_pending_hours` |

5. When Step 3 is automatic (no `--direct_input`), it resubmits `09 error` jobs after `retry_time` (6 h), up to `max_retries` times, for jobs that have a `_mzmine-queued.txt` marker. Other errored projects need `--direct_input`.

---

## Configuration

All defaults are built into `metatlas2/untargeted/config.py`. `configs/untargeted/untargeted_pipeline.yaml` is an annotated copy of them (a unit test keeps the two identical). Pass `--config FILE` with any subset of these sections:

| Section | Notable keys |
|---|---|
| `PATHS` | `raw_data_dir`, `output_dir`, `download_dir`, `log_file`, `raw_data_subdir`, `fallback_raw_data_subdirs`, `group` |
| `LIMS` | `server`, `container`, `api_key_file`, `tasks_table`, `files_table` |
| `PROJECT_SELECTION` | `discovery_source`, `converted_subdirs`, `min_file_age_hours`, `validate_names`, `skip_blank_filter`, `background_designator` |
| `MZMINE` | `executable`, `batch_file_dir`, `template_rules`, `custom_batch_params`, `slurm.*`, `auto_resubmit_errors`, `max_retries`, `status_grace_hours`, `max_pending_hours` |
| `FILTERING` | `background_ratio`, `zero_value`, HILIC/C18 solvent front/end |
| `GNPS2` | `username`, `credentials_file`, SFTP host/port, mirroring and Everything Bagel switches, `eb_status_max_age_days`, `calibrant_mz`, `fbmn_params`, `everything_bagel_params` |
| `GDRIVE` | `upload`, `remote`, `add_documentation`, `doc_name`, `abridged_filenames`, `min_features` |

CLI flags override the config; `metatlas2.sh untargeted run --help` lists them.

Credentials are read from:

| Credential | Location |
|---|---|
| LabKey key | `/global/cfs/cdirs/metatlas/labkey_user.txt` |
| GNPS2 password | `/global/cfs/cdirs/metatlas/gnps2/gnps2_bpbowen.txt` |
| Google Drive remote | The rclone config of the user running the pipeline |

### Dry runs

`--dry_run` is strictly read-only. It reads LIMS, the filesystem and the GNPS2 status pages. It does **not**:

- write to LIMS or record progress events;
- queue or submit Slurm jobs;
- mirror files to or submit jobs on GNPS2;
- modify MGF files;
- download, zip or upload anything;
- create project directories.

Everything it would have done is logged with a `[dry-run]` prefix, so it is safe to point at production paths.

---

## Code map

| Module | Role |
|---|---|
| `untargeted/run_untargeted_pipeline.py` | CLI (`run`, `status`, `mirror-raw`, `write-config`) |
| `untargeted/config.py` | Defaults, YAML loading, CLI overrides |
| `untargeted/context.py` | `RunContext`: config, LIMS backend, flags, clock |
| `untargeted/status.py` | `TaskStatus`, `PolarityTask` (file layout), LIMS dataframe filters |
| `untargeted/lims.py` | `LimsClient` (lazy LabKey) and `InMemoryLims` (tests) |
| `untargeted/project_setup.py` | Step 1 (`scan_project_mzmls` is the disk scan) |
| `untargeted/mzmine.py` | Templates, sbatch, job markers, Steps 2–3 |
| `untargeted/feature_filtering.py` | Counts and background-filtered peak-height tables |
| `untargeted/gnps2.py` | `Gnps2Client` (HTTP + SFTP), FBMN/EB parameters, MGF helpers |
| `untargeted/fbmn.py` | Steps 4–7 |
| `untargeted/packaging.py` | Step 8 |
| `untargeted/pipeline.py` | Step orchestration and log markers |
| `untargeted/status_report.py` | Status table for `status` and the email scripts |

Shared metatlas2 code it uses: `file_and_project_format` (`get_name_field`, `validate_file_name_minimal`, `parent_dir_num_fields`), `gdrive_upload` (`_rclone_copy`, `rclone_list`, `rclone_run`) and `logging_config`.

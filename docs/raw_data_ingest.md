# Raw Data Ingest

How an instrument `.raw` file becomes data that the pipelines use, and the scheduled jobs that run it.

1. **Instrument PC → JGI storage.** `sync_data.ps1` (infrastructure_automation repo) robocopies each instrument's data to `\\storage.jgi.lbl.gov\metabolomics\<dept>`.
2. **JGI storage → NERSC.** Every 5 minutes, `metabo-dtn` pushes new files to the rsync daemon on dtn04, which writes them to `/global/cfs/cdirs/metatlas/raw_data/<vol>/<project>/` ([Data transfer](#data-transfer)).
3. **Conversion.** Every 5 minutes, each new `.raw` is converted to `.mzML` and `.h5` next to it ([File conversion](#file-conversion)).
4. **Untargeted.** Every 2 hours, the untargeted pipeline starts projects whose files are all converted ([untargeted_workflow.md](untargeted_workflow.md#step-1-which-projects-are-picked-up)).
5. **LIMS.** Nightly, every raw, mzML and h5 file is recorded in the LIMS file tables ([LIMS file sync](#lims-file-sync)).
6. **Archive.** Hourly, new `.raw` files are archived to S3 Glacier ([S3 archive](#s3-archive)).

---

## Scheduled jobs

msdata's Perlmutter jobs are defined in [`scripts/deploy/msdata.scrontab`](../scripts/deploy/msdata.scrontab) and run from the production clone ([Production deployment](#production-deployment)). The cron QOS allows at most 2 CPUs (4 GB) and 24 h per job. Times are UTC, which is Pacific + 8 h in winter (Sat 20:00 is Sat 12:00 PST).

| Job | When | What | Log (under `/global/cfs/cdirs/m2650/`) |
|---|---|---|---|
| `update_prod` | every 10 min | Deploy `main` to the production clone | `deploy_logs/update_prod.log` |
| `ingest_health` | hourly at :50 | [Health check](#health-check) | `ingest_health/health_check.log` |
| `jgi_converter`, `egsb_converter` | every 5 min | [File conversion](#file-conversion) | `file_converter_logs/<subdir>.log` |
| `run_untargeted_pipeline` | :45 every 2 h | [Untargeted pipeline](untargeted_workflow.md) | `untargeted_logs/untargeted_pipeline.log` |
| `status_tracker` | every 15 min | [Progress sheet sync](progress_tracking.md) | `untargeted_logs/progress_sync_scron.out` |
| `untargeted_lims_update` | 01:30 | [LIMS file sync](#lims-file-sync) | `untargeted_logs/lims_update.log` |
| `jgi_raw_data_to_s3_glacier`, `egsb_…` | hourly at :15, :05 | [S3 archive](#s3-archive) of recently changed projects | `aws_s3_sync_log/<subdir>.log` |
| `raw_data_to_s3_glacier_full` | Sat 20:00 | S3 archive of every project | `aws_s3_sync_log/<subdir>.log` |
| `weekly_reports` | Tue 15:00 | [Report emails](#reports-and-log-rotation) | `ingest_health/weekly_reports.log` |
| `untargeted_warnings-errors_email_report` | daily 15:00 | Untargeted warnings and errors email | `untargeted_logs/email_untargeted_warnings-errors_email_report.log` |
| `rotate_logs` | 02:48 | [Log rotation](#reports-and-log-rotation) | `ingest_health/logrotate.log` |
| `meta_atlas_db_backup` | Fri 00:00 | [meta_atlas MySQL backup](#meta_atlas-mysql-backup) | `/global/cfs/cdirs/metatlas/mysql_backups/mysql_backup.log` |
| `shifter_pull_metatlas` | 04:00 | Pull the metatlas (v1) image `doejgi/metatlas_shifter:latest` | `jupyter_logs/shifter_pull_perlmutter.log` |

Each job's scron `-o` file (listed in `msdata.scrontab`) gets only wrapper output and Slurm messages such as time-limit kills; the detailed logs are the ones above.

Two other hosts have crontabs, also kept in `scripts/deploy/`:

| Host (account) | Crontab | Jobs |
|---|---|---|
| `metabo-dtn.jgi.lbl.gov` (`svc-metabolomics@lbl.gov`) | [`metabo-dtn.crontab`](../scripts/deploy/metabo-dtn.crontab) | `git pull` of `~/metatlas2` (follows `main`), the transfer for `jgi` and `egsb` every 5 min, nightly logrotate |
| `dtn04.nersc.gov` (`msdata`) | [`dtn04.crontab`](../scripts/deploy/dtn04.crontab) | Start the rsync daemon if it isn't running |

---

## Production deployment

Scheduled jobs and analysts' `PATH` use the production clone `/global/common/software/m2650/metatlas2`. It is owned by `msdata`, group `metatlas`, and always matches `main`. Don't edit it in place; merge to `main` instead.

- `scripts/metatlas2.sh`, the converter orchestrator, the shell scripts and the untargeted config are read from the clone.
- The Python that `metatlas2.sh` runs comes from the image `ghcr.io/biorack/metatlas2:latest`. CI builds `latest` and `sha-<commit>` on every push to `main`.
- `update_prod` (every 10 minutes) keeps the two in step:
  1. `git fetch origin main`; if nothing is new, stop. The log stays empty.
  2. Pull `sha-<new commit>`; if CI hasn't built it yet, stop and retry next time.
  3. Pull `latest`, `git merge --ff-only`, and log `Deployed <sha> (<subject>); was <sha>.`

  It refuses to deploy over local edits in the clone or a `main` that isn't a fast-forward (`ERROR:` in the log).

To change a schedule, edit `scripts/deploy/msdata.scrontab` (or a host crontab), merge to `main`, wait for `update_prod.log` to show the deploy, then reinstall as the owning account:

```bash
scrontab /global/common/software/m2650/metatlas2/scripts/deploy/msdata.scrontab   # Perlmutter, msdata
crontab /global/common/software/m2650/metatlas2/scripts/deploy/dtn04.crontab      # dtn04, msdata
```

The development checkout `/global/cfs/cdirs/metatlas/tools/metatlas2` is only for `metatlas2.sh --dev` and the `metatlas2-dev` kernel; nothing scheduled runs from it.

After a deploy, check production with `scripts/deploy/check_prod.sh`; [production_checks.md](production_checks.md) has the full process.

---

## Health check

`scripts/ingest/check_ingest_health.sh` (job `ingest_health`) emails the addresses in `/global/cfs/cdirs/metatlas/raw_data/email_untargeted_errors-warnings` when:

- a job hasn't logged success within its limit:

  | Job | Evidence | Limit |
  |---|---|---|
  | transfer from `metabo-dtn` (jgi, egsb) | a successful session into that module in the dtn04 rsync daemon log, `rsyncd/logs/rsyncd.dtn04.nersc.gov.log` | 2 h |
  | `jgi_converter`, `egsb_converter` | `Successfully started file conversion` in `file_converter_logs/<subdir>.log` | 1 h |
  | LIMS file sync | `Successfully completed LIMS file sync` in `untargeted_logs/lims_update.log` | 26 h |
  | untargeted pipeline | `Successfully completed run_untargeted_pipeline.py` in `untargeted_logs/untargeted_pipeline.log` | 5 h |
  | progress sync | modification time of `untargeted_logs/progress_sync_scron.out` | 1 h |

- the newest run of the LIMS file sync or the untargeted pipeline logged an `ERROR` line (both log `Successfully completed` even after a failed step, e.g. while LabKey is down); this clears when a run is clean;
- a scron `-o` log or the rsync daemon log has a new line with `Permission denied`, `DUE TO TIME LIMIT`, `oom_kill`, `command not found` or `Disk quota exceeded` (the logs are listed in `default_scron_logs` in `metatlas2/ingest/health.py`);
- `deploy_logs/update_prod.log` has a new `ERROR:` line (any failed deploy step), or `update_prod` has waited more than 2 h for a commit's CI image (`--deploy_wait_hours`), which usually means the image build failed;
- `scrontab -l` shows a `#DISABLED` entry.

It emails when the set of problems changes, repeats every 24 h while they last (`--repeat_hours`), and sends a "recovered" email when they clear. A healthy run logs `OK: all checked jobs are running`. State is in `/global/cfs/cdirs/m2650/ingest_health/state.json`. If the check itself crashes, the wrapper emails its output.

```bash
check_ingest_health.sh --dry_run      # print the status; no email, no state change
# Test the alert email: --max_age_hours 0.01 (36 s) makes every job look stale, so expect one
# email listing all of them; mail goes only to you and production state is untouched.
# Run it again: no email (nothing changed). Run it once more without --max_age_hours: a "recovered" email.
echo you@lbl.gov > /tmp/me.txt
HEALTH_RECIPIENTS_FILE=/tmp/me.txt check_ingest_health.sh --max_age_hours 0.01 --state_dir /tmp/health_test
```

---

## Data transfer

`scripts/ingest/file_transfer_sync.sh <jgi|egsb>` runs on `metabo-dtn` every 5 minutes. It rsyncs `/net/storage.jgi.lbl.gov/vol_metabolomics/<vol>/` to the rsync daemon on `dtn04.nersc.gov:39653`, which writes into `raw_data/<vol>/` as `msdata`.

- **Sent:** in each project directory, the `*.raw` files, everything under `*/[Oo]ther/`, and the untargeted opt-out file (`NO_UNTARGETED.TXT` or `nountargeted.txt`, any case).
- **Not sent:** everything else, deeper subdirectories, `$RECYCLE.BIN/`, `filechecks/` and `Robo_copy_test/`.
- A lock per volume (`/tmp/msdata.<vol>.lockfile`) stops runs from overlapping.

| Log on metabo-dtn | Contents |
|---|---|
| `~/logs/<vol>.log` | rsync's transfer log |
| `~/logs/<vol>.error.log` | rsync output and errors, timestamped |
| `~/logs/git_pull.log` | `git pull` errors |

**Receiving end.** On dtn04, `scripts/ingest/rsyncd_start.sh` starts the daemon with `scripts/ingest/rsyncd.dtn04.nersc.gov.conf` (modules `jgi` and `egsb`, user `msdata`, port 39653). The daemon re-reads that config on every connection, so a merged change applies at once. The config's path is fixed when the daemon starts: if it moves, run `pkill -u msdata -f 'rsync --daemon'` on dtn04 and cron restarts it within 5 minutes. The daemon log is `/global/cfs/cdirs/m2650/rsyncd/logs/rsyncd.dtn04.nersc.gov.log`; each push shows up as `connect from metabo-dtn.jgi.lbl.gov`.

**Opt-out.** A project opts out of the untargeted pipeline with `NO_UNTARGETED.TXT` or `nountargeted.txt` (any case) in its directory.

---

## File conversion

```bash
metatlas2.sh convert-raw convert jgi                 # convert everything pending under raw_data/jgi
metatlas2.sh convert-raw convert egsb --dry_run      # list what would be converted
metatlas2.sh convert-raw convert-file /path/to/X.raw # one file, ignoring the scan
```

A file is converted when `raw_data/<subdir>/<project>/X.raw` exists, exactly two levels deep, with neither `X.h5` nor `X.failed` next to it. To retry a failed file, delete its `.failed`.

For each file:

1. Create `X.progress` (group `metatlas`, mode 640), the per-file log.
2. Validate the file name: at least 16 fields, polarity in field 9.
3. Run ThermoRawFileParser 1.4.2 (its own shifter image) to write `X.mzML`.
4. Write `X.h5` inside the metatlas2 image (`python -m metatlas2.ingest.h5_writer`), as `X.h5.partial` renamed when complete.
5. Delete `X.progress` on success, or rename it to `X.failed`. A missing or empty mzML also fails the file. If the h5 step fails, the mzML is moved to the same path under `conversion_failures/`.

How it runs:

- The orchestrator (`metatlas2/ingest/conversion.py`) runs on the host with `/usr/bin/python3.11` and the standard library only, because shifter can't be started from inside a container. Override the interpreter with `METATLAS2_HOST_PYTHON`.
- Files convert in parallel (`--max_workers`, default = CPUs allocated). Under scron that is 2: about 2 files per 38 s.
- A lock stops two runs on the same subdirectory from overlapping. SIGTERM (for example the scron time limit) cancels running conversions and removes their partial outputs.
- The `.h5` layout (`format_version=5`, `metatlas_version='0.7'`, plus a `writer` attribute) matches the files already in `raw_data`. The converter doesn't write `LcmsRun` records to the meta_atlas MySQL database.

The run log `/global/cfs/cdirs/m2650/file_converter_logs/<subdir>.log` has a scan summary per project, one line per file with stage timings and h5 row counts, one line per failure with the stage and reason, and a final summary. ThermoRawFileParser's own output stays in the `.progress`/`.failed` files.

---

## LIMS file sync

```bash
metatlas2.sh lims-sync                     # all three steps
metatlas2.sh lims-sync --dry_run --log_to_stdout
metatlas2.sh lims-sync --skip_lcmsrun_links
```

1. **File tables.** Every `*.raw`, `*.mzML` and `*.h5` under `raw_data` that isn't yet in `raw_file` / `mzml_file` / `hdf5_file` is inserted, with `filename`, `basename`, `file_type`, `timeepoch` (mtime) and `name`.
   - Matching is case-insensitive, at any depth, and includes directories named `*.raw` (Waters).
   - `name` is the path relative to `raw_data` without the extensions `raw`, `mzML`, `h5`, `d`, `tab`, `gz` and `pactolus` (case-sensitive), keeping the order of any other dots.
   - Rows are never deleted.
2. **lcmsrun names.** Every file `name` without an `lcmsrun` row gets one.
3. **lcmsrun links.** `lcmsrun.raw_file` / `mzml_file` / `hdf5_file` point to the file row with the same `name`. When several rows share a name, an existing valid link is kept; otherwise the newest row wins.

One walk of `raw_data` (about 6 minutes) collects all three file types. A LIMS read that hits `--lims_max_rows` (default 5,000,000) aborts the run, so a truncated read can't insert duplicates. The log, `/global/cfs/cdirs/m2650/untargeted_logs/lims_update.log`, has scan and per-table counts with timings and a sample of inserted files.

It runs nightly. Nothing in metatlas2 waits for it: the untargeted pipeline finds projects on disk.

---

## S3 archive

`scripts/ingest/sync_to_aws.sh <jgi|egsb> [--changed_days N]` archives `*.raw` and `*/other/*` to `s3://northen-archive/raw_data/<subdir>/<project>` with `aws s3 sync --storage-class GLACIER`.

- One sync runs per project directory, newest first. Each lists one S3 prefix, so memory stays small, and a run cut off by its time limit has covered the newest projects.
- With `--changed_days N` (hourly, N = 2), only projects containing a directory whose ctime is within N days. New files arrive by rename, which updates the directory. A run takes seconds.
- Without it (weekly), every project.
- Output lines are timestamped (`Dec 22 10:05:01 upload: …`) in `/global/cfs/cdirs/m2650/aws_s3_sync_log/<subdir>.log`, which the AWS report reads.

**Not archived:** files under `Other/` (capital O) that don't end in `.raw`, because the filter is case-sensitive. That is about 7,500 files (2.7 TB), almost all Compound Discoverer `.cmbx` results in egsb. To archive them, add `--include 'Other/*' --include '*/Other/*'` in `sync_to_aws.sh`.

Environment overrides: `RAW_DATA_DIR`, `S3_RAW_DATA`, `AWS_SYNC_LOG_DIR`, `AWS_CLI` (if `aws` is not on `PATH`).

---

## Reports and log rotation

| Script | When | What |
|---|---|---|
| `scripts/ingest/weekly_reports.sh [days]` | Tue 15:00 | Runs the six weekly emails below; a failing one doesn't stop the others |
| `scripts/ingest/email_aws_report.sh <jgi\|egsb> <days>` | weekly | Counts `upload:` / `error:` lines in the sync log |
| `scripts/ingest/email_conversion_report.sh <jgi\|egsb> <days>` | weekly | Counts `.h5` / `.failed` / `.progress` files and lists their `ERROR` lines (`conversion_report.sh`) |
| `scripts/untargeted/email_untargeted_project_report.sh <days> <jgi\|eb>` | weekly | See [untargeted_workflow.md](untargeted_workflow.md#scheduling) |

Recipients are read from `/global/cfs/cdirs/metatlas/raw_data/email_<jgi|egsb>_reports` (`REPORT_RECIPIENTS_DIR` overrides the directory). Set `METATLAS2_REPORT_SENDER` to give mailx a reply-to address.

`rotate_logs` runs logrotate with `scripts/ingest/logrotate.conf` (every log directory under `/global/cfs/cdirs/m2650`) and `scripts/ingest/logrotate.rsyncd.conf` (the rsync daemon log, rotated with `copytruncate` because the daemon keeps it open). Logs rotate by size; `<log>.1` stays uncompressed, older copies are gzipped.

---

## meta_atlas MySQL backup

`scripts/maintenance/backup_meta_atlas_db.sh --prune` dumps the meta_atlas database (nerscdb04) weekly to `/global/cfs/cdirs/metatlas/mysql_backups/meta_atlas.<date>.<time>.sql.gz`.

- A dump identical to the newest kept one is discarded.
- `--prune` keeps the newest 4 dumps plus the newest of each of the last 6 months (`KEEP_WEEKLY`, `KEEP_MONTHLY`).
- `--no_dump` without `--prune` only prints what retention would delete.

# Raw Data Ingest: File Conversion, LIMS Sync, Archiving

These scheduled jobs turn instrument `.raw` files into data the rest of metatlas2 can use. All Perlmutter schedules are in [`scripts/deploy/msdata.scrontab`](../scripts/deploy/msdata.scrontab) and run from the production clone `/global/common/software/m2650/metatlas2` ([Production deployment](#production-deployment)).

| Job | What it does | Runs where | Legacy equivalent |
|---|---|---|---|
| `scripts/ingest/file_transfer_sync.sh {jgi\|egsb}` | Pushes `.raw` files from JGI storage to `raw_data` at NERSC | `metabo-dtn` VM (cron) | `~/bin/sync.sh` on the VM |
| `metatlas2.sh convert-raw convert {jgi\|egsb}` | `.raw` → `.mzML` → `.h5` next to the raw file | Host Python + shifter | `utils/convert_files.sh` → `raw_to_h5.sh` |
| `metatlas2.sh lims-sync` | Records raw/mzML/h5 files on disk in the LIMS file tables and links them per run | metatlas2 container | `metatlas/io/update_lcmsfiles_in_lims.py` |
| `scripts/ingest/sync_to_aws.sh {jgi\|egsb}` | Archives `.raw` files to S3 Glacier | Host (`aws` CLI) | `utils/sync_to_aws.sh` |
| `scripts/ingest/email_*_report.sh` | Weekly conversion and AWS sync emails | Host (`mailx`) | `utils/email_conversion_report.sh`, `email_aws_report.sh` |
| `scripts/deploy/update_prod.sh` | Keeps the production clone and the image on `main` | Host (`git`, `shifterimg`) | `shifter_pull_metatlas2` (pull every 5 min) |
| `scripts/ingest/check_ingest_health.sh` | Emails when a job stops running or fails | Host Python | `check_scrontab` (removed earlier) |

The untargeted pipeline ([untargeted_workflow.md](untargeted_workflow.md)) depends on the transfer and the converter: it finds new projects by scanning `raw_data` and reads the mzML files the converter writes. The LIMS file sync keeps the LIMS file tables complete, but nothing in metatlas2 waits for it, so it runs nightly.

---

## Data transfer (JGI storage → NERSC)

How a raw file gets from the instrument to NERSC:

1. **Instrument PC → JGI storage.** `sync_data.ps1` (in the infrastructure_automation repo) runs on each instrument PC and robocopies its data to `\\storage.jgi.lbl.gov\metabolomics\<dept>`.
2. **JGI storage → NERSC.** `scripts/ingest/file_transfer_sync.sh` runs every 5 minutes on `metabo-dtn.jgi.lbl.gov` as `svc-metabolomics@lbl.gov`. It rsyncs `/net/storage.jgi.lbl.gov/vol_metabolomics/<vol>/` to the rsync daemon on `dtn04.nersc.gov:39653`, which writes into `raw_data/<vol>/`.

What the transfer sends:

- **Included:** in each project directory, the `*.raw` files, everything under `*/[Oo]ther/`, and the untargeted opt-out file under either name, in any case (`NO_UNTARGETED.TXT`, `nountargeted.txt`).
- **Excluded:** everything else, deeper subdirectories, `$RECYCLE.BIN/`, `filechecks/` and `Robo_copy_test/`.

This is identical to the old `~/bin/sync.sh`, except that output lines are timestamped without needing `ts`, and the opt-out file is matched under both names in any case (the old script copied only `NO_UNTARGETED.TXT`).

| Log file on the VM | Contents |
|---|---|
| `~/logs/<vol>.log` | rsync's own transfer log |
| `~/logs/<vol>.error.log` | rsync output and errors |

The script uses the same lock file as before (`/tmp/msdata.<vol>.lockfile`), so the old and new entries can't run at the same time during the switch.

To set up the VM, as `svc-metabolomics@lbl.gov`:

```bash
git clone https://github.com/biorack/metatlas2.git ~/metatlas2      # public repo, no credentials needed
crontab -e
```

The crontab is [`scripts/deploy/metabo-dtn.crontab`](../scripts/deploy/metabo-dtn.crontab); install it with `crontab ~/metatlas2/scripts/deploy/metabo-dtn.crontab` (this replaces the whole crontab: compare with `crontab -l` first):

```bash
*/5 * * * * cd $HOME/metatlas2 && git pull --quiet --ff-only >> $HOME/logs/git_pull.log 2>&1
*/5 * * * * $HOME/metatlas2/scripts/ingest/file_transfer_sync.sh jgi
*/5 * * * * $HOME/metatlas2/scripts/ingest/file_transfer_sync.sh egsb
48 2 * * * /usr/sbin/logrotate --state $HOME/logs/logrotate.status $HOME/logs/logrotate.conf
```

The clone follows `main`, so the script has to be merged there first. Once the new entries have run cleanly, remove `~/bin/sync.sh` and the unused `~/metatlas` checkout.

**Receiving end (dtn04).** The rsync daemon that receives the transfer runs as `msdata` on `dtn04.nersc.gov`.

| File | Purpose |
|---|---|
| `scripts/ingest/rsyncd_start.sh` | Starts the daemon |
| `scripts/ingest/rsyncd.dtn04.nersc.gov.conf` | Daemon config: modules `jgi` and `egsb` → `raw_data/<vol>`, user `msdata`, port 39653 |

`msdata`'s crontab on dtn04 ([`scripts/deploy/dtn04.crontab`](../scripts/deploy/dtn04.crontab)) restarts the daemon if it isn't running:

```bash
*/5 * * * * /bin/flock -w 0 /tmp/msdata.rsyncd.lock /global/common/software/m2650/metatlas2/scripts/ingest/rsyncd_start.sh
```

The daemon re-reads its config on every connection, so a config change takes effect as soon as `update_prod` deploys it from `main`; review it in the pull request. The config path, however, is fixed when the daemon starts. After changing the crontab path, kill the running daemon so cron restarts it from the new location:

```bash
pkill -u msdata -f 'rsync --daemon'
```

The daemon log `/global/cfs/cdirs/m2650/rsyncd/logs/rsyncd.dtn04.nersc.gov.log` is rotated nightly by the `rotate_logs` scron job, using `scripts/ingest/logrotate.rsyncd.conf`. The daemon keeps the log open, so rotation uses `copytruncate`.

**Opt-out files.** A project can opt out of the untargeted pipeline with `NO_UNTARGETED.TXT` or `nountargeted.txt`, in any case. The transfer copies both; until December 2026 it copied only `NO_UNTARGETED.TXT`, so a `nountargeted.txt` never reached NERSC. The legacy pipeline only looked for `nountargeted.txt`, so the opt-out never worked: 53 projects in `raw_data` have the file and were processed anyway. metatlas2 now accepts either name in any case. This applies to new projects only.

---

## File conversion

```bash
metatlas2.sh convert-raw convert jgi                 # convert everything pending under raw_data/jgi
metatlas2.sh convert-raw convert egsb --dry_run      # list what would be converted
metatlas2.sh convert-raw convert jgi --max_workers 4 --log_to_stdout
metatlas2.sh convert-raw convert-file /path/to/X.raw # one file, ignoring the scan
```

### How it runs

ThermoRawFileParser (TRFP) has its own shifter image, and shifter can't be started from inside a container. So the orchestrator (`metatlas2/ingest/conversion.py`) runs on the host. It uses `/usr/bin/python3.11` and only the standard library, so it works for any account (for example `msdata`) without a virtualenv. Override the interpreter with `METATLAS2_HOST_PYTHON`. The code comes from the repository checkout that `metatlas2.sh` lives in.

For each file:

1. Create `X.progress` (group `metatlas`, mode 640). This file is the per-file log.
2. Validate the file name: at least 16 fields, polarity in field 9.
3. Run ThermoRawFileParser 1.4.2 through shifter with `-f=1` to write `X.mzML`. The image digest is the same as before.
4. Write `X.h5` with `python -m metatlas2.ingest.h5_writer`, inside the metatlas2 image (`--image` tag; `--dev` uses the working tree).
5. On success, delete `X.progress`. On failure, rename it to `X.progress` → `X.failed`. A `.failed` file is never retried. If the h5 step failed, the mzML is moved to the same path under `conversion_failures/`.

A file is picked up when `raw_data/<subdir>/<project>/X.raw` exists, exactly two levels deep, and there is neither `X.h5` nor `X.failed`. To retry a failed file, delete its `.failed`.

### What's the same, what changed

The `.h5` format and contents are unchanged. This was checked on production files:

- new h5 output equals the legacy `mzml_to_hdf` output table by table and value by value;
- it also equals the `.h5` files already in `raw_data`;
- `format_version=5` and `metatlas_version='0.7'` are written as before, plus a new `writer` attribute.

Changes:

- **Speed:**
  - The TRFP image is pulled once per run, not once per file.
  - File-name validation runs in-process. The old pipeline started a container per file for this.
  - The h5 writer handles peaks as numpy arrays and appends them in batches: about 10–35% faster on the same file.
  - Files run in parallel (`--max_workers`, default = CPUs allocated, at most 8).
- **Safer:**
  - `.h5` is written as `X.h5.partial` and renamed when complete, so a killed run can't leave a truncated `.h5` that counts as done.
  - SIGTERM (for example the scron time limit) cancels running conversions and removes their partial outputs.
  - A lock file stops two runs on the same subdirectory from overlapping.
- **Bug fix:** a missing or empty mzML after TRFP now produces `.failed`. The old script exited without it, so the file was retried every 5 minutes forever.
- **Logs:** the run log (`/global/cfs/cdirs/m2650/file_converter_logs/<subdir>.log`, same file as before) now has:
  - a scan summary (raw / already converted / previously failed / to convert, per project);
  - one line per file with stage timings and h5 row counts;
  - one line per failure with the stage and reason;
  - a final summary.

  TRFP's verbose output stays in the per-file `.progress`/`.failed` files. Their lines look like `2026-11-23 09:57:09.136131, ERROR, message`, which the conversion email still parses.
- **No legacy DB record:** the old converter also inserted an `LcmsRun` into the legacy metatlas MySQL database. That is gone.

### Scheduling

From [`scripts/deploy/msdata.scrontab`](../scripts/deploy/msdata.scrontab):

```bash
#SCRON --job-name jgi_converter
#SCRON -q cron
#SCRON -A m2650
#SCRON -t 06:00:00
#SCRON -c 2
#SCRON -o /global/cfs/cdirs/m2650/file_converter_logs/scrontab_jgi.log
#SCRON --open-mode=append
*/5 * * * * METATLAS_DATA_DIR=/global/cfs/cdirs/metatlas /global/common/software/m2650/metatlas2/scripts/metatlas2.sh convert-raw convert jgi
```

`egsb_converter` is the same entry with `egsb`. `-c` sets the number of parallel conversions. The cron QOS allows at most 2 CPUs per job, so a large batch converts at about 2 files per 38 s (147 files ≈ 1 h). The scron `-o` file only gets wrapper output; the detailed log goes to `file_converter_logs/<subdir>.log`, which `scripts/ingest/logrotate.conf` rotates.

---

## LIMS file sync

```bash
metatlas2.sh lims-sync                     # all three steps
metatlas2.sh lims-sync --dry_run --log_to_stdout
metatlas2.sh lims-sync --skip_lcmsrun_links
```

Equivalent to `update_lcmsfiles_in_lims.py --update_file_tables True --update_lcmsrun_names True --update_lcmsrun_items True`:

1. **File tables.** Every `*.raw`, `*.mzML` and `*.h5` under `raw_data` that isn't yet in `raw_file` / `mzml_file` / `hdf5_file` is inserted. Each row gets `filename`, `basename`, `file_type`, `timeepoch` (mtime) and `name`.
   - Matching is case-insensitive, at any depth, and includes directories named `*.raw` (Waters), the same as `find -iname`.
   - `name` is the path relative to `raw_data` with the extensions `raw`, `mzML`, `h5`, `d`, `tab`, `gz` and `pactolus` removed (case-sensitive).
   - Rows are never deleted.
2. **lcmsrun names.** Every file `name` without an `lcmsrun` row gets one.
3. **lcmsrun links.** `lcmsrun.raw_file` / `mzml_file` / `hdf5_file` are set to the `Key` of the file row with the same `name`.

Changes:

- **Disk scan:** one walk of `raw_data` collects all three file types. The old script ran three `find` passes. On production the walk found the same 313,845 / 438,447 / 438,454 files with identical mtimes, in 5.8 min instead of 9.4 min.
- **Queries:** each LIMS table is fetched once and re-fetched only after inserts; there is no `UNION` query.
- **Deterministic names:** names keep the original dot order. The old code joined name pieces through a `set`, so names with internal dots, like `n.__234.a`, could come out scrambled and never link across file types. Names without internal dots are unchanged.
- **Stable links:** when several file rows share a name, an existing valid link is kept; otherwise the newest row wins. The old code picked whichever row LabKey returned first, which could change between runs.
- **Truncation guard:** a LIMS read that hits `--lims_max_rows` (default 5,000,000) aborts the run. Without it, missing rows would look like new files and be inserted as duplicates.
- **Logs:**
  - scan and per-table counts with timings, including rows only in LIMS and names matching several file rows;
  - a sample of inserted files;
  - a final summary.

  The log file is `/global/cfs/cdirs/m2650/untargeted_logs/lims_update.log`, same as before.

Scheduling: nightly at 01:30. Untargeted Step 1 scans `raw_data` instead of reading `lcmsrun_plus`, so nothing waits for this sync; it keeps the LIMS file tables complete. When it ran every 30 minutes, 279 of 302 runs (Dec 2026) found nothing to insert, and each walked all of `raw_data` (about 6 minutes).

```bash
#SCRON --job-name untargeted_lims_update
#SCRON -q cron
#SCRON -A m2650
#SCRON -t 01:00:00
#SCRON -o /global/cfs/cdirs/m2650/untargeted_logs/lims_update_scron.log
#SCRON --open-mode=append
30 1 * * * METATLAS_DATA_DIR=/global/cfs/cdirs/metatlas /global/common/software/m2650/metatlas2/scripts/metatlas2.sh lims-sync
```

---

## Reports and AWS archive

All scripts are in `scripts/ingest/` and keep their arguments, files and output formats. The sender address is no longer hardcoded: set `METATLAS2_REPORT_SENDER` to give mailx a reply-to.

| Script | Schedule | Notes |
|---|---|---|
| `email_conversion_report.sh <jgi\|egsb> <days>` | Tue 15:00 | Uses `conversion_report.sh`, which counts `.h5` / `.failed` / `.progress` files and extracts their `ERROR` lines. |
| `sync_to_aws.sh <jgi\|egsb> [--changed_days N]` | hourly with `--changed_days 2`; every project Sat 20:00 | `aws s3 sync --storage-class GLACIER` of `*.raw` and `*/other/*`, one sync per project directory (newest first) to `s3://northen-archive/raw_data/<subdir>/<project>`. With `--changed_days N`, only projects containing a directory whose ctime is within N days: new files arrive by rename, which updates the directory. The hourly run takes seconds; the old hourly full sync listed the whole bucket, often hit its 59-minute limit and once ran out of memory. Lines are timestamped like moreutils `ts` without needing it installed. Set `AWS_CLI` if `aws` is not on `PATH`. |
| `email_aws_report.sh <jgi\|egsb> <days>` | Tue 15:00 | Summarises `upload:` / `error:` lines from the sync log. |
| `weekly_reports.sh [days]` | Tue 15:00 | Sends the AWS and conversion reports for both subdirectories and the two untargeted project reports, from one scron job. A failing report doesn't stop the others. |
| `logrotate.conf` | 02:48 | One config for every msdata log directory under `/global/cfs/cdirs/m2650` (with `logrotate.rsyncd.conf`, one `rotate_logs` job). |

Environment overrides:

| Variable | Overrides |
|---|---|
| `RAW_DATA_DIR` | Raw data root |
| `REPORT_RECIPIENTS_DIR` | Directory holding the `email_<subdir>_reports` files |
| `AWS_SYNC_LOG_DIR` | AWS sync log directory |
| `S3_RAW_DATA` | S3 archive destination |

**Not archived:** files under `Other/` (capital O) that don't end in `.raw`. The `*/other/*` filter is case-sensitive, and most egsb projects use `Other/`. On 2026-12-21 that was 7,512 files (2.66 TB), almost all Compound Discoverer `.cmbx` results. The `.raw` files in `Other/` are archived. To archive the rest, add `--include 'Other/*' --include '*/Other/*'` in `sync_to_aws.sh`.

---

## Production deployment

Every scheduled job runs from the production clone `/global/common/software/m2650/metatlas2`, never from a development checkout. Until December 2026 they ran from `/global/cfs/cdirs/metatlas/tools/metatlas2`, so a `git checkout` there changed what production ran. Without setgid directories, it also left files unreadable to `msdata`: ingest stopped for 28 h, 20 h and 66 h that month, and nothing alerted.

How code reaches the jobs:

- `scripts/metatlas2.sh`, the converter orchestrator, the shell scripts and the untargeted config are read from the clone.
- The Python that `metatlas2.sh` runs comes from the image `ghcr.io/biorack/metatlas2:latest`. CI builds `latest` and `sha-<commit>` on every push to `main`.
- `update_prod` (every 10 minutes) keeps the two in step:
  1. `git fetch origin main`; if nothing is new, stop.
  2. Pull `sha-<new commit>`; if CI hasn't built it yet, stop and retry next time.
  3. Pull `latest`, then `git merge --ff-only`, and log `Deployed <sha> (<subject>)` to `/global/cfs/cdirs/m2650/deploy_logs/update_prod.log`.

  It refuses to deploy over local changes or a history that isn't a fast-forward. Never edit the clone in place: merge to `main` instead.

### One-time setup (as msdata)

```bash
# 1. The clone
cd /global/common/software/m2650
git clone https://github.com/biorack/metatlas2.git metatlas2
chgrp -R metatlas metatlas2 && chmod -R g+rX metatlas2
find metatlas2 -type d -exec chmod g+s {} +
shifterimg pull docker:ghcr.io/biorack/metatlas2:latest

# 2. Directories for the new jobs' logs and state (Slurm won't create an -o directory)
mkdir -p /global/cfs/cdirs/m2650/deploy_logs /global/cfs/cdirs/m2650/ingest_health
chgrp metatlas /global/cfs/cdirs/m2650/deploy_logs /global/cfs/cdirs/m2650/ingest_health
chmod 2770 /global/cfs/cdirs/m2650/deploy_logs /global/cfs/cdirs/m2650/ingest_health

# 3. Check from the clone, changing nothing
P=/global/common/software/m2650/metatlas2
export METATLAS_DATA_DIR=/global/cfs/cdirs/metatlas
$P/scripts/metatlas2.sh convert-raw convert jgi --dry_run --log_to_stdout
$P/scripts/metatlas2.sh untargeted run --dry_run --log_to_stdout --config $P/configs/untargeted/untargeted_pipeline.yaml
$P/scripts/deploy/update_prod.sh --dry_run
$P/scripts/ingest/check_ingest_health.sh --dry_run

# 4. Back up the installed scrontab, then install the new one
scrontab -l > /global/common/software/m2650/infrastructure_automation/scrontab_backup/scrontab.backup.$(date +%Y%m%d)
scrontab $P/scripts/deploy/msdata.scrontab
```

On dtn04, as msdata (this replaces the whole crontab, so compare with `crontab -l` first):

```bash
crontab /global/common/software/m2650/metatlas2/scripts/deploy/dtn04.crontab
pkill -u msdata -f 'rsync --daemon'    # cron restarts it from the clone within 5 minutes
```

To roll back, reinstall the backup with `scrontab <backup file>`.

What the new scrontab changes (23 entries → 15):

| Change | Why |
|---|---|
| All paths → `/global/common/software/m2650/metatlas2`; `status_tracker` without `--dev` | Production no longer follows a development checkout |
| `update_prod` replaces `shifter_pull_metatlas2` | Pulls only after a merge (was 288 pulls a day), and the code never runs ahead of its image |
| `ingest_health` added | See [Health check](#health-check) |
| `untargeted_lims_update` every 30 min → nightly | See [LIMS file sync](#lims-file-sync) |
| S3 sync hourly → hourly for changed projects, plus a weekly full sync | See [Reports and AWS archive](#reports-and-aws-archive) |
| 5 `rotate_*` jobs → `rotate_logs`; 6 Tuesday email jobs → `weekly_reports` | Same logs and emails |
| `meta_atlas_db_backup` → `scripts/maintenance/backup_meta_atlas_db.sh --prune` | Identical dumps are discarded (`--skip-dump-date`, `gzip -n`); keeps the newest 4, plus the newest of each of the last 6 months; 1 h limit (it hit 30 min) |
| `shifter_pull_metatlas` every 5 min → daily | The legacy image rarely changes, and the 5-minute job often hit its limit |
| `infrastructure_automation_repo_pull`, `rotate_copy_rename_logs` removed | Nothing on Perlmutter uses that checkout; the copy/rename log has been empty since 2025 |

## Health check

`scripts/ingest/check_ingest_health.sh` (job `ingest_health`, hourly at :50) emails the list in `raw_data/email_untargeted_errors-warnings` when:

- a job hasn't logged success within its limit:

  | Job | Evidence | Limit |
  |---|---|---|
  | `jgi_converter`, `egsb_converter` | `Successfully started file conversion` in `file_converter_logs/<subdir>.log` | 1 h |
  | LIMS file sync (nightly) | `Successfully completed LIMS file sync` in `untargeted_logs/lims_update.log` | 26 h |
  | untargeted pipeline | `Successfully completed run_untargeted_pipeline.py` in `untargeted_logs/untargeted_pipeline.log` | 5 h |
  | progress sync | modification time of `untargeted_logs/progress_sync_scron.out` | 1 h |

- a scron `-o` log gained a line with `Permission denied`, `DUE TO TIME LIMIT`, `oom_kill` or `command not found` since the last check (the logs are listed in `default_scron_logs` in `metatlas2/ingest/health.py`);
- `scrontab -l` shows a `#DISABLED` entry.

It sends one email when the set of problems changes, repeats it every 24 h while the problems last (`--repeat_hours`), and sends a "recovered" email when they clear. State is in `/global/cfs/cdirs/m2650/ingest_health/state.json`. If the check itself crashes, the wrapper emails its output. `check_ingest_health.sh --dry_run` prints the current status without sending mail.

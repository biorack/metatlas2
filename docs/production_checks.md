# Checking production

How to confirm that production works: after a merge to `main` has deployed (`/global/cfs/cdirs/m2650/deploy_logs/update_prod.log` shows `Deployed <sha>`), after a schedule change, or whenever something looks wrong.

1. [Automated checks](#1-automated-checks): every time. Takes under a minute and changes nothing.
2. [Ingest end to end](#2-ingest-end-to-end): when transfer or conversion code changed.
3. [Untargeted](#3-untargeted): when untargeted code changed.
4. [Targeted](#4-targeted): when targeted code or the image's dependencies changed.

Run every command from your home directory, not from inside a checkout.

---

## 1. Automated checks

```bash
/global/common/software/m2650/metatlas2/scripts/deploy/check_prod.sh
```

Run it as yourself. It ends with `0 FAIL(s)` when all is well; the exit code is the number of failures. `--quick` skips the container checks.

Expect one WARN unless you run it as `msdata`: `untargeted status` reads LIMS, then lists Google Drive through an rclone remote that only `msdata` has.

| Section | Checks |
|---|---|
| Deployment | The production clone is at GitHub `main` and has no local edits; the image `latest` is the clone's commit; the last `update_prod.log` entry isn't an error |
| Scheduled jobs | Every job in `scripts/deploy/msdata.scrontab` is scheduled for `msdata` |
| Ingest health | The [health check](raw_data_ingest.md#health-check) in dry-run mode: transfers from `metabo-dtn`, converters, LIMS sync, untargeted and progress-sync runs, new errors in the job logs, and a stuck deploy |
| Untargeted | `untargeted status` reads LIMS; a read-only Step 1 run scans `raw_data` and reports new projects |
| Targeted | The container starts and reads the main database (`get-atlases query`); the batch script that `submit` writes keeps the job on the image's code |

Every check runs from a folder holding a decoy `metatlas2` package, so a FAIL that mentions `DECOY` means production imported code from the working directory.

Progress recording is off for these checks (`METATLAS2_PROGRESS=off`), and the untargeted run logs to the screen, not to the production log.

---

## 2. Ingest end to end

This moves one converted file out of `raw_data` and watches transfer and conversion bring it back. Run it as `msdata`, because `raw_data` is writable only by `msdata`. Pick a file from a project that untargeted already tracks, that is still on JGI storage and that nobody is analyzing.

```bash
D=/global/cfs/cdirs/metatlas/raw_data/<jgi|egsb>/<project>
F=<run name, without extension>
B=/global/cfs/cdirs/m2650/ingest_test_backup; mkdir -p $B
mv $D/$F.raw $D/$F.mzML $D/$F.h5 $B/
```

Within about 10 minutes:

- the `.raw` is back, with its original modification time (`stat $D/$F.raw`), so S3 doesn't upload it again;
- `/global/cfs/cdirs/m2650/file_converter_logs/<jgi|egsb>.log` shows `1 to convert` and then `1 converted, 0 failed`;
- the `.mzML` and `.h5` are back.

Then compare the new files with the backup:

```bash
cmp $B/$F.raw $D/$F.raw && echo "raw identical"
cd ~ && shifter --image=ghcr.io/biorack/metatlas2:latest /app/.venv/bin/python - $B/$F.h5 $D/$F.h5 <<'EOF'
import sys, numpy as np, tables
a, b = (tables.open_file(p) for p in sys.argv[1:])
na = {n._v_pathname: n for n in a.walk_nodes("/", "Leaf")}
nb = {n._v_pathname: n for n in b.walk_nodes("/", "Leaf")}
print("same tables:", sorted(na) == sorted(nb))
print("tables that differ:", [k for k in na if k in nb and not np.array_equal(na[k].read(), nb[k].read())] or "none")
EOF
rm -r $B
```

The `.mzML` can differ from the backup in its conversion header, so it isn't compared.

LIMS gets no new rows, because the paths are unchanged. Untargeted doesn't restart the project, because it is already tracked.

---

## 3. Untargeted

The automated checks cover discovery (Step 1) and LIMS access. To see exactly what Step 1 would build for one project, run a read-only preview:

```bash
metatlas2.sh untargeted run --direct_input <project> --force_reprocess --dry_run --log_to_stdout \
    --skip_steps MZmine_Status,MZmine_Submit,FBMN_Status,EB_Status,FBMN_Submit,FBMN_Download,Zip_and_Upload
```

It lists the files per polarity and the MZmine batch file. Keep `--dry_run`. Without it, `--force_reprocess` deletes the project's task folders and adds a second `untargeted_tasks` row.

Steps 2–8 (MZmine, GNPS2, zip and Drive upload) can only be tested on a real project. Don't restart a finished project to test them. Instead, follow the next new project:

```bash
grep -E "New projects to add" /global/cfs/cdirs/m2650/untargeted_logs/untargeted_pipeline.log | tail -3
metatlas2.sh untargeted status --direct_input <project>     # repeat as it moves through the steps
```

---

## 4. Targeted

This reruns a project you have analyzed before under a spare RT-alignment number, then compares the results with the earlier run. A small project takes a few minutes.

1. Copy the config you used before and turn off the Google Drive upload: set every `upload_to_gdrive:` to `false`.
2. Turn off progress recording, so the test doesn't appear on the tracking sheet. `submit` passes the setting on to the batch job.

   ```bash
   export METATLAS2_PROGRESS=off
   cd ~
   ```

3. Run it both ways, with RT-alignment numbers you never use for real work:

   ```bash
   metatlas2.sh run    --config test.yaml --project <project> --rt-align-num 9 --analysis-num 0
   metatlas2.sh submit --config test.yaml --project <project> --rt-align-num 8 --analysis-num 0
   ```

   - **`run`** should end with `Pre-curation workflow complete!`.
   - **`submit`** prints the job ID. When `sacct -j <job>` shows `COMPLETED`, the project folder's `auto_id_slurm_<job>.log` should end with the same line.

4. Compare each test run with the earlier one. `P` is the project folder, `.../projects/targeted_outputs/<owner>/$USER/<project>`:

   ```bash
   cd ~ && shifter --image=ghcr.io/biorack/metatlas2:latest /app/.venv/bin/python - $P/RTA0 $P/RTA9 <<'EOF'
   import sys, pathlib, pandas as pd
   base, test = map(pathlib.Path, sys.argv[1:])
   key = ["label", "inchi_key", "adduct", "chromatography", "polarity"]
   vals = ["rt_peak", "rt_min", "rt_max", "mz"]
   for b in sorted(base.rglob("CompoundAtlas__*.csv")):
       t = test / b.relative_to(base)
       if not t.exists():
           print(f"MISSING  {b.relative_to(base)}"); continue
       a, c = (pd.read_csv(p).drop_duplicates(key) for p in (b, t))
       m = a.merge(c, on=key, how="outer", suffixes=("_base", "_test"), indicator=True)
       unmatched = int((m["_merge"] != "both").sum())
       both = m[m["_merge"] == "both"]
       changed = int(sum(((both[f"{v}_base"] - both[f"{v}_test"]).abs() > 1e-6).sum() for v in vals))
       print(f"{'SAME' if not unmatched and not changed else 'DIFF'}  {b.relative_to(base)}: "
             f"{len(a)} vs {len(c)} compounds, {unmatched} unmatched, {changed} changed values")
   EOF
   ```

   Run it again with `$P/RTA8` as the second folder.

   Every line should read `SAME`, unless the code change was meant to alter results. A `DIFF` can also come from edits to the atlas Google Sheet since the earlier run.

5. Clean up the test outputs:

   ```bash
   rm -r $P/RTA8 $P/RTA9 $P/*_RTA8_TGA0.* $P/*_RTA9_TGA0.* $P/auto_id_slurm_<job>.*
   ```

   The project's `.duckdb` keeps the test runs' rows under RTA 8 and 9. Those numbers are why the rows stay out of the way of real analyses.

To test development code, add `--dev` and run from your own checkout's `scripts/metatlas2.sh`.

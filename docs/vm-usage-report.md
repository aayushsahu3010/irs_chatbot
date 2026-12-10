# GPU VM utilization report

Run on the **GPU VM** in the project checkout. This collects current resource
snapshots and available history, then pushes a compressed report to the existing
`vm-reports` branch using `deploy/report.sh`. It does not restart the app/models,
install packages or change monitoring settings.

```bash
cd ~/CHiPS-RAG
git pull --ff-only origin main
bash deploy/vm-usage-report.sh
```

GitHub push access must already work for the VM's Git account. If the push fails,
the local archive remains under `logs/vm-usage/<timestamp>/`; the error appears in
the terminal. Do not run the script with `sudo` just to upload a report.

## Download from GitHub

1. Open [report artifacts](https://github.com/CMITF/CHiPS-RAG/tree/vm-reports/reports/artifacts).
2. Open the archive named in the command's output and click **Download raw file**.
3. Extract the `.tar.gz` file with an archive tool, or `tar -xzf <filename>`.

The readable summary is also in
[reports/latest.txt](https://github.com/CMITF/CHiPS-RAG/blob/vm-reports/reports/latest.txt).
Each archive contains `vm_usage_last30days/README.md` and the underlying records.
The branch and download files appear after the VM has successfully pushed them.
For a private repository, sign in to an account with repository access.

## Scope and gaps

- The requested period is 30 calendar dates including today, in the VM's local
  timezone. Today's record can be partial.
- CPU, RAM, disk I/O and network history come from existing `sysstat` daily files
  under `/var/log/sysstat` or `/var/log/sa`. The script selects by the **recorded
  date inside the file**, not merely its modification time. It supports `saDD`
  and `saYYYYMMDD`, including gzip/xz/bzip2 compression if the decoder is installed.
- `historical/sysstat_files.tsv` reports success/failure separately per metric.
  Recorded dates do not guarantee a full day's samples. No historical record
  means **unavailable**, not 0% utilization.
- `nvidia-smi` provides a current GPU/VRAM snapshot. Existing `$HOME/gpu_usage.csv`
  is included if readable and within size limits. Other likely GPU CSV filenames
  are listed but not copied automatically.
- Historical GPU CSVs are copied as recorded, not automatically date-filtered or
  summarized: their formats and timezones may differ. They can contain data
  outside the requested period. Their absence cannot be repaired retroactively.
- Filesystem capacity snapshots differ from disk I/O rates; network counters
  differ from sampled rates. The report labels these separately. A short `sar`
  sample provides current rates when that tool is installed.
- Missing commands, permissions and incompatible sysstat versions are recorded;
  the collector continues with available metrics.
- Provider billable allocation hours and costs require the provider's records.

To include a known GPU metrics CSV elsewhere:

```bash
bash deploy/vm-usage-report.sh --gpu-log /path/to/gpu_metrics.csv
```

Repeat `--gpu-log` for additional CSVs. Only include resource metrics files:
selected CSV contents are uploaded to GitHub. Symlinks and files over 16 MiB are
skipped; all copied GPU CSVs together are limited to 64 MiB. Skips appear in
`historical/gpu_files.tsv`. Attachments over 90 MiB are retained locally and not
pushed. Application logs, `.env`, model weights and conversations are not scanned
for upload.

To collect without uploading:

```bash
bash deploy/vm-usage-report.sh --local-only
```

To retry uploading an existing archive after fixing Git authentication:

```bash
bash deploy/report.sh --attach /absolute/path/to/vm-usage-last30days-TIMESTAMP.tar.gz \
  'cat /absolute/path/to/vm_usage_last30days/README.md'
```

The upload uses a detached temporary worktree. It does not switch the VM's main
checkout, force-push, change `.env`, or commit runtime reports to `main`.

References: [sysstat sar documentation](https://github.com/sysstat/sysstat/blob/master/man/sar.in),
[NVIDIA System Management Interface](https://docs.nvidia.com/deploy/nvidia-smi/index.html).

# PHP Windows x64 Binary Mirror — Automatic Release Discovery

An independent, automated mirror of official PHP Windows x64 Thread Safe (TS)
and Non Thread Safe (NTS) binary ZIP distributions.

**Status:** Candidate upgrade. Review and run the GitHub Actions dry run before
enabling automatic publishing. No repository branches are modified by downloading
this package.

## Branches

- `automation-master`: automation, documentation, tests.
- `php-{major}.{minor}.x-nts-x64`: moving NTS binary branch.
- `php-{major}.{minor}.x-ts-x64`: moving TS binary branch.

Existing PHP 8.5 branches are preserved. New series receive new branches only
after their binaries have passed checksum verification and Windows smoke tests.
End-of-life branches are retained, not deleted.

## How it works

1. Fetch supported release series from the official PHP releases JSON API.
2. Parse the official PHP Windows downloads page for Windows x64 ZIP links
   and their published SHA-256 values.
3. Select the newest complete TS/NTS pair for each discoverable series.
4. Download each archive and verify SHA-256 before extracting.
5. Reject ZIP traversal and symlink entries.
6. Smoke-test the Windows PHP executable, version, architecture, TS/NTS and JSON.
7. Compare branch metadata (archive and checksum); skip unchanged releases.
8. Prepare isolated Git worktree commits and publish using atomic, non-force push.

## Important limitation

**The current official PHP Windows downloads page may list only the latest
PHP series.** Supported-series discovery is dynamic, but an older series
cannot be mirrored unless the script finds both ZIPs and trustworthy official
SHA-256 values. Such series are logged as `Not published` and skipped. This
is a deliberate fail-closed limitation, not full coverage of all supported
versions. Do not claim complete multi-series mirroring until a reliable
checksum source for every series is integrated and tested.

The script does not derive checksums from downloaded files or accept
unverified hashes.

## GitHub Actions

Workflow: `.github/workflows/php-windows-sync.yml`

Daily cron: `17 4 * * *` (04:17 UTC, 09:47 IST).

Manual dispatch defaults to `dry_run: true`. Scheduled runs are live.
For a safe rollout, temporarily disable the scheduled workflow or use a
separate test branch until dry-run behavior is verified.

## Testing

```powershell
python -m unittest discover -s tests -v
python scripts/sync-php-windows.py --discovery-only
python scripts/sync-php-windows.py --dry-run
```

The full dry run requires Windows and network access; it performs downloads,
validation, and local commit preparation, but does not push.

## Security and attribution

This is **not** an official PHP distribution channel. PHP binaries are
published by the PHP project and retain their upstream licensing terms.
The automation's own license does not supersede PHP's license.

IIS FastCGI generally uses NTS; TS is for compatible threaded SAPIs.

## Limitations and operational risks

- Upstream HTML and metadata can change; discovery fails safely when a
  trustworthy checksum cannot be associated with a ZIP.
- A future PHP version may require a different compiler runtime on the runner.
- Binary Git histories grow over time; monitor repository storage.
- The GitHub Actions token needs permission to create/update branches.
- No force pushes or automatic deletion of EOL branches.
- End-to-end Windows download/push behavior must be verified in Actions.

#!/usr/bin/env python3
"""Synchronize checksum-verified official PHP Windows x64 distributions.

Supported series are discovered dynamically. A series is published only when
official PHP download HTML exposes a trustworthy SHA-256 for both ZIP variants.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from html.parser import HTMLParser
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
import urllib.parse
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent
RELEASE_API = "https://www.php.net/releases/index.php?json"
DOWNLOAD_PAGE = "https://www.php.net/downloads.php?os=windows"
USER_AGENT = "php-windows-binary-sync/2.0"
ZIP_NAME = re.compile(
    r"php-(?P<version>\d+\.\d+\.\d+)(?:-\d+)?-"
    r"(?P<nts>nts-)?Win32-(?P<compiler>vs\d+|vc\d+)-x64\.zip",
    re.I,
)
SHA = re.compile(r"^[a-f0-9]{64}$", re.I)


@dataclass(frozen=True)
class Build:
    variant: str
    branch: str
    version: str
    archive: str
    url: str
    sha256: str


class DownloadsParser(HTMLParser):
    """Associate ZIP links with their adjacent SHA-256 in a download block.

    Unlike the old parser, does not depend on div IDs or compiler versions.
    A checksum must appear before the next archive link or heading.
    """
    def __init__(self):
        super().__init__()
        self.entries: list[tuple[str, str]] = []
        self.pending: str | None = None
        self.sha_depth = 0
        self.sha_text: list[str] = []
        self.in_sha = False
        self.candidate_text: list[str] = []

    def handle_starttag(self, tag, attrs_list):
        attrs = dict(attrs_list)
        if tag in ("h2", "h3", "h4"):
            self.pending = None
        if tag == "a":
            href = attrs.get("href", "") or ""
            name = PurePosixPath(urllib.parse.urlparse(href).path).name
            if ZIP_NAME.fullmatch(name):
                self.pending = urllib.parse.urljoin(DOWNLOAD_PAGE, href)
        if tag == "span" and "sha256" in (attrs.get("class") or "").split():
            self.in_sha = True
            self.sha_depth = 1
            self.sha_text = []
        elif self.in_sha:
            self.sha_depth += 1

    def handle_data(self, data):
        if self.in_sha:
            self.sha_text.append(data)
        elif self.pending:
            # Current PHP download page may render the hash as plain text.
            self.candidate_text.append(data)
            for match in re.finditer(r"(?<![a-fA-F0-9])([a-fA-F0-9]{64})(?![a-fA-F0-9])", data):
                self._record(match.group(1))

    def _record(self, checksum):
        if self.pending and SHA.fullmatch(checksum):
            self.entries.append((self.pending, checksum.lower()))
            self.pending = None

    def handle_endtag(self, tag):
        if self.in_sha:
            self.sha_depth -= 1
            if self.sha_depth == 0:
                self.in_sha = False
                self._record("".join(self.sha_text).strip())


def request_bytes(url: str, timeout=60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read()


def supported_series(payload: dict) -> list[str]:
    # Official PHP releases API advertises supported_versions on major 8.
    values = payload.get("8", {}).get("supported_versions", [])
    if not isinstance(values, list):
        raise ValueError("Invalid supported_versions from PHP release API")
    result = sorted(set(v for v in values if isinstance(v, str) and re.fullmatch(r"\d+\.\d+", v)),
                    key=lambda s: tuple(map(int, s.split("."))))
    if not result:
        raise ValueError("No supported PHP series discovered")
    return result


def select_builds(entries: list[tuple[str, str]], series: list[str]) -> tuple[list[Build], list[str]]:
    by_key: dict[tuple[str, str], list[tuple[tuple[int, int, int], Build]]] = {}
    for url, checksum in entries:
        archive = PurePosixPath(urllib.parse.urlparse(url).path).name
        match = ZIP_NAME.fullmatch(archive)
        if not match or not SHA.fullmatch(checksum):
            continue
        version = match["version"]
        current_series = ".".join(version.split(".")[:2])
        if current_series not in series:
            continue
        variant = "nts" if match["nts"] else "ts"
        branch = f"php-{current_series}.x-{variant}-x64"
        build = Build(variant, branch, version, archive, url, checksum.lower())
        key = (current_series, variant)
        by_key.setdefault(key, []).append((tuple(map(int, version.split("."))), build))
    builds = []
    missing = []
    for current_series in series:
        pair = {}
        for variant in ("nts", "ts"):
            options = by_key.get((current_series, variant), [])
            if not options:
                missing.append(f"{current_series} {variant}: no verified official ZIP/checksum")
                continue
            newest = max(version for version, _ in options)
            winners = [b for version, b in options if version == newest]
            if len({(b.archive, b.sha256) for b in winners}) != 1:
                raise ValueError(f"Ambiguous Windows builds for {current_series} {variant}")
            pair[variant] = winners[0]
        if len(pair) == 2:
            if pair["nts"].version != pair["ts"].version:
                raise ValueError(f"TS/NTS versions disagree for PHP {current_series}")
            builds.extend((pair["nts"], pair["ts"]))
    return builds, missing


def discover_builds() -> tuple[list[Build], list[str]]:
    series = supported_series(json.loads(request_bytes(RELEASE_API)))
    parser = DownloadsParser()
    parser.feed(request_bytes(DOWNLOAD_PAGE).decode("utf-8"))
    builds, missing = select_builds(parser.entries, series)
    if not builds:
        raise ValueError("No complete checksum-verified TS/NTS x64 pair found on official PHP page")
    return builds, missing


def download_verify_extract(build: Build, workspace: Path) -> Path:
    archive_path = workspace / build.archive
    digest = hashlib.sha256()
    req = urllib.request.Request(build.url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=180) as response, archive_path.open("wb") as out:
        while chunk := response.read(1024 * 1024):
            out.write(chunk)
            digest.update(chunk)
    if digest.hexdigest() != build.sha256:
        archive_path.unlink(missing_ok=True)
        raise ValueError(f"SHA-256 mismatch: {build.archive}")
    output = workspace / build.branch
    output.mkdir()
    root = output.resolve()
    with zipfile.ZipFile(archive_path) as bundle:
        if not bundle.infolist():
            raise ValueError(f"Empty ZIP: {build.archive}")
        for member in bundle.infolist():
            path = PurePosixPath(member.filename.replace("\\", "/"))
            target = (output / Path(*path.parts)).resolve()
            if path.is_absolute() or ".." in path.parts or root not in (target, *target.parents):
                raise ValueError(f"Unsafe ZIP entry: {member.filename}")
            if member.is_dir():
                continue
            if (member.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"Symlink in ZIP: {member.filename}")
        bundle.extractall(output)
    shutil.rmtree(output / ".github", ignore_errors=True)
    if not (output / "php.exe").is_file() or not (output / "ext").is_dir():
        raise ValueError(f"Incomplete distribution: {build.archive}")
    return output


def smoke_test(build: Build, directory: Path) -> None:
    php = directory / "php.exe"
    version = subprocess.run([str(php), "-n", "-v"], check=True, text=True,
                             capture_output=True, timeout=30).stdout
    if not re.search(rf"\bPHP {re.escape(build.version)}\b", version):
        raise ValueError(f"Version mismatch: {build.archive}")
    expected = "true" if build.variant == "ts" else "false"
    code = (
        f"$expectedTs={expected};"
        "$ok=PHP_INT_SIZE===8&&PHP_ZTS===$expectedTs&&"
        "json_decode(json_encode(['sync'=>true]),true)['sync']===true;"
        "if(!$ok){fwrite(STDERR,'smoke test failed');exit(1);}"
        "echo PHP_VERSION,'|',PHP_INT_SIZE*8,'|',PHP_ZTS?'ts':'nts';"
    )
    result = subprocess.run([str(php), "-n", "-r", code], check=True,
                            text=True, capture_output=True, timeout=30)
    print(f"Validated {build.archive}: {result.stdout.strip()}")


def git(*args, cwd: Path, capture=False, check=True):
    return subprocess.run(["git", *args], cwd=cwd, check=check, text=True,
                          capture_output=capture)


def copy_auth(clone: Path) -> None:
    result = git("config", "--local", "--get-regexp", r"^http\..*\.extraheader$",
                 cwd=ROOT, capture=True, check=False)
    for line in result.stdout.splitlines():
        key, value = line.split(None, 1)
        git("config", "--local", key, value, cwd=clone)


def replace_tree(worktree: Path, source: Path) -> None:
    for entry in worktree.iterdir():
        if entry.name != ".git":
            shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
    for entry in source.iterdir():
        target = worktree / entry.name
        shutil.copytree(entry, target) if entry.is_dir() else shutil.copy2(entry, target)


def prepare_commit(clone: Path, build: Build, source: Path) -> str | None:
    remote_ref = f"refs/remotes/origin/{build.branch}"
    exists = git("show-ref", "--verify", "--quiet", remote_ref,
                 cwd=clone, check=False).returncode == 0
    if exists:
        metadata = git("show", f"{remote_ref}:.php-binary-sync.json",
                       cwd=clone, capture=True, check=False)
        if metadata.returncode == 0:
            try:
                old = json.loads(metadata.stdout)
                if old.get("archive") == build.archive and old.get("sha256") == build.sha256:
                    print(f"{build.branch} unchanged; skipping")
                    return None
                # Never roll a branch backwards.
                old_version = old.get("php_version", "")
                if re.fullmatch(r"\d+\.\d+\.\d+", old_version):
                    if tuple(map(int, old_version.split("."))) > tuple(map(int, build.version.split("."))):
                        print(f"{build.branch}: upstream listing is older than current branch; skipping")
                        return None
            except json.JSONDecodeError as error:
                raise ValueError(f"Invalid sync metadata on {build.branch}") from error
    worktree = clone.parent / f"worktree-{build.branch}"
    if exists:
        git("worktree", "add", "--detach", str(worktree), remote_ref, cwd=clone)
    else:
        git("worktree", "add", "--detach", str(worktree), cwd=clone)
        git("switch", "--orphan", f"sync-{build.branch}", cwd=worktree)
    replace_tree(worktree, source)
    metadata = {
        "archive": build.archive, "build_variant": f"{build.variant.upper()} x64",
        "php_version": build.version, "sha256": build.sha256,
        "upstream_url": build.url,
    }
    (worktree / ".php-binary-sync.json").write_text(
        json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if (worktree / ".github" / "workflows").exists():
        raise ValueError("Refusing to import upstream workflows")
    git("add", "-A", cwd=worktree)
    git("commit", "-m", f"php: import {build.version} {build.variant.upper()} x64",
        "-m", (f"Upstream-Archive: {build.archive}\n"
               f"Upstream-SHA256: {build.sha256}\n"
               f"Build-Variant: {build.variant.upper()} x64"), cwd=worktree)
    commit = git("rev-parse", "HEAD", cwd=worktree, capture=True).stdout.strip()
    return f"{commit}:refs/heads/{build.branch}"


def publish(builds: list[Build], sources: dict[str, Path], dry_run: bool) -> None:
    with tempfile.TemporaryDirectory(prefix="php-windows-git-") as temp:
        clone = Path(temp) / "repository"
        git("clone", "--no-checkout", str(ROOT), str(clone), cwd=ROOT)
        origin = git("remote", "get-url", "origin", cwd=ROOT, capture=True).stdout.strip()
        git("remote", "set-url", "origin", origin, cwd=clone)
        copy_auth(clone)
        fetch = git("fetch", "--prune", "origin",
                    "+refs/heads/*:refs/remotes/origin/*",
                    cwd=clone, capture=True, check=False)
        if fetch.returncode:
            raise RuntimeError(f"Authentication/fetch failed: {fetch.stderr.strip()}")
        git("config", "user.name", "github-actions[bot]", cwd=clone)
        git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com", cwd=clone)
        git("config", "core.filemode", "false", cwd=clone)
        refs = [ref for build in builds
                if (ref := prepare_commit(clone, build, sources[build.branch]))]
        if not refs:
            print("No binary branch updates are required")
        elif dry_run:
            print("Dry run prepared: " + ", ".join(ref.split(":", 1)[1] for ref in refs))
        else:
            push = git("push", "--atomic", "origin", *refs,
                       cwd=clone, capture=True, check=False)
            if push.returncode:
                raise RuntimeError(f"Atomic non-force push failed: {push.stderr.strip()}")


def main() -> None:
    args_parser = argparse.ArgumentParser()
    args_parser.add_argument("--dry-run", action="store_true")
    args_parser.add_argument("--discovery-only", action="store_true",
                             help="List candidate builds without downloading or pushing")
    args = args_parser.parse_args()
    builds, missing = discover_builds()
    for build in builds:
        print(f"Discovered {build.branch}: {build.archive} sha256={build.sha256}")
    for issue in missing:
        print(f"Not published: {issue}")
    if args.discovery_only:
        return
    if os.name != "nt":
        raise RuntimeError("Windows x64 smoke tests require a Windows runner")
    with tempfile.TemporaryDirectory(prefix="php-windows-download-") as temp:
        workspace = Path(temp)
        sources = {}
        for build in builds:
            print(f"Downloading {build.url}")
            sources[build.branch] = download_verify_extract(build, workspace)
            smoke_test(build, sources[build.branch])
        publish(builds, sources, args.dry_run)


if __name__ == "__main__":
    main()
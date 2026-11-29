#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Patch-queue tool for the vscodium-csharp fork.

The fork keeps no upstream source code. This tool does these steps:

1. Clone the upstream C# extension at the commit that ``upstream.json`` pins.
2. Apply the patch queue in ``patches/`` with ``git am``.
3. Apply the scripted transforms (``package.json`` branding, NetCoreDbg packages, overlay files).
4. Build and verify the VSIX packages.

It also exports edited patches and rebases the patch queue onto new upstream tags.
Run ``scripts/pq.py --help`` to see all commands. See ``docs/patch-queue.md`` for the workflow.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import Final, NotRequired, TypedDict, cast

type JsonValue = bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None
type JsonObject = dict[str, JsonValue]

ROOT: Final = Path(__file__).resolve().parent.parent
WORK_DIR: Final = ROOT / "vscode-csharp"
PATCHES_DIR: Final = ROOT / "patches"
OVERLAY_DIR: Final = ROOT / "overlay"
UPSTREAM_FILE: Final = ROOT / "upstream.json"
BRANDING_FILE: Final = ROOT / "branding.json"
NETCOREDBG_FILE: Final = ROOT / "netcoredbg.json"
README_FILE: Final = ROOT / "README.md"

UPSTREAM_REMOTE: Final = "upstream"
PATCH_BRANCH: Final = "pq/patches"
PATCH_GLOB: Final = "*.patch"
PENDING_REBASE_NAME: Final = "pq-pending-rebase.json"
# The tool path for the instructions that the tool prints. It works in all folders.
PQ_COMMAND: Final = str(Path(__file__).resolve())
# Lines that a diff adds when a file still contains merge conflict markers.
CONFLICT_MARKER_PATTERN: Final = re.compile(r"^\+(<{7} |>{7} |={7}$)")

# The patched packaging task reads the VSIX version from this environment variable.
VERSION_ENV: Final = "CSHARP_VSIX_VERSION"

# Identity for commits that git am and git rebase make when git has no identity (CI runners).
FALLBACK_COMMITTER: Final = {"GIT_COMMITTER_NAME": "pq", "GIT_COMMITTER_EMAIL": "pq@localhost"}

# Git settings that make exported patches the same on all machines.
STABLE_DIFF_CONFIG: Final = (
    "-c",
    "diff.mnemonicPrefix=false",
    "-c",
    "diff.noprefix=false",
    "-c",
    "diff.algorithm=myers",
)

# VS Code and Open VSX need versions with three numbers.
VERSION_PATTERN: Final = re.compile(r"^\d+\.\d+\.\d+$")

CHANNEL_RELEASE: Final = "release"
CHANNEL_PRERELEASE: Final = "prerelease"
TAG_PATTERNS: Final = {
    CHANNEL_RELEASE: re.compile(r"^v(\d+)\.(\d+)\.(\d+)$"),
    CHANNEL_PRERELEASE: re.compile(r"^v(\d+)\.(\d+)\.(\d+)-prerelease$"),
}

# Upstream extension ID. The transform replaces it with "<publisher>.csharp".
UPSTREAM_EXTENSION_ID_PATTERN: Final = re.compile(r"ms-dotnettools\.csharp(?![\w-])")
UPSTREAM_REMOTE_DEBUGGER_EXAMPLE: Final = "~/vsdbg/vsdbg"
DEBUGGER_PACKAGE_ID: Final = "Debugger"
NETCOREDBG_NAME: Final = "netcoredbg"
DEBUGGER_INSTALL_PATH: Final = ".debugger"

GITHUB_API: Final = "https://api.github.com"
GITHUB_RELEASES_PAGE_SIZE: Final = 30
HTTP_TIMEOUT_SECONDS: Final = 60
SHA256_PREFIX: Final = "sha256:"

# VS Code target platform names, mapped to the platform and architecture names that the
# C# extension package manager uses in package.json "runtimeDependencies".
VSCE_TARGETS: Final = {
    "win32-x64": ("win32", "x86_64"),
    "win32-arm64": ("win32", "arm64"),
    "linux-x64": ("linux", "x86_64"),
    "linux-arm64": ("linux", "arm64"),
    "alpine-x64": ("linux-musl", "x86_64"),
    "alpine-arm64": ("linux-musl", "arm64"),
    "darwin-x64": ("darwin", "x86_64"),
    "darwin-arm64": ("darwin", "arm64"),
}
PLATFORM_LABELS: Final = {"win32": "Windows", "linux": "Linux", "linux-musl": "Linux musl", "darwin": "macOS"}
ARCHITECTURE_LABELS: Final = {"x86_64": "x64", "arm64": "ARM64"}
WINDOWS_PLATFORM: Final = "win32"


class UpstreamPin(TypedDict):
    """The upstream commit that the patch queue applies to (``upstream.json``)."""

    repository: str
    channel: str
    tag: str
    commit: str


class Branding(TypedDict):
    """Fork identity that the transform writes into ``package.json`` (``branding.json``)."""

    publisher: str
    displayName: str
    description: str
    author: str
    repository: str
    remoteDebuggerPathExample: str


class NetcoredbgPackage(TypedDict):
    """One NetCoreDbg release asset for one platform (an item in ``netcoredbg.json``)."""

    platform: str
    architectures: list[str]
    asset: str
    release: NotRequired[str]
    url: NotRequired[str]
    sha256: NotRequired[str]


class NetcoredbgPin(TypedDict):
    """The NetCoreDbg release assets that the VSIX packages contain (``netcoredbg.json``)."""

    repository: str
    packages: list[NetcoredbgPackage]


class GithubAsset(TypedDict):
    """The fields of a GitHub release asset that this tool uses."""

    name: str
    browser_download_url: str
    digest: str | None


class GithubRelease(TypedDict):
    """The fields of a GitHub release that this tool uses."""

    tag_name: str
    draft: bool
    prerelease: bool
    assets: list[GithubAsset]


class PqError(Exception):
    """An error that stops the command. The message tells the user what to do."""


# --------------------------------------------------------------------------------------------
# General helpers
# --------------------------------------------------------------------------------------------


def log(message: str) -> None:
    """Write a progress message to standard error."""
    print(f"pq: {message}", file=sys.stderr, flush=True)


def run(
    command: list[str],
    cwd: Path = ROOT,
    env: dict[str, str] | None = None,
    capture: bool = False,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Run a command. Raise PqError if it fails and ``check`` is true."""
    full_env = {**os.environ, **(env or {})}
    result = subprocess.run(command, cwd=cwd, env=full_env, text=True, capture_output=capture, check=False)
    if check and result.returncode != 0:
        details = (result.stderr or "").strip() if capture else ""
        raise PqError(f"command failed ({result.returncode}): {' '.join(command)}\n{details}".rstrip())
    return result


def git(*args: str, capture: bool = True, check: bool = True, env: dict[str, str] | None = None) -> str:
    """Run git in the work clone and return its standard output without the last newline."""
    result = run(["git", *args], cwd=WORK_DIR, env=env, capture=capture, check=check)
    return (result.stdout or "").rstrip("\n")


def git_succeeds(*args: str) -> bool:
    """Return true if the git command succeeds in the work clone."""
    return run(["git", *args], cwd=WORK_DIR, capture=True, check=False).returncode == 0


def read_json(path: Path) -> JsonValue:
    """Read a JSON file."""
    try:
        return cast(JsonValue, json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError as error:
        raise PqError(f"file not found: {path}") from error


def write_json(path: Path, data: JsonValue, trailing_newline: bool = True) -> None:
    """Write a JSON file with two-space indentation, like npm and the upstream files."""
    text = json.dumps(data, indent=2, ensure_ascii=False)
    path.write_text(text + ("\n" if trailing_newline else ""), encoding="utf-8")


def require_keys(data: JsonValue, keys: tuple[str, ...], source: Path) -> JsonObject:
    """Make sure that ``data`` is an object that has string values for ``keys``."""
    if not isinstance(data, dict):
        raise PqError(f"{source.name}: the top level must be an object")
    for key in keys:
        if not isinstance(data.get(key), str):
            raise PqError(f"{source.name}: '{key}' must be a string")
    return data


def load_upstream() -> UpstreamPin:
    """Read and check ``upstream.json``."""
    data = require_keys(read_json(UPSTREAM_FILE), ("repository", "channel", "tag", "commit"), UPSTREAM_FILE)
    if data["channel"] not in TAG_PATTERNS:
        raise PqError(f"upstream.json: 'channel' must be one of {sorted(TAG_PATTERNS)}")
    return cast(UpstreamPin, data)


def load_branding() -> Branding:
    """Read and check ``branding.json``."""
    keys = tuple(Branding.__annotations__)
    return cast(Branding, require_keys(read_json(BRANDING_FILE), keys, BRANDING_FILE))


def load_netcoredbg() -> NetcoredbgPin:
    """Read and check ``netcoredbg.json``."""
    data = require_keys(read_json(NETCOREDBG_FILE), ("repository",), NETCOREDBG_FILE)
    packages = data.get("packages")
    if not isinstance(packages, list) or not packages:
        raise PqError("netcoredbg.json: 'packages' must be a list that is not empty")
    for package in packages:
        require_keys(package, ("platform", "asset"), NETCOREDBG_FILE)
    return cast(NetcoredbgPin, data)


def channel_of_tag(tag: str) -> str:
    """Return the channel of an upstream tag: 'release' or 'prerelease'."""
    for channel, pattern in TAG_PATTERNS.items():
        if pattern.match(tag):
            return channel
    raise PqError(f"tag '{tag}' is not a release tag (vX.Y.Z) or a prerelease tag (vX.Y.Z-prerelease)")


def version_from_tag(tag: str, channel: str) -> str:
    """Return the VSIX version (``X.Y.Z``) for an upstream tag of a channel."""
    match = TAG_PATTERNS[channel].match(tag)
    if match is None:
        raise PqError(f"tag '{tag}' is not a {channel} tag")
    return ".".join(match.groups())


def write_github_output(values: dict[str, str]) -> None:
    """Add step outputs for GitHub Actions. Do nothing outside GitHub Actions."""
    output_path = os.environ.get("GITHUB_OUTPUT")
    if not output_path:
        return
    with open(output_path, "a", encoding="utf-8") as output:
        for key, value in values.items():
            output.write(f"{key}={value}\n")


# --------------------------------------------------------------------------------------------
# Work clone helpers
# --------------------------------------------------------------------------------------------


def require_work_clone() -> None:
    """Make sure that the work clone exists."""
    if not (WORK_DIR / ".git").is_dir():
        raise PqError(f"no work clone at {WORK_DIR}. Run 'scripts/pq.py apply' first.")


def committer_env() -> dict[str, str]:
    """Return a committer identity for git if the work clone has no identity."""
    if git_succeeds("config", "user.email") and git_succeeds("config", "user.name"):
        return {}
    return dict(FALLBACK_COMMITTER)


def git_path_exists(name: str) -> bool:
    """Return true if a path inside the git directory of the work clone exists."""
    return (WORK_DIR / git("rev-parse", "--git-path", name)).exists()


def operation_in_progress() -> str | None:
    """Return 'am' or 'rebase' if git has an operation in progress in the work clone."""
    if git_path_exists("rebase-merge"):
        return "rebase"
    if git_path_exists("rebase-apply"):
        return "am" if git_path_exists("rebase-apply/applying") else "rebase"
    return None


def pending_rebase_path() -> Path:
    """Return the path of the file that records an unfinished ``pq rebase``."""
    return WORK_DIR / git("rev-parse", "--git-path", PENDING_REBASE_NAME)


def has_commit(revision: str) -> bool:
    """Return true if the work clone contains the commit."""
    return git_succeeds("cat-file", "-e", f"{revision}^{{commit}}")


def ensure_work_clone(repository: str) -> None:
    """Create the work clone if it does not exist, and set the upstream remote URL."""
    if not (WORK_DIR / ".git").is_dir():
        log(f"create work clone at {WORK_DIR}")
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        git("init", "--quiet")
        git("remote", "add", UPSTREAM_REMOTE, repository)
    else:
        git("remote", "set-url", UPSTREAM_REMOTE, repository)


def fetch_commit(commit: str, full: bool) -> None:
    """Fetch an upstream commit into the work clone if it is not there."""
    if full:
        log("fetch the full upstream history")
        unshallow = ["--unshallow"] if git("rev-parse", "--is-shallow-repository") == "true" else []
        git("fetch", "--tags", *unshallow, UPSTREAM_REMOTE, "+refs/heads/*:refs/remotes/upstream/*", capture=False)
    if not has_commit(commit):
        log(f"fetch upstream commit {commit[:12]}")
        git("fetch", "--depth", "1", "--no-tags", UPSTREAM_REMOTE, commit, capture=False)
    if not has_commit(commit):
        raise PqError(f"upstream commit {commit} is not available")


def resolve_remote_tag(repository: str, tag: str) -> str:
    """Return the commit that an upstream tag points to."""
    ref = f"refs/tags/{tag}"
    output = run(["git", "ls-remote", "--tags", repository, ref, f"{ref}^{{}}"], capture=True).stdout
    commits = {name: sha for sha, name in (line.split("\t", 1) for line in output.splitlines() if line)}
    commit = commits.get(f"{ref}^{{}}") or commits.get(ref)
    if commit is None:
        raise PqError(f"upstream has no tag '{tag}'")
    return commit


def list_patches() -> list[Path]:
    """Return the patch files in queue order."""
    return sorted(PATCHES_DIR.glob(PATCH_GLOB))


def tracked_changes() -> list[str]:
    """Return the tracked files that have changes in the work clone."""
    output = git("status", "--porcelain", "--untracked-files=no")
    return [line for line in output.splitlines() if line]


# --------------------------------------------------------------------------------------------
# Commands: status, fetch, apply, export, rebase
# --------------------------------------------------------------------------------------------


def command_status(_args: argparse.Namespace) -> None:
    """Show the upstream pin, the patch queue and the state of the work clone."""
    pin = load_upstream()
    print(f"upstream:  {pin['repository']}")
    print(f"channel:   {pin['channel']}")
    print(f"tag:       {pin['tag']} ({pin['commit'][:12]})")
    print(f"version:   {version_from_tag(pin['tag'], pin['channel'])}")
    print(f"patches:   {len(list_patches())}")
    for patch in list_patches():
        print(f"           {patch.name}")
    if not (WORK_DIR / ".git").is_dir():
        print("work tree: none (run 'scripts/pq.py apply')")
        return
    branch = git("branch", "--show-current") or "(detached)"
    on_top = git_succeeds("merge-base", "--is-ancestor", pin["commit"], "HEAD")
    queue = git("rev-list", "--count", f"{pin['commit']}..HEAD") if on_top else "?"
    print(f"work tree: {WORK_DIR} on {branch}, {queue} commits on top of the pin")
    print(f"changes:   {len(tracked_changes())} tracked files changed")
    operation = operation_in_progress()
    if operation:
        print(f"busy:      git {operation} is in progress")


def command_fetch(args: argparse.Namespace) -> None:
    """Create or update the work clone, and fetch the pinned upstream commit."""
    pin = load_upstream()
    ensure_work_clone(pin["repository"])
    fetch_commit(pin["commit"], full=args.full)


def apply_patches(force: bool) -> None:
    """Reset the patch branch to the pinned commit and apply the patch queue."""
    pin = load_upstream()
    ensure_work_clone(pin["repository"])
    fetch_commit(pin["commit"], full=False)

    operation = operation_in_progress()
    if operation and not force:
        raise PqError(f"git {operation} is in progress in {WORK_DIR}. Finish it, or use --force.")
    if operation == "am":
        git("am", "--abort")
    elif operation == "rebase":
        git("rebase", "--abort")
    if tracked_changes() and not force:
        raise PqError(
            f"{WORK_DIR} has changes that are not committed (for example from 'transform').\n"
            "Commit them, or use --force to discard them."
        )

    git("checkout", "--quiet", "--force", "-B", PATCH_BRANCH, pin["commit"])
    patches = list_patches()
    log(f"apply {len(patches)} patches onto {pin['tag']}")
    if not patches:
        return
    env = committer_env()
    # --keep-cr: some upstream files (for example LICENSE.txt) have CRLF line endings, and
    # git am removes the CR characters from patches without this option.
    result = run(
        ["git", "am", "--3way", "--keep-cr", "--committer-date-is-author-date", *map(str, patches)],
        cwd=WORK_DIR,
        env=env,
        check=False,
    )
    if result.returncode != 0:
        raise PqError(
            "a patch did not apply. Resolve it in the work clone:\n"
            f"  cd {WORK_DIR}\n"
            "  # remove all conflict markers, then: git add <files> && git am --continue\n"
            f"  # when all patches are applied: {PQ_COMMAND} export"
        )


def command_apply(args: argparse.Namespace) -> None:
    """Apply the patch queue to the pinned upstream commit."""
    apply_patches(force=args.force)


def files_with_conflict_markers(base: str) -> list[str]:
    """Return the files to which the commits after ``base`` add merge conflict markers."""
    diff = git(*STABLE_DIFF_CONFIG, "diff", "--no-color", "--no-ext-diff", f"{base}..HEAD")
    files: list[str] = []
    current = ""
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            current = line.removeprefix("+++ b/")
        elif CONFLICT_MARKER_PATTERN.match(line) and current not in files:
            files.append(current)
    return files


def export_patches() -> None:
    """Write the commits on top of the pinned commit to ``patches/``."""
    require_work_clone()
    pin = load_upstream()
    if operation_in_progress():
        raise PqError("finish the git operation in the work clone before you export")
    if not git_succeeds("merge-base", "--is-ancestor", pin["commit"], "HEAD"):
        raise PqError(f"HEAD of {WORK_DIR} does not contain the pinned commit {pin['commit'][:12]}")
    count = int(git("rev-list", "--count", f"{pin['commit']}..HEAD"))
    if count == 0:
        raise PqError("there are no commits on top of the pinned commit")
    changes = tracked_changes()
    if changes:
        log(f"warning: {len(changes)} changed files are not committed and are not exported")
    marked = files_with_conflict_markers(pin["commit"])
    if marked:
        raise PqError(
            "the patch commits add conflict markers to these files. Fix the files and amend the commits:\n  "
            + "\n  ".join(marked)
        )

    for patch in list_patches():
        patch.unlink()
    PATCHES_DIR.mkdir(exist_ok=True)
    git(
        *STABLE_DIFF_CONFIG,
        "format-patch",
        "--quiet",
        "--zero-commit",
        "--no-signature",
        "--no-numbered",
        "--no-thread",
        "--full-index",
        "--binary",
        "--output-directory",
        str(PATCHES_DIR),
        f"{pin['commit']}..HEAD",
    )
    log(f"exported {count} patches to {PATCHES_DIR}")


def command_export(_args: argparse.Namespace) -> None:
    """Export the patch commits of the work clone to ``patches/``."""
    export_patches()


def finish_rebase(target_tag: str, target_commit: str) -> None:
    """Pin the new upstream tag and export the rebased patches."""
    pin = load_upstream()
    pin["channel"] = channel_of_tag(target_tag)
    pin["tag"] = target_tag
    pin["commit"] = target_commit
    write_json(UPSTREAM_FILE, cast(JsonValue, pin))
    pending_rebase_path().unlink(missing_ok=True)
    log(f"pinned {target_tag} ({target_commit[:12]}) in {UPSTREAM_FILE.name}")
    export_patches()


def read_pending_rebase() -> tuple[str, str]:
    """Return the target tag and commit of the unfinished ``pq rebase``."""
    path = pending_rebase_path()
    if not path.exists():
        raise PqError("no 'pq rebase' is in progress")
    data = require_keys(read_json(path), ("tag", "commit"), path)
    return cast(str, data["tag"]), cast(str, data["commit"])


def command_rebase(args: argparse.Namespace) -> None:
    """Move the patch queue to a new upstream tag."""
    if args.abort:
        require_work_clone()
        if operation_in_progress() == "rebase":
            git("rebase", "--abort")
        pending_rebase_path().unlink(missing_ok=True)
        log("rebase stopped; upstream.json and patches/ did not change")
        return

    if args.continue_:
        require_work_clone()
        tag, commit = read_pending_rebase()
        env = {**committer_env(), "GIT_EDITOR": "true"}
        if operation_in_progress() == "rebase":
            result = run(["git", "rebase", "--continue"], cwd=WORK_DIR, env=env, check=False)
            if result.returncode != 0:
                raise PqError(
                    f"the rebase stopped again. Resolve the conflict, then run '{PQ_COMMAND} rebase --continue'."
                )
        finish_rebase(tag, commit)
        return

    if not args.tag:
        raise PqError("give a tag, 'latest', --continue or --abort")
    pin = load_upstream()
    tag = latest_tag(pin["repository"], pin["channel"]) if args.tag == "latest" else args.tag
    if tag == pin["tag"]:
        log(f"the patch queue is already on {tag}")
        return
    channel_of_tag(tag)
    commit = resolve_remote_tag(pin["repository"], tag)

    # Apply the queue onto the old base first. Then git rebase can use real 3-way merges,
    # because every intermediate file version is in the work clone.
    apply_patches(force=args.force)
    fetch_commit(commit, full=False)
    write_json(pending_rebase_path(), {"tag": tag, "commit": commit})
    log(f"rebase the patch queue from {pin['tag']} onto {tag}")
    env = {**committer_env(), "GIT_EDITOR": "true"}
    result = run(
        ["git", "rebase", "--committer-date-is-author-date", "--onto", commit, pin["commit"], PATCH_BRANCH],
        cwd=WORK_DIR,
        env=env,
        check=False,
    )
    if result.returncode != 0:
        raise PqError(
            "the rebase has conflicts. Resolve them in the work clone:\n"
            f"  cd {WORK_DIR}\n"
            "  # remove all conflict markers, then: git add <files>\n"
            f"  {PQ_COMMAND} rebase --continue   # or: {PQ_COMMAND} rebase --abort"
        )
    finish_rebase(tag, commit)


# --------------------------------------------------------------------------------------------
# Commands: latest, version, targets
# --------------------------------------------------------------------------------------------


def latest_tag(repository: str, channel: str) -> str:
    """Return the newest upstream tag of a channel."""
    output = run(["git", "ls-remote", "--tags", "--refs", repository], capture=True).stdout
    pattern = TAG_PATTERNS[channel]
    versions: list[tuple[tuple[int, ...], str]] = []
    for line in output.splitlines():
        tag = line.split("\t", 1)[1].removeprefix("refs/tags/")
        match = pattern.match(tag)
        if match:
            versions.append((tuple(int(part) for part in match.groups()), tag))
    if not versions:
        raise PqError(f"upstream has no {channel} tags")
    return max(versions)[1]


def command_latest(args: argparse.Namespace) -> None:
    """Show the newest upstream tag, and if it is newer than the pinned tag."""
    pin = load_upstream()
    channel = args.channel or pin["channel"]
    tag = latest_tag(pin["repository"], channel)
    pinned = version_from_tag(pin["tag"], pin["channel"])
    newest = version_from_tag(tag, channel)
    is_newer = tuple(map(int, newest.split("."))) > tuple(map(int, pinned.split(".")))
    print(json.dumps({"pinned": pin["tag"], "latest": tag, "update": is_newer}))
    write_github_output({"pinned": pin["tag"], "latest": tag, "update": str(is_newer).lower()})


def command_version(args: argparse.Namespace) -> None:
    """Show the VSIX version that the pinned upstream tag gives, or the override version."""
    pin = load_upstream()
    version = args.override or version_from_tag(pin["tag"], pin["channel"])
    if not VERSION_PATTERN.match(version):
        raise PqError(f"the version must have the format X.Y.Z, not '{version}'")
    print(version)
    write_github_output(
        {"version": version, "tag": pin["tag"], "prerelease": str(pin["channel"] == CHANNEL_PRERELEASE).lower()}
    )


def release_targets(pin: NetcoredbgPin) -> list[str]:
    """Return the VS Code targets that have a NetCoreDbg package."""
    covered = {(package["platform"], arch) for package in pin["packages"] for arch in package["architectures"]}
    return [target for target, platform_arch in VSCE_TARGETS.items() if platform_arch in covered]


def command_targets(_args: argparse.Namespace) -> None:
    """Show the VS Code targets to build, as a JSON list."""
    targets = release_targets(load_netcoredbg())
    print(json.dumps(targets))
    write_github_output({"targets": json.dumps(targets)})


# --------------------------------------------------------------------------------------------
# Command: netcoredbg
# --------------------------------------------------------------------------------------------


def github_get(url: str) -> bytes:
    """Do a GET request to GitHub. Use GITHUB_TOKEN if it is set, to get a higher rate limit."""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "vscodium-csharp-pq"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
        return cast(bytes, response.read())


def asset_sha256(asset: GithubAsset) -> str:
    """Return the SHA-256 of a release asset. Download the asset if GitHub has no digest."""
    digest = asset.get("digest")
    if digest and digest.startswith(SHA256_PREFIX):
        return digest.removeprefix(SHA256_PREFIX)
    log(f"download {asset['name']} to calculate its SHA-256")
    return hashlib.sha256(github_get(asset["browser_download_url"])).hexdigest()


def command_netcoredbg(args: argparse.Namespace) -> None:
    """Show the NetCoreDbg packages, or update them to the newest releases."""
    pin = load_netcoredbg()
    if args.update:
        url = f"{GITHUB_API}/repos/{pin['repository']}/releases?per_page={GITHUB_RELEASES_PAGE_SIZE}"
        releases = cast(list[GithubRelease], json.loads(github_get(url)))
        stable = [release for release in releases if not release["draft"] and not release["prerelease"]]
        for package in pin["packages"]:
            # GitHub returns the newest release first. Use the newest release that has the asset,
            # because some releases do not have all platforms.
            found = next(
                (
                    (release, asset)
                    for release in stable
                    for asset in release["assets"]
                    if asset["name"] == package["asset"]
                ),
                None,
            )
            if found is None:
                raise PqError(f"no NetCoreDbg release has the asset {package['asset']}")
            release, asset = found
            package["release"] = release["tag_name"]
            package["url"] = asset["browser_download_url"]
            package["sha256"] = asset_sha256(asset)
        write_json(NETCOREDBG_FILE, cast(JsonValue, pin))
        log(f"updated {NETCOREDBG_FILE.name}")
    for package in pin["packages"]:
        architectures = ",".join(package["architectures"])
        print(f"{package['platform']:<11} {architectures:<13} {package.get('release', '?'):<12} {package['asset']}")


# --------------------------------------------------------------------------------------------
# Command: transform
# --------------------------------------------------------------------------------------------


def netcoredbg_runtime_dependencies(pin: NetcoredbgPin) -> list[JsonValue]:
    """Return the package.json "runtimeDependencies" items that install NetCoreDbg."""
    items: list[JsonValue] = []
    for package in pin["packages"]:
        if not all(key in package for key in ("release", "url", "sha256")):
            raise PqError("netcoredbg.json is not resolved. Run 'scripts/pq.py netcoredbg --update'.")
        is_windows = package["platform"] == WINDOWS_PLATFORM
        executable = f"{NETCOREDBG_NAME}.exe" if is_windows else NETCOREDBG_NAME
        architectures = ", ".join(ARCHITECTURE_LABELS[arch] for arch in package["architectures"])
        item: JsonObject = {
            "id": DEBUGGER_PACKAGE_ID,
            "description": (
                f"NetCoreDbg {package['release']} ({PLATFORM_LABELS[package['platform']]} / {architectures})"
            ),
            "url": package["url"],
            "installPath": DEBUGGER_INSTALL_PATH,
            "platforms": [package["platform"]],
            "architectures": cast(JsonValue, package["architectures"]),
        }
        if not is_windows:
            item["binaries"] = [f"./{NETCOREDBG_NAME}/{NETCOREDBG_NAME}"]
        item["installTestPath"] = f"./{DEBUGGER_INSTALL_PATH}/{NETCOREDBG_NAME}/{executable}"
        item["integrity"] = package["sha256"].upper()
        items.append(item)
    return items


def replace_strings(value: JsonValue, replace: dict[re.Pattern[str], str]) -> JsonValue:
    """Return a copy of a JSON value with regular expression replacements in all strings."""
    if isinstance(value, str):
        for pattern, replacement in replace.items():
            value = pattern.sub(replacement, value)
        return value
    if isinstance(value, list):
        return [replace_strings(item, replace) for item in value]
    if isinstance(value, dict):
        return {key: replace_strings(item, replace) for key, item in value.items()}
    return value


def get_object(parent: JsonObject, key: str) -> JsonObject:
    """Return a child object of a JSON object. Raise PqError if it is not an object."""
    child = parent.get(key)
    if not isinstance(child, dict):
        raise PqError(f"package.json: '{key}' is not an object. Upstream changed the file format.")
    return child


def transform_package_json(package: JsonObject, branding: Branding, netcoredbg: NetcoredbgPin) -> JsonObject:
    """Return package.json with the fork identity and the NetCoreDbg packages."""
    repository = branding["repository"]
    package = cast(
        JsonObject,
        replace_strings(
            package,
            {
                UPSTREAM_EXTENSION_ID_PATTERN: f"{branding['publisher']}.csharp",
                re.compile(re.escape(UPSTREAM_REMOTE_DEBUGGER_EXAMPLE)): branding["remoteDebuggerPathExample"],
            },
        ),
    )
    package["publisher"] = branding["publisher"]
    package["displayName"] = branding["displayName"]
    package["description"] = branding["description"]
    package["author"] = branding["author"]
    package["qna"] = f"{repository}/issues"
    get_object(package, "bugs")["url"] = f"{repository}/issues"
    get_object(package, "repository")["url"] = repository

    dependencies = package.get("runtimeDependencies")
    if not isinstance(dependencies, list):
        raise PqError("package.json: 'runtimeDependencies' is not a list. Upstream changed the file format.")
    positions = [
        index
        for index, item in enumerate(dependencies)
        if isinstance(item, dict) and item.get("id") == DEBUGGER_PACKAGE_ID
    ]
    if not positions:
        raise PqError("package.json: no 'Debugger' runtime dependencies. Upstream changed the debugger packages.")
    kept = [item for index, item in enumerate(dependencies) if index not in positions]
    kept[positions[0] : positions[0]] = netcoredbg_runtime_dependencies(netcoredbg)
    package["runtimeDependencies"] = kept
    return package


def copy_overlay() -> list[Path]:
    """Copy the overlay files and the fork README into the work clone."""
    copied: list[Path] = []
    for source in sorted(OVERLAY_DIR.rglob("*")):
        if source.is_file():
            target = WORK_DIR / source.relative_to(OVERLAY_DIR)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            copied.append(target)
    shutil.copyfile(README_FILE, WORK_DIR / README_FILE.name)
    copied.append(WORK_DIR / README_FILE.name)
    return copied


def run_transforms() -> None:
    """Apply the scripted changes to the work clone. The changes stay uncommitted."""
    require_work_clone()
    package_path = WORK_DIR / "package.json"
    original = package_path.read_text(encoding="utf-8")
    package = read_json(package_path)
    if not isinstance(package, dict):
        raise PqError("package.json: the top level must be an object")
    package = transform_package_json(package, load_branding(), load_netcoredbg())
    text = json.dumps(package, ensure_ascii=False)
    if "vsdbg-ui" in text:
        raise PqError("package.json still refers to vsdbg-ui after the transform")
    write_json(package_path, package, trailing_newline=original.endswith("\n"))
    log("transformed package.json")
    for path in copy_overlay():
        log(f"copied {path.relative_to(WORK_DIR)}")


def command_transform(_args: argparse.Namespace) -> None:
    """Apply the scripted changes (package.json and overlay files) to the work clone."""
    run_transforms()


def command_prepare(args: argparse.Namespace) -> None:
    """Apply the patch queue and the transforms. This makes a tree that is ready to build."""
    apply_patches(force=args.force)
    run_transforms()


# --------------------------------------------------------------------------------------------
# Commands: build, verify
# --------------------------------------------------------------------------------------------


def command_build(args: argparse.Namespace) -> None:
    """Install the npm dependencies and build the VSIX packages in the work clone."""
    require_work_clone()
    pin = load_upstream()
    targets = args.target or release_targets(load_netcoredbg())
    unknown = sorted(set(targets) - set(VSCE_TARGETS))
    if unknown:
        raise PqError(f"unknown targets: {', '.join(unknown)}")
    if not args.skip_install:
        run(["npm", "ci"], cwd=WORK_DIR)
    command = ["npm", "run", "vsix:release:package", "--"]
    for target in targets:
        command += ["--target", target]
    if pin["channel"] == CHANNEL_PRERELEASE:
        command.append("--prerelease")
    version = args.version or version_from_tag(pin["tag"], pin["channel"])
    log(f"build {version} for {', '.join(targets)}")
    run(command, cwd=WORK_DIR, env={VERSION_ENV: version})


def read_vsix_text(archive: zipfile.ZipFile, name: str) -> str:
    """Read a text file from a VSIX archive."""
    try:
        return archive.read(name).decode("utf-8")
    except KeyError as error:
        raise PqError(f"{archive.filename}: no {name}") from error


def verify_vsix(path: Path, branding: Branding, version: str | None) -> list[str]:
    """Return the problems in a VSIX package. An empty list means that the package is good."""
    problems: list[str] = []
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        package = json.loads(read_vsix_text(archive, "extension/package.json"))
        manifest = read_vsix_text(archive, "extension.vsixmanifest")
    if package.get("publisher") != branding["publisher"]:
        problems.append(f"publisher is {package.get('publisher')!r}, not {branding['publisher']!r}")
    if version and package.get("version") != version:
        problems.append(f"version is {package.get('version')!r}, not {version!r}")
    match = re.search(r'TargetPlatform="([^"]+)"', manifest)
    target = match.group(1) if match else None
    if target is None:
        problems.append("the manifest has no target platform")
    executable = f"{NETCOREDBG_NAME}.exe" if target and target.startswith(WINDOWS_PLATFORM) else NETCOREDBG_NAME
    debugger = f"extension/{DEBUGGER_INSTALL_PATH}/{NETCOREDBG_NAME}/{executable}"
    if debugger not in names:
        problems.append(f"no {debugger}")
    if any("vsdbg" in name.rsplit("/", 1)[-1] for name in names):
        problems.append("contains vsdbg files")
    if UPSTREAM_EXTENSION_ID_PATTERN.search(json.dumps(package)):
        problems.append("package.json still contains the upstream extension ID")
    return problems


def command_verify(args: argparse.Namespace) -> None:
    """Check that VSIX packages contain NetCoreDbg and the fork identity."""
    branding = load_branding()
    failed = False
    for path in args.vsix:
        problems = verify_vsix(path, branding, args.version)
        for problem in problems:
            print(f"{path.name}: {problem}", file=sys.stderr)
        if not problems:
            print(f"{path.name}: OK")
        failed = failed or bool(problems)
    if failed:
        raise PqError("one or more VSIX packages have problems")


# --------------------------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Make the command line parser."""
    parser = argparse.ArgumentParser(
        prog="pq", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    commands.add_parser("status", help="show the pin, the patches and the work clone").set_defaults(
        handler=command_status
    )

    fetch = commands.add_parser("fetch", help="create the work clone and fetch the pinned commit")
    fetch.add_argument("--full", action="store_true", help="fetch the full upstream history and tags")
    fetch.set_defaults(handler=command_fetch)

    for name, handler, text in (
        ("apply", command_apply, "apply the patch queue to the pinned commit"),
        ("prepare", command_prepare, "apply the patch queue and the transforms (use this before a build)"),
    ):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("--force", action="store_true", help="discard changes in the work clone")
        sub.set_defaults(handler=handler)

    commands.add_parser("transform", help="apply the package.json and overlay changes").set_defaults(
        handler=command_transform
    )
    commands.add_parser("export", help="write the work clone commits to patches/").set_defaults(handler=command_export)

    rebase = commands.add_parser("rebase", help="move the patch queue to a new upstream tag")
    rebase.add_argument("tag", nargs="?", help="the upstream tag, or 'latest'")
    rebase.add_argument("--continue", dest="continue_", action="store_true", help="continue after a conflict")
    rebase.add_argument("--abort", action="store_true", help="stop the rebase")
    rebase.add_argument("--force", action="store_true", help="discard changes in the work clone")
    rebase.set_defaults(handler=command_rebase)

    latest = commands.add_parser("latest", help="show the newest upstream tag")
    latest.add_argument("--channel", choices=sorted(TAG_PATTERNS), help="default: the channel in upstream.json")
    latest.set_defaults(handler=command_latest)

    version = commands.add_parser("version", help="show the VSIX version of the pinned tag")
    version.add_argument("--override", help="use this version (X.Y.Z), for example for a fork-only release")
    version.set_defaults(handler=command_version)
    commands.add_parser("targets", help="show the VS Code targets to build").set_defaults(handler=command_targets)

    netcoredbg = commands.add_parser("netcoredbg", help="show or update the NetCoreDbg packages")
    netcoredbg.add_argument("--update", action="store_true", help="use the newest NetCoreDbg releases")
    netcoredbg.set_defaults(handler=command_netcoredbg)

    build = commands.add_parser("build", help="build VSIX packages in the work clone")
    build.add_argument("--target", action="append", choices=sorted(VSCE_TARGETS), help="repeat for more targets")
    build.add_argument("--version", help="default: the version of the pinned tag")
    build.add_argument("--skip-install", action="store_true", help="do not run 'npm ci'")
    build.set_defaults(handler=command_build)

    verify = commands.add_parser("verify", help="check built VSIX packages")
    verify.add_argument("vsix", nargs="+", type=Path, help="VSIX files")
    verify.add_argument("--version", help="the version that the packages must have")
    verify.set_defaults(handler=command_verify)
    return parser


def main() -> int:
    """Run the command that the command line gives."""
    args = build_parser().parse_args()
    try:
        args.handler(args)
    except PqError as error:
        print(f"pq: error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

# Patch queue and build

This document is for maintainers of the fork. It tells you how the fork is built from the upstream [C# extension](https://github.com/dotnet/vscode-csharp), how to change the patches, and how the CI works. For the user documentation, see the [README](../README.md).

## Contents

- [Overview](#overview)
- [Repository layout](#repository-layout)
- [Requirements](#requirements)
- [Build on your computer](#build-on-your-computer)
- [The pq tool](#the-pq-tool)
- [Change a patch or add a patch](#change-a-patch-or-add-a-patch)
- [Update to a new upstream release](#update-to-a-new-upstream-release)
- [Update NetCoreDbg](#update-netcoredbg)
- [The patches](#the-patches)
- [The transforms](#the-transforms)
- [Versions](#versions)
- [Continuous integration](#continuous-integration)
- [Tests](#tests)

## Overview

The repository does not contain the upstream source code. It contains a queue of patches and the files that make the build:

```mermaid
flowchart LR
    pin["upstream.json<br/>(tag and commit)"] --> clone["vscode-csharp/<br/>work clone"]
    patches["patches/*.patch"] -->|git am| clone
    transforms["branding.json<br/>netcoredbg.json<br/>overlay/, README.md"] -->|pq transform| clone
    clone -->|npm ci<br/>vsix:release:package| vsix["VSIX for each target"]
    vsix -->|pq verify| release["GitHub release<br/>Open VSX"]
```

1. [`scripts/pq.py`](../scripts/pq.py) clones the upstream repository at the commit in [`upstream.json`](../upstream.json) into `vscode-csharp/`. This folder is in `.gitignore`.
2. It applies the patches in [`patches/`](../patches) with `git am`. Each patch becomes one commit on the branch `pq/patches` of the work clone.
3. It applies the transforms: changes that a script makes, because upstream changes those files in each release (see [The transforms](#the-transforms)). The transforms are not committed.
4. The upstream packaging task builds the VSIX packages, and `pq verify` checks them.

This is the patch-queue model that [VSCodium](https://github.com/VSCodium/vscodium) also uses: an upstream update is a rebase of a small queue, not a merge into a copy of the full source.

## Repository layout

| Path | Content |
| ---- | ------- |
| [`upstream.json`](../upstream.json) | The upstream repository, channel (`release` or `prerelease`), tag and commit. The update workflow changes it. |
| [`patches/`](../patches) | The patch queue, in `git format-patch` format. Apply order is the file name order. |
| [`branding.json`](../branding.json) | The fork identity that the transform writes into `package.json`. |
| [`netcoredbg.json`](../netcoredbg.json) | The NetCoreDbg release asset, URL and SHA-256 for each platform. |
| [`overlay/`](../overlay) | Files that replace upstream files (the icon and the runtime licenses). |
| [`README.md`](../README.md) | The repository README. The transform also copies it into the extension, so it is the Open VSX page. Use only absolute links in it. |
| [`scripts/pq.py`](../scripts/pq.py) | The patch-queue tool. |
| [`scripts/disable_official.py`](../scripts/disable_official.py) | A user tool that disables the official C# extension in VSCodium. |
| [`.github/workflows/`](../.github/workflows) | The CI workflows. See [Continuous integration](#continuous-integration). |
| `vscode-csharp/` | The work clone. It is not committed. |

## Requirements

- git 2.29 or newer.
- [uv](https://docs.astral.sh/uv/). The Python tools are uv scripts without dependencies, so `scripts/pq.py` runs directly.
- Node.js 24 with npm 11, the same as the upstream CI. npm 12 blocks the remote tarball dependency of upstream (`microsoft.aspnetcore.razor.vscode`) and dependency install scripts by default, so `npm ci` fails with npm 12.
- The .NET SDK version in `vscode-csharp/msbuild/global.json` (now .NET 10). `npm ci` and the packaging task use `dotnet restore` to get the Roslyn server from NuGet.

## Build on your computer

```bash
scripts/pq.py prepare                       # clone, apply the patches and the transforms
scripts/pq.py build --target linux-x64      # npm ci, then build vsix/csharp-linux-x64-<version>.vsix
scripts/pq.py verify vscode-csharp/vsix/*.vsix
```

Without `--target`, `build` builds all targets that have a NetCoreDbg package (`scripts/pq.py targets` shows them). Use `--skip-install` to not run `npm ci` again.

To test the package, run **Extensions: Install from VSIX...** in VSCodium, or:

```bash
codium --install-extension vscode-csharp/vsix/csharp-linux-x64-<version>.vsix
```

## The pq tool

Run `scripts/pq.py <command> --help` for the options of a command.

| Command | What it does |
| ------- | ------------ |
| `status` | Shows the pin, the patches and the state of the work clone. |
| `fetch [--full]` | Makes the work clone and fetches the pinned commit. `--full` fetches all upstream history and tags (for `git log` and `git blame`). |
| `apply [--force]` | Resets `pq/patches` to the pinned commit and applies the patches. `--force` discards changes in the work clone. |
| `transform` | Applies the transforms to the work clone. |
| `prepare [--force]` | `apply`, then `transform`. Use it before a build. |
| `export` | Writes the commits on top of the pinned commit to `patches/`. It refuses commits that contain conflict markers. |
| `rebase <tag>` / `rebase latest` | Moves the patch queue to another upstream tag. Then it changes `upstream.json` and runs `export`. |
| `rebase --continue` / `rebase --abort` | Continues or stops a rebase after a conflict. |
| `latest [--channel]` | Shows the newest upstream tag, and if it is newer than the pin. |
| `version [--override X.Y.Z]` | Shows the VSIX version. |
| `targets` | Shows the VS Code targets to build, as JSON. |
| `netcoredbg [--update]` | Shows the NetCoreDbg packages, or gets the newest releases. |
| `build [--target T] [--version V]` | Builds VSIX packages in the work clone. |
| `verify <vsix>... [--version V]` | Checks the publisher, the version, the NetCoreDbg executable and the absence of vsdbg in VSIX packages. |

The commands also write GitHub Actions step outputs when `GITHUB_OUTPUT` is set.

## Change a patch or add a patch

The patches are the commits on top of the pinned commit in the work clone. Change them with usual git commands, then export them:

```bash
scripts/pq.py apply --force
cd vscode-csharp

# Add a patch: make a commit.
git commit -am "area: what the change does"

# Change a patch: make a fixup commit, then squash it into the patch.
git commit -a --fixup=<commit of the patch>
git rebase -i --autosquash 87fca8f19e80    # the pinned commit from upstream.json

cd ..
scripts/pq.py export
git add patches && git commit -m "Change the debugger patch"
```

Rules for patches:

- Keep the changes to upstream files small. Put new code in new files (for example `src/coreclrDebug/netcoredbg.ts`), because new files never cause conflicts.
- Mark changes in upstream files with a `vscodium-csharp:` comment, so they are easy to find in a conflict.
- New files start with `/* eslint-disable header/header */`, because the upstream lint rule requires a Microsoft copyright header.
- Run the upstream checks before you export: `npx prettier --check <files>`, `npx eslint <files>`, `npx tsc -p tsconfig.json --noEmit`, and the unit tests (see [Tests](#tests)).
- Do not commit the changes of the transforms. `pq transform` changes `package.json`, `README.md`, the icon and the license. Run `pq apply --force` to remove them before you make commits.

## Update to a new upstream release

The update workflow does this each day. To do it on your computer:

```bash
scripts/pq.py latest                  # shows the newest tag of the pinned channel
scripts/pq.py rebase latest --force   # or: scripts/pq.py rebase v2.161.3
```

`rebase` applies the queue to the old base first, and then runs `git rebase --onto <new> <old>`. Thus git can use real 3-way merges for every patch. If a patch has a conflict, the rebase stops:

```bash
cd vscode-csharp
git status                            # shows the files with conflicts
# Edit the files and remove all conflict markers. Then:
git add <files>
../scripts/pq.py rebase --continue    # or: ../scripts/pq.py rebase --abort
```

When the rebase is complete, the tool writes the new tag and commit to `upstream.json` and exports the patches. Build and test (see [Build on your computer](#build-on-your-computer)), then commit `upstream.json` and `patches/`. A push to `main` starts the build workflow. Then start the release workflow manually.

To use the upstream prerelease channel (versions such as `11.9.41`), rebase to a prerelease tag. For example: `scripts/pq.py rebase v11.9.41-prerelease`. The tool changes `channel` in `upstream.json`. Then `rebase latest` and the update workflow follow the prerelease tags, and the release workflow marks the releases as pre-releases.

## Update NetCoreDbg

```bash
scripts/pq.py netcoredbg --update
```

For each item in `netcoredbg.json`, the tool uses the newest NetCoreDbg release that contains the asset. Some releases do not have all platforms. For example, 3.2.0 has no macOS x64 asset, so macOS x64 uses 3.1.3. The SHA-256 comes from the GitHub release data. The package manager of the extension checks it (as `integrity`) when it downloads the debugger.

To add a platform, add an item with `platform`, `architectures` and `asset`, then run the update. The platform and architecture names are the names that `runtimeDependencies` in `package.json` uses (`win32`, `darwin`, `linux`, `linux-musl`; `x86_64`, `arm64`). `pq targets` then includes the new VS Code target.

## The patches

| Patch | Change |
| ----- | ------ |
| `0001-debugger-start-NetCoreDbg-instead-of-vsdbg` | The debug adapter factory starts `.debugger/netcoredbg/netcoredbg --interpreter=vscode`. With `pipeTransport`, it starts the pipe program with the remote debugger command. New code is in `src/coreclrDebug/netcoredbg.ts`. |
| `0002-packageManager-install-.tar.gz-runtime-dependencies` | Installs `.tar.gz` packages (NetCoreDbg for Linux and macOS) with Node.js `zlib` and a small tar reader. No new npm dependency. |
| `0003-telemetry-never-send-telemetry` | Replaces the telemetry reporter with a reporter that does nothing. |
| `0004-branding-use-the-fork-extension-ID` | Sets `CSharpExtensionId` to `blipk.csharp`. Change it if `publisher` in `branding.json` changes. |
| `0005-licenses-add-the-fork-copyright-and-remove-the-vsdbg` | Adds the fork copyright to `LICENSE.txt` and removes the vsdbg license. |
| `0006-packaging-build-selected-targets-with-a-version-from` | `CSHARP_VSIX_VERSION` sets the VSIX version, and `--target` selects the targets. The CI builds a shallow clone, and nbgv cannot calculate a version from a shallow clone. |

## The transforms

`pq transform` changes files that upstream changes in almost every release. A text patch for these files would have a conflict in each release, so a script changes them:

- `package.json`:
  - `publisher`, `displayName`, `description`, `author` and the repository URLs from `branding.json`.
  - All `runtimeDependencies` with the ID `Debugger` (vsdbg) are replaced with the NetCoreDbg packages from `netcoredbg.json`.
  - Each `ms-dotnettools.csharp` ID becomes `<publisher>.csharp`. Other IDs, for example `ms-dotnettools.vscode-dotnet-runtime`, do not change.
  - The remote debugger example path `~/vsdbg/vsdbg` becomes the path in `branding.json`.
- The files in `overlay/` replace the upstream files, and `README.md` replaces the upstream README.

The transform stops with an error if upstream changes the format of these parts (for example, if there are no `Debugger` packages). Then change the transform in `scripts/pq.py`.

## Versions

A release has the version of the upstream tag: upstream `v2.160.4` gives `2.160.4`, and `v11.9.41-prerelease` gives `11.9.41`. The GitHub release tag is `v<version>`.

Upstream increments the version for each release, so each upstream release gives a new fork version. A change in the fork only (for example a patch fix) ships with the next upstream release. If you must release it before that, start the release workflow with a `version` that upstream will not use. Open VSX does not accept a version two times.

## Continuous integration

| Workflow | Starts on | What it does |
| -------- | --------- | ------------ |
| [`build.yml`](../.github/workflows/build.yml) | Push to `main`, pull requests, manual start, and calls from the other workflows | Checks the Python tools, applies the queue, runs the unit tests, then builds and verifies one VSIX for each target in parallel. It uploads them as the artifacts `vsix-<target>`. |
| [`release.yml`](../.github/workflows/release.yml) | Manual start, and calls from `update-upstream.yml` | Runs `build.yml`, then makes or updates the GitHub release `v<version>` and publishes to Open VSX. |
| [`assign-issues.yml`](../.github/workflows/assign-issues.yml) | A new issue | Assigns the issue to the repository owner. |
| [`update-upstream.yml`](../.github/workflows/update-upstream.yml) | Each day at 03:17 UTC, and manual start | Rebases the queue onto the newest upstream tag and updates NetCoreDbg on the branch `update/upstream`. If the upstream tag changed, it runs `release.yml`. If only NetCoreDbg changed, it runs `build.yml`. Then it moves `main` to the tested commit. If the patches do not apply, it opens an issue. |

How a new upstream release gets to Open VSX:

1. Upstream makes a release tag, for example `v2.161.3`. GitHub cannot start a workflow in this repository from an event in the upstream repository, so the update workflow polls the upstream tags each day. A release is found in 24 hours or less. To start at once, run **Update upstream** manually in the Actions tab.
2. If the patches apply, the workflow builds, tests and releases without help.
3. If the patches do not apply, the workflow opens the issue "Patches do not apply to upstream `<tag>`". While that issue is open, the scheduled runs skip the tag and do not fail again. Fix the patches (see [Update to a new upstream release](#update-to-a-new-upstream-release)), then close the issue. A manual start always tries the tag again.

Settings:

- The secret `OPEN_VSX_TOKEN` must contain an Open VSX access token for the `blipk` namespace. Add it in **Settings > Secrets and variables > Actions**.
- GitHub disables scheduled workflows in a repository that has no activity for 60 days. Each scheduled run enables the update workflow again through the API to prevent this. If the schedule stops, enable the workflow again in the Actions tab.
- Pushes from the workflows use `GITHUB_TOKEN`, so they do not start other workflows. The update workflow calls the build and release workflows directly.

## Tests

| Test | Command (in `vscode-csharp/`) | What it tests |
| ---- | ----------------------------- | ------------- |
| Upstream unit tests | `npm run test:unit` | Compile, lint, and the Roslyn, Razor and task unit tests. |
| OmniSharp unit tests | `npm run omnisharptest:unit` | Package manager and debugger units, with the fork tests: `test/omnisharp/omnisharpUnitTests/packages/tarGzInstaller.test.ts` (tar.gz extraction, binary modes, long names, path traversal, bad checksums) and `test/omnisharp/omnisharpUnitTests/coreclrDebug/netcoredbg.test.ts` (the local and `pipeTransport` debugger commands). |
| Package check | `scripts/pq.py verify <vsix>` (in the repository root) | The publisher, the version, the NetCoreDbg executable for the target, and no vsdbg files. |
| Python tools | `ruff check scripts/`, `ruff format --check scripts/`, `uvx mypy --strict scripts/` | Lint, format and types of the tools. |

The CI runs all of these. The upstream integration tests need Microsoft VS Code and C# Dev Kit, so the fork does not run them.

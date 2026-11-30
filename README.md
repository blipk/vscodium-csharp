# C# with NetCoreDbg

[![Open VSX version](https://img.shields.io/open-vsx/v/blipk/csharp?label=Open%20VSX)](https://open-vsx.org/extension/blipk/csharp)
[![Open VSX downloads](https://img.shields.io/open-vsx/dt/blipk/csharp)](https://open-vsx.org/extension/blipk/csharp)
[![GitHub release](https://img.shields.io/github/v/release/blipk/vscodium-csharp)](https://github.com/blipk/vscodium-csharp/releases/latest)
[![Build](https://github.com/blipk/vscodium-csharp/actions/workflows/build.yml/badge.svg)](https://github.com/blipk/vscodium-csharp/actions/workflows/build.yml)

### [➜ Install from Open VSX](https://open-vsx.org/extension/blipk/csharp)

[Download a VSIX](https://github.com/blipk/vscodium-csharp/releases/latest) · [Report a problem](https://github.com/blipk/vscodium-csharp/issues) · Extension ID: `blipk.csharp`

The official [C# extension](https://github.com/dotnet/vscode-csharp) for VS Code, with a debugger that you can use in [VSCodium](https://vscodium.com/) and other open-source builds of VS Code.

The debugger in the official C# extension (vsdbg) is [proprietary](https://aka.ms/VSCode-DotNet-DbgLicense). Its license permits it only in Microsoft builds of VS Code. This extension replaces vsdbg with Samsung's [MIT-licensed](https://github.com/Samsung/netcoredbg/blob/master/LICENSE) [NetCoreDbg](https://github.com/Samsung/netcoredbg). All the other parts are the same as in the official extension.

The extension is always up to date: a workflow looks for a new upstream release each day, applies the patches to it, and publishes the result.

## Features

- **All the language features of the official C# extension**: IntelliSense, navigation, refactoring, formatting and Razor support from the Roslyn language server.
- **.NET debugging with NetCoreDbg**: launch and attach configurations of type `coreclr`, breakpoints, stepping, variables and the debug console. NetCoreDbg is in the extension package, so you do not have to install it.
- **Remote debugging**: start NetCoreDbg on another computer or in a container with `pipeTransport`. See [Remote debugging](#remote-debugging).
- **No telemetry**: the extension does not send usage data.
- **Same versions as upstream**: each release is made from an upstream release and has the same version number. For example, 2.160.4 is made from upstream [v2.160.4](https://github.com/dotnet/vscode-csharp/releases/tag/v2.160.4). The upstream [changelog](https://github.com/dotnet/vscode-csharp/blob/main/CHANGELOG.md) shows the changes.

## Requirements

- VSCodium, or another build of VS Code, version 1.106 or newer.
- The [.NET SDK](https://dotnet.microsoft.com/download). Make sure that `dotnet --info` works in a terminal.
- The official C# extension (`ms-dotnettools.csharp`) must be disabled or uninstalled. The two extensions cannot be active at the same time.

The extension also needs the .NET Install Tool (`ms-dotnettools.vscode-dotnet-runtime`). VSCodium installs it from Open VSX with this extension.

## Install

### From Open VSX

Use this method to get updates automatically.

- In VSCodium, open the Extensions view (`Ctrl+Shift+X`), search for `blipk.csharp` or **C# with NetCoreDbg**, and click **Install**.
- Or, in a terminal: `codium --install-extension blipk.csharp`
- Or open the [Open VSX page](https://open-vsx.org/extension/blipk/csharp).

### From a VSIX file

1. Download the file for your platform from the [latest release](https://github.com/blipk/vscodium-csharp/releases/latest):

   | Platform              | File                                 | NetCoreDbg build                    |
   | --------------------- | ------------------------------------ | ----------------------------------- |
   | Linux x64             | `csharp-linux-x64-<version>.vsix`    | Native                              |
   | Linux ARM64           | `csharp-linux-arm64-<version>.vsix`  | Native                              |
   | macOS Intel           | `csharp-darwin-x64-<version>.vsix`   | Native                              |
   | macOS Apple silicon   | `csharp-darwin-arm64-<version>.vsix` | Native                              |
   | Windows x64           | `csharp-win32-x64-<version>.vsix`    | Native                              |
   | Windows ARM64         | `csharp-win32-arm64-<version>.vsix`  | x64, which runs with x64 emulation  |

   NetCoreDbg has no build for Alpine Linux (musl), so there is no Alpine package.
2. Install the file. Use one of these methods:
   - Open the Command Palette (`Ctrl+Shift+P`), run **Extensions: Install from VSIX...**, and select the file.
   - In the Extensions view, click the `...` menu, click **Install from VSIX...**, and select the file.
   - In a terminal: `codium --install-extension csharp-linux-x64-<version>.vsix`

A VSIX file does not update automatically. To test the newest build before a release, download the `vsix-<platform>` artifact of the latest [Build workflow run](https://github.com/blipk/vscodium-csharp/actions/workflows/build.yml). You must sign in to GitHub to download artifacts.

## After installation

1. Disable the official C# extension. In the Extensions view, search for `@installed ms-dotnettools.csharp` and click **Disable** (or **Uninstall**). If other extensions depend on it (for example C# Dev Kit), VSCodium asks you to disable them too.
2. Run **Developer: Reload Window** from the Command Palette.

## Debug a project

1. Open the folder that contains your project (`.csproj`).
2. Make the debug configuration. Use one of these methods:
   - In the Run and Debug view (`Ctrl+Shift+D`), click **create a launch.json file**, select **.NET 5+ and .NET Core**, and then select your project.
   - Or run **.NET: Generate Assets for Build and Debug** from the Command Palette. This makes `.vscode/launch.json` and `.vscode/tasks.json` with a `build` task.
3. Press `F5`. The extension builds the project and starts NetCoreDbg.

To attach to a running .NET process, run **Debug: Attach to a .NET 5+ or .NET Core process** from the Command Palette.

A `.vscode/launch.json` that you write yourself can look like this:

```jsonc
{
    "version": "0.2.0",
    "configurations": [
        {
            "name": ".NET Launch",
            "type": "coreclr",
            "request": "launch",
            "preLaunchTask": "build",
            "program": "${workspaceFolder}/bin/Debug/net10.0/MyApp.dll",
            "args": [],
            "cwd": "${workspaceFolder}",
            "stopAtEntry": false
        },
        {
            "name": ".NET Attach",
            "type": "coreclr",
            "request": "attach"
        }
    ]
}
```

`preLaunchTask` refers to a task with the label `build` in `.vscode/tasks.json`. Change `net10.0` and `MyApp.dll` to the target framework and the assembly name of your project.

## Remote debugging

With `pipeTransport`, VS Code starts a pipe program (for example `ssh` or `docker`), and the pipe program starts NetCoreDbg on the other computer. Install NetCoreDbg on that computer first.

```jsonc
{
    "name": ".NET Remote Launch",
    "type": "coreclr",
    "request": "launch",
    "program": "/home/user/app/bin/Debug/net10.0/app.dll",
    "cwd": "/home/user/app",
    "pipeTransport": {
        "pipeProgram": "ssh",
        "pipeArgs": ["-T", "user@remote-host"],
        "debuggerPath": "/usr/bin/netcoredbg"
    }
}
```

- `debuggerPath` is the NetCoreDbg path on the other computer. The default is `netcoredbg`.
- The extension adds `debuggerPath --interpreter=vscode` after the last item of `pipeArgs`. If an item of `pipeArgs` contains `${debuggerCommand}`, the debugger command replaces that text, for example `"pipeArgs": ["exec", "-i", "my-container", "sh", "-c", "${debuggerCommand}"]`.
- `pipeCwd` and `pipeEnv` set the working directory and the environment of the pipe program.

## Extensions that need the official C# extension

Some extensions (for example C# Dev Kit) declare the official C# extension as a dependency, so VSCodium disables them when the official extension is disabled. Most of these extensions also have licenses that permit them only in Microsoft builds of VS Code.

The script [`disable_official.py`](https://github.com/blipk/vscodium-csharp/blob/main/scripts/disable_official.py) changes the extensions in `~/.vscode-oss/extensions`:

- It removes `ms-dotnettools.csharp` and `blipk.csharp` from the dependencies of the other installed extensions.
- It removes the official C# extension from the list of installed extensions.

Close VSCodium, then run it with [uv](https://docs.astral.sh/uv/) (`uv run disable_official.py`) or with Python 3.12 or newer (`python3 disable_official.py`). An update of a changed extension restores its dependencies, so run the script again after updates. To undo the changes, reinstall the changed extensions and the official C# extension.

## Troubleshooting

- **"An error occurred during installation of the .NET Debugger"**: the package does not contain a debugger for your computer. Install the VSIX file for your platform (see [From a VSIX file](#from-a-vsix-file)).
- **"The .NET SDK cannot be located"**: install the .NET SDK, make sure that `dotnet` is on your `PATH`, and reload the window.
- **Errors such as "command '...' already exists"**: the official C# extension is still active. Disable it (see [After installation](#after-installation)).
- **More information**: open the Output view (`Ctrl+Shift+U`) and select **C#**.

To report a problem, run **CSharp: Report an issue** from the Command Palette, or open an [issue](https://github.com/blipk/vscodium-csharp/issues). Report debugger problems that also occur with NetCoreDbg on the command line to the [NetCoreDbg project](https://github.com/Samsung/netcoredbg/issues).

## Known limitations

- NetCoreDbg debugs .NET (Core) applications. It does not debug .NET Framework (`clr`) or Mono applications.
- Some vsdbg options have no effect with NetCoreDbg, for example `symbolOptions`, `sourceLinkOptions` and `targetArchitecture`.

## How this extension is made

This repository does not contain a copy of the upstream source code. It contains a queue of patches, and CI applies them to each new upstream release:

1. A scheduled workflow looks for a new upstream release each day and moves the patches onto it.
2. The workflow builds and checks one package for each platform.
3. If all packages are good, the workflow publishes them to GitHub Releases and Open VSX.

[Patch queue and build documentation](https://github.com/blipk/vscodium-csharp/blob/main/docs/patch-queue.md) tells you how to build the extension, how to change a patch and how the CI works.

The patches started from the changes in [free-vscode-csharp](https://github.com/muhammadsammy/free-vscode-csharp).

## License

The code of this extension is available under the [MIT license](https://github.com/blipk/vscodium-csharp/blob/main/LICENSE.txt). The extension package contains other components with their own licenses. See `RuntimeLicenses/license.txt` in the package.

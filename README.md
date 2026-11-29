# C# with NetCoreDbg

The C# extension for [VSCodium](https://vscodium.com/) and other open-source builds of VS Code, with a debugger that you are permitted to use there.

The debugger of the official [C# extension](https://github.com/dotnet/vscode-csharp) (vsdbg) is [proprietary](https://aka.ms/VSCode-DotNet-DbgLicense). Its license permits it only in Microsoft builds of VS Code. This extension is the official C# extension with vsdbg replaced by Samsung's [MIT-licensed](https://github.com/Samsung/netcoredbg/blob/master/LICENSE) [NetCoreDbg](https://github.com/Samsung/netcoredbg).

## Features

- **All the language features of the official C# extension**: IntelliSense, navigation, refactoring, formatting and Razor support from the Roslyn language server.
- **.NET debugging with NetCoreDbg**: launch and attach configurations of type `coreclr`, breakpoints, stepping, variables and the debug console. NetCoreDbg is in the extension package, so you do not have to install it.
- **Remote debugging**: start NetCoreDbg on another computer or in a container with `pipeTransport`. See [Remote debugging](#remote-debugging).
- **No telemetry**: the extension does not send usage data.
- **Same versions as upstream**: each release is made from an upstream release and has the same version number. For example, 2.160.4 is made from upstream v2.160.4.

## Supported platforms

| Platform | Architectures      | NetCoreDbg build                                  |
| -------- | ------------------ | ------------------------------------------------- |
| Linux    | x64, ARM64         | Native                                            |
| macOS    | x64, Apple silicon | Native                                            |
| Windows  | x64, ARM64         | x64 (Windows on ARM64 runs it with x64 emulation) |

NetCoreDbg has no build for Alpine Linux (musl), so there is no Alpine package.

## Install

1. Disable or uninstall the official C# extension (`ms-dotnettools.csharp`). The two extensions cannot be active at the same time.
2. Install this extension:
   - From [Open VSX](https://open-vsx.org/extension/blipk/csharp): search for `blipk.csharp` in the Extensions view of VSCodium.
   - Or download the `.vsix` file for your platform from the [latest release](https://github.com/blipk/vscodium-csharp/releases/latest). Then open the Command Palette (`Ctrl+Shift+P`), run **Extensions: Install from VSIX...** and select the file.
3. Install the [.NET SDK](https://dotnet.microsoft.com/download) if it is not on your computer. The extension also installs the .NET Install Tool, which it needs.

## Start debugging

1. Open a folder that contains a C# project (`.csproj`).
2. In the Run and Debug view, click **create a launch.json file** and select **.NET 5+ and .NET Core**.
3. Press `F5`.

The extension starts the NetCoreDbg in its `.debugger/netcoredbg` folder for each debug session.

Other extensions that need the official C# extension, for example C# Dev Kit, do not work with this extension. C# Dev Kit is also licensed only for Microsoft builds of VS Code. The script [`scripts/disable_official.py`](https://github.com/blipk/vscodium-csharp/blob/main/scripts/disable_official.py) disables the official extension and removes it from the dependencies of the other installed extensions.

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

## Known limitations

- NetCoreDbg debugs .NET (Core) applications. It does not debug .NET Framework (`clr`) or Mono applications.
- Some vsdbg options have no effect with NetCoreDbg, for example `symbolOptions`, `sourceLinkOptions` and `targetArchitecture`.
- Report debugger problems that also occur with NetCoreDbg on the command line to the [NetCoreDbg project](https://github.com/Samsung/netcoredbg/issues). Report other problems of this extension [here](https://github.com/blipk/vscodium-csharp/issues).

## How this extension is made

This repository does not contain a copy of the upstream source code. It contains a queue of patches, and CI applies them to each new upstream release:

1. A scheduled workflow looks for a new upstream release each day and moves the patches onto it.
2. The workflow builds and checks one package for each platform.
3. If all packages are good, the workflow publishes them to GitHub Releases and Open VSX.

[Patch queue and build documentation](https://github.com/blipk/vscodium-csharp/blob/main/docs/patch-queue.md) tells you how to build the extension, how to change a patch and how the CI works.

The patches started from the changes in [free-vscode-csharp](https://github.com/muhammadsammy/free-vscode-csharp).

## License

The code of this extension is available under the [MIT license](https://github.com/blipk/vscodium-csharp/blob/main/LICENSE.txt). The extension package contains other components with their own licenses. See `RuntimeLicenses/license.txt` in the package.

# Contributing to Redroom

Thank you for your interest in contributing to **Redroom** (`v0.2.0` Beta, `MPL-2.0`). This guide covers repository hygiene, environment setup, verification commands, and pull request expectations.

---

## Community Standards & Clean-Room Policy

- **Code of Conduct:** All contributors and maintainers follow the [Contributor Covenant Code of Conduct](.github/CODE_OF_CONDUCT.md).
- **Clean-Room Rule:** Never commit compiled SDK assemblies (`Dev/lib/*.dll`, `*.xml`), Python virtual environments (`Dev/.venv/`), build caches (`Dev/.build_cache/`), local runtime `data/` or `logs/`, API keys, Discord webhooks, personal workstation paths, or copyrighted media files.
- **No Unbundled Proprietary Binaries:** Redroom invokes user-installed CLI tools (`MKVToolNix`, `FFmpeg`/`FFprobe`, `SubtitleEdit`, `Tesseract`, `MediaInfo`) as external subprocesses. Never commit third-party executables or proprietary SDK dependencies into source control.

---

## Prerequisites

- **OS:** Windows 10 or Windows 11 (`win-x64`)
- **Python:** **Python 3.12+** (tested on 3.12 and 3.13)
- **.NET SDK:** **.NET 8 SDK** (`8.0.x`, targeting `net8.0-windows`)
- **Optional Runtime Tools (for live media integration tests):** `MKVToolNix` (`mkvmerge`, `mkvextract`, `mkvinfo`), `FFmpeg`/`FFprobe`, `Tesseract`, and `SubtitleEdit`
- **IDE Workspace (Optional):** Open [`Dev/Redroom.code-workspace`](Dev/Redroom.code-workspace) in VS Code for preconfigured interpreter paths, exclusions, and build/test tasks.

---

## Acquiring the Pinned `Foundation` SDK (`Dev/lib/`)

Compiled `Foundation` SDK assemblies are excluded from Git. Before running `.NET` builds or Python tests that depend on `foundation_core`:

1. Check `sdkVersion` in [`Dev/suite.manifest.json`](Dev/suite.manifest.json) (`0.5.5`).
2. Download `Foundation-v0.5.5.zip` from [`StreamItAllGit/Foundation` Releases](https://github.com/StreamItAllGit/Foundation/releases).
3. Extract `Foundation.*.dll`, `Foundation.*.deps.json`, `foundation_core/`, `WebAssets/`, `tools/`, and `sdk-manifest.json` into `Dev/lib/`.

---

## Setting Up the Python `>= 3.12` Environment & Running Checks

Run all commands from the repository root (`APP_ISOLATED_TEST=1` ensures unit tests never mutate host directories, Start Menu shortcuts, or Registry keys):

```powershell
# 1. Create a virtual environment inside Dev\.venv
python -m venv Dev\.venv
Dev\.venv\Scripts\python.exe -m pip install --upgrade pip

# 2. Install core runtime dependencies (torch is NOT required) and dev tools
Dev\.venv\Scripts\pip.exe install -r Dev\requirements.txt
Dev\.venv\Scripts\pip.exe install ruff mypy pytest

# 3. Lint Python source and test suites
Dev\.venv\Scripts\python.exe -m ruff check Dev\redroom Dev\tests

# 4. Type-check extracted v0.2.0 modules
Dev\.venv\Scripts\python.exe -m mypy --config-file Dev\pyproject.toml `
  Dev\redroom\core\hashing.py `
  Dev\redroom\core\secrets_dpapi.py `
  Dev\redroom\core\settings_v2.py `
  Dev\redroom\core\quarantine_store.py `
  Dev\redroom\web\subpath_proxy.py

# 5. Run the isolated unittest suite
$env:APP_ISOLATED_TEST = "1"
$env:PYTHONPATH = "$PWD\Dev;$PWD\Dev\lib"
Dev\.venv\Scripts\python.exe -m unittest discover -s Dev\tests -p "test_*.py" -v
Remove-Item Env:APP_ISOLATED_TEST
Remove-Item Env:PYTHONPATH
```

### Building .NET Launcher & Installer (Zero Warnings Required)

```powershell
dotnet build Dev\launcher\Redroom.Launcher.csproj -c Release -warnaserror
dotnet build Dev\installer\Redroom.Installer.csproj -c Release -warnaserror
```

### Local Packaging Preview (Optional)

```powershell
# Stage Builds\v0.2.0\ and 8-file Releases\v0.2.0\ + Releases\Latest\ without code signing
powershell -NoProfile -ExecutionPolicy Bypass -File Dev\scripts\build_installer.ps1 -Version 0.2.0 -SkipSigning
```

---

## Coding & Pull Request Guidelines

- **Modular File Size Discipline:** Keep new Python and C# modules focused and concise (`<= 250–400` code-only lines target, `<= 600` maximum) with a 4-line `@module` / `@purpose` / `@depends-on` / `@exports` header. When modifying larger legacy modules, extract cohesive helpers rather than expanding monoliths.
- **Zero-Warning Policy:** Both `ruff check` and `.NET` builds (`-warnaserror`) must pass with zero errors or warnings. Do not introduce bare `except: pass` blocks; log structured diagnostics or use explicit `contextlib.suppress(...)` for benign OS cleanup races.
- **Clean-Room Examples & Tests:** Use neutral placeholders (`<SourceDir>`, `<ProcessedDir>`, `example.invalid`) and temporary directories in sample configs, documentation, and tests. Keep optional AI integrations behind `[project.optional-dependencies]` so core installs remain offline-ready and lightweight without `torch`.
- **Documentation Sync:** Update [`Dev/docs/`](Dev/docs/ARCHITECTURE.md) (`ARCHITECTURE.md`, `INTERFACES.md`, `USER_GUIDE.md`, `OPERATIONS.md`) and [`CHANGELOG.md`](CHANGELOG.md) (`## [Unreleased]`) when changing user-facing features, settings, or APIs.

---

## Submitting Changes

1. Open a [Bug Report](.github/ISSUE_TEMPLATE/bug_report.yml) or [Feature Request](.github/ISSUE_TEMPLATE/feature_request.yml) issue before beginning major changes.
2. Branch from `main`, add or update isolated `unittest` coverage in `Dev/tests/`, and confirm `ruff check`, `mypy`, `unittest`, and both `dotnet build` commands pass cleanly.
3. Open a pull request completing [`.github/PULL_REQUEST_TEMPLATE.md`](.github/PULL_REQUEST_TEMPLATE.md).

---

## License

By contributing to Redroom, you agree that your contributions are licensed under the **Mozilla Public License 2.0 (`MPL-2.0`)**. See [`LICENSE`](LICENSE) for full terms.

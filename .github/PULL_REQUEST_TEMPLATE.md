## Summary

<!-- Briefly describe what this pull request changes and why. -->

## Type of Change

- [ ] Bug fix (non-breaking change addressing an issue)
- [ ] New feature or module enhancement
- [ ] Web UI / PWA or suite subpath reverse-proxy update
- [ ] Installer, CI workflow, packaging, or documentation update

## Verification Checklist

- [ ] `ruff check Dev/redroom Dev/tests` passes with zero errors
- [ ] `mypy --config-file Dev/pyproject.toml` passes on extracted `v0.2.0` modules (`hashing.py`, `secrets_dpapi.py`, `settings_v2.py`, `quarantine_store.py`, `subpath_proxy.py`)
- [ ] `APP_ISOLATED_TEST=1` `python -m unittest discover -s Dev/tests -p "test_*.py" -v` passes
- [ ] `dotnet build Dev/launcher/Redroom.Launcher.csproj -c Release -warnaserror` and `dotnet build Dev/installer/Redroom.Installer.csproj -c Release -warnaserror` pass with zero warnings
- [ ] No compiled `Dev/lib/*.dll` / `*.xml`, `Dev/.venv/`, `Dev/.build_cache/`, `data/`, `logs/`, API keys, webhooks, or personal workstation paths are included
- [ ] Updated `Dev/docs/` manuals and `CHANGELOG.md` (`## [Unreleased]`) where user-facing behavior or interfaces changed

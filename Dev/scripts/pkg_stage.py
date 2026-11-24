# @module pkg_stage.py
# @purpose Stage PII-free Clean Release Root (Builds/v<Version>/), embedded Python 3.13 + cp313 site-packages, native Redroom.exe, and deterministic payload.zip.
# @inputs Dev/ source tree, Dev/launcher/, Dev/requirements.txt, Dev/docs/, Root Quartet (@depends-on tomllib, urllib.request, zipfile, hashlib)
# @outputs Staged Builds/v<Version>/ directory, app/python/, Redroom.exe, app/_build_meta.json, and payload.zip (@exports stage_clean_release_bundle, ensure_embedded_python_and_site_packages, create_deterministic_payload_zip, read_locked_version, derive_numeric_file_version)
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from datetime import datetime, timezone
from pathlib import Path

_SCRIPTS_SELF_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_SELF_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_SELF_DIR)

from pkg_docs import (  # noqa: E402
    FORBIDDEN_EXTENSIONS,
    SENSITIVE_PATTERNS,
    compile_user_guide_markdown,
    sanitize_doc_text,
)
from pkg_python_embed import (  # noqa: E402
    ARCHIVE_DIR as ARCHIVE_DIR,
    BUILDS_DIR as BUILDS_DIR,
    CACHE_ROOT as CACHE_ROOT,
    DEV_ROOT as DEV_ROOT,
    INSTALLER_CSPROJ as INSTALLER_CSPROJ,
    INSTALLER_DIR as INSTALLER_DIR,
    INSTALLER_MANIFEST_SRC as INSTALLER_MANIFEST_SRC,
    LAUNCHER_DIR as LAUNCHER_DIR,
    PROJECT_CONTAINER as PROJECT_CONTAINER,
    PYTHON_EMBED_FILENAME as PYTHON_EMBED_FILENAME,
    PYTHON_EMBED_URL as PYTHON_EMBED_URL,
    PYTHON_EMBED_VERSION as PYTHON_EMBED_VERSION,
    RELEASES_DIR as RELEASES_DIR,
    _patch_embed_pth as _patch_embed_pth,
    _resolve_pip_command as _resolve_pip_command,
    _scrub_site_packages_metadata as _scrub_site_packages_metadata,
    _smoke_test_embedded_python as _smoke_test_embedded_python,
    clean_dir as clean_dir,
    ensure_cp313_wheelhouse as ensure_cp313_wheelhouse,
    ensure_embedded_python_and_site_packages as ensure_embedded_python_and_site_packages,
    ensure_python_embed_zip as ensure_python_embed_zip,
    log as log,
    sha256_file as sha256_file,
)

DEV_ONLY_SCRIPTS = {
    "build_installer.ps1",
    "ReleaseHelpers.ps1",
    "pkg_docs.py",
    "pkg_python_embed.py",
    "pkg_stage.py",
    "pkg_release_archives.py",
    "pkg_release_bundle.py",
    "stage_git_scrub_dryrun.py",
    "run_stage2_sandbox_e2e.ps1",
    "stage2_e2e_helpers.py",
    "stage2_e2e_runner.py",
}

_SIGN_PS = (
    "$ErrorActionPreference='Stop';"
    "$e=$env:REDROOM_SIGN_EXE;"
    "$t=$env:REDROOM_SIGN_THUMBPRINT;"
    "$all=@(Get-ChildItem Cert:\\CurrentUser\\My,Cert:\\LocalMachine\\My -CodeSigningCert -EA SilentlyContinue | "
    "?{ $_.HasPrivateKey -and $_.NotAfter -gt (Get-Date) });"
    "$c=if($t){@($all | ?{ $_.Thumbprint -ieq $t })}else{"
    "@(@($all | ?{ (Test-Path \"Cert:\\CurrentUser\\Root\\$($_.Thumbprint)\") -or (Test-Path \"Cert:\\LocalMachine\\Root\\$($_.Thumbprint)\") }) + "
    "@($all | ?{ $_.Subject -match 'StreamItAll|Redroom' }) + $all) | Select-Object -Unique};"
    "if($c.Count -eq 0){ throw 'No valid code-signing certificate with private key found.' };"
    "$null=Set-AuthenticodeSignature -LiteralPath $e -Certificate $c[0] -HashAlgorithm SHA256;"
    "$v=Get-AuthenticodeSignature -LiteralPath $e;"
    "@{thumbprint=$c[0].Thumbprint;subject=$c[0].Subject;status=[string]$v.Status;status_message=[string]$v.StatusMessage} | ConvertTo-Json -Compress"
)


def _normalize_pep440(ver: str) -> str:
    v = re.sub(r"-alpha\.(\d+)", r"a\1", ver, flags=re.IGNORECASE)
    v = re.sub(r"-beta\.(\d+)", r"b\1", v, flags=re.IGNORECASE)
    v = re.sub(r"-rc\.(\d+)", r"rc\1", v, flags=re.IGNORECASE)
    v = re.sub(r"-hf\.(\d+)", r".post\1", v, flags=re.IGNORECASE)
    return v


def read_locked_version() -> str:
    """Read active Redroom version cleanly from pyproject.toml and redroom/__init__.py."""
    pyproject_data = tomllib.loads((DEV_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    pyproj_ver = str(pyproject_data["project"]["version"]).strip()

    init_text = (DEV_ROOT / "redroom" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', init_text)
    if not m:
        raise RuntimeError("Could not parse __version__ from Dev/redroom/__init__.py")
    init_ver = m.group(1).strip()

    if pyproj_ver != init_ver and _normalize_pep440(pyproj_ver) != _normalize_pep440(init_ver):
        raise RuntimeError(f"Version lockstep mismatch: pyproject.toml='{pyproj_ver}' vs __init__.py='{init_ver}'")
    return init_ver


def derive_numeric_file_version(semver: str) -> str:
    """Convert SemVer string into 4-part Windows AssemblyVersion / FileVersion string."""
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)(?:[-.][A-Za-z]+\.?(\d+))?(?:[-.][A-Za-z]+\.?(\d+))?", semver)
    if not m:
        return "0.2.0.0"
    major, minor, patch, raw_pre, raw_hf = (
        m.group(1),
        m.group(2),
        m.group(3),
        m.group(4) or "0",
        m.group(5) or "0",
    )
    pre_int = int(raw_pre) * 10 + int(raw_hf) if int(raw_hf) > 0 else int(raw_pre)
    if pre_int > 65535:
        pre_int = int(str(pre_int)[-4:])
    return f"{major}.{minor}.{patch}.{pre_int}"


def sign_executable(exe_path: Path, thumbprint: str = "") -> dict[str, str]:
    """Authenticode-sign an executable via PowerShell Set-AuthenticodeSignature."""
    env = os.environ.copy()
    env["REDROOM_SIGN_EXE"] = str(exe_path)
    env["REDROOM_SIGN_THUMBPRINT"] = thumbprint
    res = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", _SIGN_PS],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    if res.returncode != 0:
        raise RuntimeError(f"Authenticode signing failed ({res.returncode}): {res.stderr or res.stdout}")
    info = json.loads(res.stdout.strip().splitlines()[-1])
    log(f"Signed {exe_path.name} with '{info['subject']}' ({info['thumbprint']}) -> {info['status']}")
    return info


def build_launcher_executable(
    stage_dir: Path,
    version: str,
    *,
    test_automation: bool = False,
    skip_signing: bool = False,
    cert_thumbprint: str = "",
) -> Path:
    """Compile zero-PII Redroom.exe from temp copy into Builds/v<Version>/Redroom.exe."""
    file_ver = derive_numeric_file_version(version)
    with tempfile.TemporaryDirectory(prefix="redroom_launch_bld_") as tmp_str:
        tmp_root = Path(tmp_str)
        tmp_dev = tmp_root / "Dev"
        tmp_launcher = tmp_dev / "launcher"
        tmp_lib = tmp_dev / "lib"
        tmp_assets = tmp_dev / "redroom" / "assets"
        pub_out = tmp_root / "pub"

        shutil.copytree(
            LAUNCHER_DIR,
            tmp_launcher,
            ignore=shutil.ignore_patterns("bin", "obj", "*.pdb", "*.user"),
        )
        tmp_lib.mkdir(parents=True, exist_ok=True)
        for dll_name in ("Foundation.Core.dll", "Foundation.Launcher.dll"):
            src_dll = DEV_ROOT / "lib" / dll_name
            if not src_dll.exists():
                raise FileNotFoundError(
                    f"Missing Foundation SDK assembly '{src_dll}'. Run sync_foundation_sdk.py first."
                )
            shutil.copy2(src_dll, tmp_lib / dll_name)

        ico_src = DEV_ROOT / "redroom" / "assets" / "redroom.ico"
        if ico_src.exists():
            tmp_assets.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ico_src, tmp_assets / "redroom.ico")

        csproj_path = tmp_launcher / "Redroom.Launcher.csproj"
        cmd = [
            "dotnet",
            "publish",
            str(csproj_path),
            "-c",
            "Release",
            "-r",
            "win-x64",
            "--self-contained",
            "true",
            "-p:PublishSingleFile=true",
            "-p:Deterministic=true",
            "-p:ContinuousIntegrationBuild=true",
            "-p:DebugType=none",
            "-p:DebugSymbols=false",
            f"-p:LauncherVersion={version}",
            f"-p:LauncherFileVersion={file_ver}",
            "-warnaserror",
            "-o",
            str(pub_out),
        ]
        if test_automation:
            cmd.extend(["-p:RedroomTestAutomation=true", "-t:Rebuild,Publish"])
        res = subprocess.run(cmd, cwd=str(tmp_root), capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL)
        if res.returncode != 0:
            raise RuntimeError(f"Redroom.Launcher publish failed:\n{res.stdout}\n{res.stderr}")

        built_exe = pub_out / "Redroom.exe"
        if not built_exe.exists():
            raise FileNotFoundError(f"Expected launcher executable missing at '{built_exe}'.")
        dest_exe = stage_dir / "Redroom.exe"
        shutil.copy2(built_exe, dest_exe)

    if not skip_signing:
        sign_executable(dest_exe, thumbprint=cert_thumbprint)
    return dest_exe


def _copy_sanitized_scripts_dir(src_dir: Path, dst_dir: Path, skip_names: set[str]) -> None:
    dst_dir.mkdir(parents=True, exist_ok=True)
    for item in sorted(src_dir.iterdir()):
        if not item.is_file() or item.name in skip_names or item.suffix == ".pyc":
            continue
        if item.suffix.lower() in (".md", ".bat", ".py"):
            raw = item.read_text(encoding="utf-8")
            content = sanitize_doc_text(raw)
            if item.suffix.lower() == ".bat":
                content = re.sub(
                    r"(?i)C:[\\/]+Python3\d+[\\/]+python(?:w)?\.exe",
                    lambda _: r"%ROOT_DIR%\app\python\python.exe",
                    content,
                )
            (dst_dir / item.name).write_text(
                content,
                encoding="utf-8",
                newline="\r\n" if item.suffix.lower() == ".bat" else "\n",
            )
        else:
            shutil.copy2(item, dst_dir / item.name)


def stage_clean_release_bundle(
    version: str,
    skip_wheels: bool = False,
    *,
    include_test_automation: bool = False,
    skip_signing: bool = False,
    cert_thumbprint: str = "",
    stage_dir_override: Path | None = None,
) -> tuple[Path, int]:
    """Stage Clean Release Root (Builds/v<Version>/) with Redroom.exe, app/python/, app/LICENSE, and app/redroom/."""
    stage_name = f"v{version}-automation" if include_test_automation and stage_dir_override is None else f"v{version}"
    stage_dir = stage_dir_override if stage_dir_override is not None else (BUILDS_DIR / stage_name)
    clean_dir(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)
    app_dir = stage_dir / "app"
    app_dir.mkdir(parents=True, exist_ok=True)

    ignore_globs = ["__pycache__", "*.pyc", "*.pyo", "*.pdb"]
    if not include_test_automation:
        ignore_globs.append("_test_automation.py")

    shutil.copytree(
        DEV_ROOT / "redroom",
        app_dir / "redroom",
        ignore=shutil.ignore_patterns(*ignore_globs),
    )

    scripts_dst = stage_dir / "scripts"
    _copy_sanitized_scripts_dir(DEV_ROOT / "scripts", scripts_dst, DEV_ONLY_SCRIPTS)
    interactive_src = DEV_ROOT / "scripts" / "interactive"
    if interactive_src.is_dir():
        _copy_sanitized_scripts_dir(interactive_src, scripts_dst / "interactive", set())

    fc_src = DEV_ROOT / "lib" / "foundation_core"
    if fc_src.exists():
        shutil.copytree(
            fc_src,
            app_dir / "lib" / "foundation_core",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "*.pdb", "*.xml"),
        )
    for dll in sorted((DEV_ROOT / "lib").glob("Foundation.*.dll")):
        shutil.copy2(dll, app_dir / "lib" / dll.name)

    cfg_src = DEV_ROOT / "config"
    if cfg_src.is_dir():
        (app_dir / "config").mkdir(parents=True, exist_ok=True)
        for cfg_file in sorted(cfg_src.iterdir()):
            if cfg_file.is_file() and cfg_file.suffix.lower() not in FORBIDDEN_EXTENSIONS:
                cleaned_cfg = sanitize_doc_text(cfg_file.read_text(encoding="utf-8"))
                (app_dir / "config" / cfg_file.name).write_text(cleaned_cfg, encoding="utf-8", newline="\n")

    for manifest_name in ("pyproject.toml", "requirements.txt", "suite.manifest.json"):
        src_p = DEV_ROOT / manifest_name
        if src_p.exists():
            cleaned = sanitize_doc_text(src_p.read_text(encoding="utf-8"))
            (app_dir / manifest_name).write_text(cleaned, encoding="utf-8", newline="\n")

    license_src = PROJECT_CONTAINER / "LICENSE"
    if not license_src.exists():
        raise FileNotFoundError(f"Required license file missing at '{license_src}'.")
    shutil.copy2(license_src, app_dir / "LICENSE")

    docs_src = DEV_ROOT / "docs"
    if docs_src.is_dir():
        (app_dir / "docs").mkdir(parents=True, exist_ok=True)
        for flat_doc in sorted(docs_src.glob("*.md")):
            if flat_doc.is_file():
                cleaned_doc = sanitize_doc_text(flat_doc.read_text(encoding="utf-8"))
                (app_dir / "docs" / flat_doc.name).write_text(cleaned_doc, encoding="utf-8", newline="\n")

    (app_dir / "USER_GUIDE.md").write_text(compile_user_guide_markdown(), encoding="utf-8", newline="\n")
    interfaces_doc = DEV_ROOT / "docs" / "INTERFACES.md"
    if interfaces_doc.exists():
        (app_dir / "INTERFACES.md").write_text(
            sanitize_doc_text(interfaces_doc.read_text(encoding="utf-8")),
            encoding="utf-8",
            newline="\n",
        )

    for root_doc_name in ("README.md", "FEATURES.md", "ROADMAP.md", "CHANGELOG.md"):
        src_p = PROJECT_CONTAINER / root_doc_name
        if src_p.exists():
            cleaned = sanitize_doc_text(src_p.read_text(encoding="utf-8"))
            (app_dir / root_doc_name).write_text(cleaned, encoding="utf-8", newline="\n")

    build_meta = {
        "product": "Redroom",
        "version": version,
        "testAutomation": bool(include_test_automation),
        "pythonEmbedVersion": PYTHON_EMBED_VERSION,
        "builtAtUtc": datetime.now(timezone.utc).isoformat(),
    }
    (app_dir / "_build_meta.json").write_text(json.dumps(build_meta, indent=2) + "\n", encoding="utf-8")

    build_launcher_executable(
        stage_dir,
        version,
        test_automation=include_test_automation,
        skip_signing=skip_signing,
        cert_thumbprint=cert_thumbprint,
    )

    _, wheel_count = ensure_embedded_python_and_site_packages(app_dir, skip_wheels=skip_wheels)
    _smoke_test_embedded_python(stage_dir)
    for pycache in list(stage_dir.rglob("__pycache__")):
        clean_dir(pycache)
    audit_staging_directory(stage_dir, allow_test_automation=include_test_automation)
    log(
        f"Staged Clean Release Root at {stage_dir} "
        f"(embedded Python {PYTHON_EMBED_VERSION}, {wheel_count} cp313 wheel(s), 0 AGENTS.md, 0 PII)."
    )
    return stage_dir, wheel_count


def audit_staging_directory(stage_dir: Path, *, allow_test_automation: bool = False) -> None:
    """Validate Clean Release Root hygiene, zero AGENTS.md, app/LICENSE presence, and zero PII/secrets."""
    if not (stage_dir / "app" / "LICENSE").is_file():
        raise RuntimeError(f"Required app/LICENSE missing in staging directory '{stage_dir}'.")
    if not (stage_dir / "Redroom.exe").is_file():
        raise RuntimeError(f"Required root launcher Redroom.exe missing in '{stage_dir}'.")

    violations: list[str] = []
    local_user = os.environ.get("USERNAME", "").strip()
    user_rx = (
        re.compile(rf"(?i)C:[\\/]+Users[\\/]+{re.escape(local_user)}")
        if local_user
        else None
    )

    for f in sorted(stage_dir.rglob("*")):
        if not f.is_file():
            continue
        lower_name = f.name.lower()
        rel = f.relative_to(stage_dir)
        rel_posix = rel.as_posix()
        if lower_name == "agents.md":
            violations.append(f"AGENTS.md must not be staged in release bundle: {rel}")
            continue
        if f.parent == stage_dir and lower_name in {"license", "suite.manifest.json"}:
            violations.append(f"Loose root file forbidden outside app/: {rel}")
            continue
        if not allow_test_automation and lower_name == "_test_automation.py":
            violations.append(f"Test automation module forbidden in release staging: {rel}")
            continue
        is_allowed_secret_module = rel_posix == "app/redroom/core/secrets_dpapi.py" or rel_posix.startswith("app/python/Lib/site-packages/")
        if (
            lower_name == ".env"
            or ("secret" in lower_name and not is_allowed_secret_module)
            or lower_name.startswith("oauth_creds")
            or f.suffix.lower() in FORBIDDEN_EXTENSIONS
        ):
            violations.append(f"Forbidden file in staging: {rel}")
            continue

        is_third_party_binary = rel_posix.startswith("app/python/Lib/site-packages/") and f.suffix.lower() in {".pyd", ".dll", ".exe", ".lib"}
        data = f.read_bytes()
        ascii_txt = data.decode("ascii", errors="ignore")
        utf16_len = len(data) - (len(data) % 2)
        utf16_txt = data[:utf16_len].decode("utf-16le", errors="ignore") if utf16_len > 0 else ""

        for label, rx in SENSITIVE_PATTERNS:
            if is_third_party_binary and label == "Local User Profile Path":
                if user_rx and (user_rx.search(ascii_txt) or user_rx.search(utf16_txt)):
                    violations.append(f"Local user profile path in third-party binary '{rel}'")
                continue
            m = rx.search(ascii_txt) or rx.search(utf16_txt)
            if m:
                if rel_posix.startswith("app/python/") and label == "Local User Profile Path" and "runneradmin" in m.group(0).lower():
                    continue
                violations.append(f"{label} in staged '{rel}': {m.group(0)[:48]}")

    if violations:
        joined = "\n  - ".join(violations)
        raise RuntimeError(f"Staging PII/Secret Gate aborted build:\n  - {joined}")


def create_deterministic_payload_zip(
    stage_dir: Path,
    payload_zip: Path,
    payload_meta: Path,
    version: str,
    wheel_count: int,
) -> str:
    """Create reproducible payload.zip + payload-meta.json from staged Builds/v<Version>/."""
    payload_zip.parent.mkdir(parents=True, exist_ok=True)
    fixed_dt = (2026, 1, 1, 0, 0, 0)
    entry_count = 0

    with zipfile.ZipFile(payload_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for file_path in sorted(stage_dir.rglob("*")):
            if not file_path.is_file():
                continue
            rel_posix = file_path.relative_to(stage_dir).as_posix()
            zi = zipfile.ZipInfo(filename=rel_posix, date_time=fixed_dt)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            zf.writestr(zi, file_path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
            entry_count += 1

    digest = sha256_file(payload_zip)
    meta = {
        "product_name": "Redroom",
        "version": version,
        "payload_sha256": digest,
        "payload_size_bytes": payload_zip.stat().st_size,
        "entry_count": entry_count,
        "wheel_count": wheel_count,
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    payload_meta.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    log(
        f"Created deterministic payload.zip ({payload_zip.stat().st_size:,} bytes, "
        f"{entry_count} entries, SHA-256={digest})."
    )
    return digest


def _main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Stage Redroom Clean Release Root + embedded Python 3.13.")
    parser.add_argument("--version", default="")
    parser.add_argument("--skip-wheels", action="store_true")
    parser.add_argument("--test-automation", action="store_true")
    parser.add_argument("--skip-signing", action="store_true")
    parser.add_argument("--cert-thumbprint", default="")
    args = parser.parse_args()

    ver = args.version.strip() or read_locked_version()
    stage_dir, wheel_count = stage_clean_release_bundle(
        ver,
        skip_wheels=args.skip_wheels,
        include_test_automation=args.test_automation,
        skip_signing=args.skip_signing,
        cert_thumbprint=args.cert_thumbprint,
    )
    create_deterministic_payload_zip(
        stage_dir,
        CACHE_ROOT / f"payload-v{ver}.zip",
        CACHE_ROOT / f"payload-meta-v{ver}.json",
        ver,
        wheel_count,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())

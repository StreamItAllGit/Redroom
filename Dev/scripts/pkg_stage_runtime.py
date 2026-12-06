# @module: scripts.pkg_stage_runtime
# @purpose: Version lockstep, Authenticode signing, launcher build, staging audit, and zip helpers.
# @depends-on: json, os, pathlib, re, shutil, subprocess, tempfile, tomllib, zipfile, pkg_docs, pkg_python_embed
# @exports: DEV_ONLY_SCRIPTS, read_locked_version, derive_numeric_file_version, build_launcher_executable
"""Runtime helpers for staging clean Redroom release bundles."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
import zipfile
from pathlib import Path

from pkg_docs import FORBIDDEN_EXTENSIONS, SENSITIVE_PATTERNS, sanitize_doc_text
from pkg_python_embed import DEV_ROOT, LAUNCHER_DIR, log

DEV_ONLY_SCRIPTS = {
    "build_installer.ps1",
    "ReleaseHelpers.ps1",
    "pkg_docs.py",
    "pkg_python_embed.py",
    "pkg_stage_runtime.py",
    "pkg_stage.py",
    "pkg_release_archives.py",
    "pkg_release_bundle.py",
    "stage_git_scrub_dryrun.py",
    "run_stage2_sandbox_e2e.ps1",
    "stage2_e2e_clients.py",
    "stage2_e2e_helpers.py",
    "stage2_e2e_install.py",
    "stage2_e2e_verify.py",
    "stage2_e2e_runner.py",
}

_SIGN_PS = (
    "$ErrorActionPreference='Stop';"
    "$e=$env:REDROOM_SIGN_EXE;"
    "$t=$env:REDROOM_SIGN_THUMBPRINT;"
    "$all=@(Get-ChildItem Cert:\\CurrentUser\\My,Cert:\\LocalMachine\\My -CodeSigningCert -EA SilentlyContinue | "
    "?{ $_.HasPrivateKey -and $_.NotAfter -gt (Get-Date) });"
    "$c=if($t){@($all | ?{ $_.Thumbprint -ieq $t })}else{"
    "@(@($all | ?{ "
    '(Test-Path "Cert:\\CurrentUser\\Root\\$($_.Thumbprint)") '
    '-or (Test-Path "Cert:\\LocalMachine\\Root\\$($_.Thumbprint)") '
    "}) + "
    "@($all | ?{ $_.Subject -match 'StreamItAll|Redroom' }) + $all) | Select-Object -Unique};"
    "if($c.Count -eq 0){ throw 'No valid code-signing certificate with private key found.' };"
    "$null=Set-AuthenticodeSignature -LiteralPath $e -Certificate $c[0] -HashAlgorithm SHA256;"
    "$v=Get-AuthenticodeSignature -LiteralPath $e;"
    "@{thumbprint=$c[0].Thumbprint;subject=$c[0].Subject;"
    "status=[string]$v.Status;status_message=[string]$v.StatusMessage} | ConvertTo-Json -Compress"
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
    raw_info = json.loads(res.stdout.strip().splitlines()[-1])
    info = {str(k): str(v) for k, v in dict(raw_info).items()}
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

        cmd = [
            "dotnet",
            "publish",
            str(tmp_launcher / "Redroom.Launcher.csproj"),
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
        res = subprocess.run(
            cmd, cwd=str(tmp_root), capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL
        )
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


def copy_sanitized_scripts_dir(src_dir: Path, dst_dir: Path, skip_names: set[str]) -> None:
    """Copy end-user operational scripts into staging with sanitized paths."""
    dst_dir.mkdir(parents=True, exist_ok=True)
    for item in sorted(src_dir.iterdir()):
        if not item.is_file() or item.name in skip_names or item.suffix == ".pyc":
            continue
        if item.suffix.lower() in (".md", ".bat", ".py"):
            content = sanitize_doc_text(item.read_text(encoding="utf-8"))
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


def write_deterministic_zip_entry(zf: zipfile.ZipFile, rel_posix: str, data: bytes) -> None:
    """Write a deterministic ZIP entry with fixed timestamp and POSIX permissions."""
    zi = zipfile.ZipInfo(filename=rel_posix, date_time=(2026, 1, 1, 0, 0, 0))
    zi.compress_type = zipfile.ZIP_DEFLATED
    zi.external_attr = 0o644 << 16
    zf.writestr(zi, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def _scan_staged_file_pii(file_path: Path, rel_posix: str, user_rx: re.Pattern[str] | None) -> list[str]:
    violations: list[str] = []
    is_third_party_binary = rel_posix.startswith("app/python/Lib/site-packages/") and file_path.suffix.lower() in {
        ".pyd",
        ".dll",
        ".exe",
        ".lib",
    }
    data = file_path.read_bytes()
    ascii_txt = data.decode("ascii", errors="ignore")
    utf16_len = len(data) - (len(data) % 2)
    utf16_txt = data[:utf16_len].decode("utf-16le", errors="ignore") if utf16_len > 0 else ""

    for label, rx in SENSITIVE_PATTERNS:
        if is_third_party_binary and label == "Local User Profile Path":
            m_user = (user_rx.search(ascii_txt) or user_rx.search(utf16_txt)) if user_rx else None
            if m_user and "runneradmin" not in m_user.group(0).lower():
                violations.append(f"Local user profile path in third-party binary '{rel_posix}'")
            continue
        m = rx.search(ascii_txt) or rx.search(utf16_txt)
        if m:
            if (
                rel_posix.startswith("app/python/")
                and label == "Local User Profile Path"
                and "runneradmin" in m.group(0).lower()
            ):
                continue
            violations.append(f"{label} in staged '{rel_posix}': {m.group(0)[:48]}")
    return violations


def audit_staging_directory(stage_dir: Path, *, allow_test_automation: bool = False) -> None:
    """Validate Clean Release Root hygiene, zero AGENTS.md, app/LICENSE presence, and zero PII/secrets."""
    if not (stage_dir / "app" / "LICENSE").is_file():
        raise RuntimeError(f"Required app/LICENSE missing in staging directory '{stage_dir}'.")
    if not (stage_dir / "Redroom.exe").is_file():
        raise RuntimeError(f"Required root launcher Redroom.exe missing in '{stage_dir}'.")

    violations: list[str] = []
    local_user = os.environ.get("USERNAME", "").strip()
    user_rx = re.compile(rf"(?i)C:[\\/]+Users[\\/]+{re.escape(local_user)}") if local_user else None

    for f in sorted(stage_dir.rglob("*")):
        if not f.is_file():
            continue
        lower_name = f.name.lower()
        rel_posix = f.relative_to(stage_dir).as_posix()
        if lower_name == "agents.md":
            violations.append(f"AGENTS.md must not be staged in release bundle: {rel_posix}")
            continue
        if f.parent == stage_dir and lower_name in {"license", "suite.manifest.json"}:
            violations.append(f"Loose root file forbidden outside app/: {rel_posix}")
            continue
        if not allow_test_automation and lower_name == "_test_automation.py":
            violations.append(f"Test automation module forbidden in release staging: {rel_posix}")
            continue
        is_allowed_secret_module = rel_posix == "app/redroom/core/secrets_dpapi.py" or rel_posix.startswith(
            "app/python/Lib/site-packages/"
        )
        if (
            lower_name == ".env"
            or ("secret" in lower_name and not is_allowed_secret_module)
            or lower_name.startswith("oauth_creds")
            or f.suffix.lower() in FORBIDDEN_EXTENSIONS
        ):
            violations.append(f"Forbidden file in staging: {rel_posix}")
            continue
        violations.extend(_scan_staged_file_pii(f, rel_posix, user_rx))

    if violations:
        joined = "\n  - ".join(violations)
        raise RuntimeError(f"Staging PII/Secret Gate aborted build:\n  - {joined}")

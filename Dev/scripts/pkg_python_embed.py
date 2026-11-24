# @module pkg_python_embed.py
# @purpose Embedded Python 3.13 + cp313 wheelhouse provisioning, site-packages sanitization, relocatable ._pth configuration, and smoke verification.
# @inputs Dev/requirements.txt, REDROOM_PYTHON_EMBED_VERSION/URL overrides, cached wheels in Dev/.build_cache (@depends-on hashlib, urllib.request, zipfile, subprocess)
# @outputs Extracted app/python/ runtime and verified cp313 site-packages (@exports ensure_python_embed_zip, ensure_cp313_wheelhouse, ensure_embedded_python_and_site_packages, clean_dir, sha256_file, log)
from __future__ import annotations

import gc
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
PROJECT_CONTAINER = DEV_ROOT.parent
ARCHIVE_DIR = PROJECT_CONTAINER / "Archive"
BUILDS_DIR = PROJECT_CONTAINER / "Builds"
RELEASES_DIR = PROJECT_CONTAINER / "Releases"
LAUNCHER_DIR = DEV_ROOT / "launcher"
INSTALLER_DIR = DEV_ROOT / "installer"
INSTALLER_CSPROJ = INSTALLER_DIR / "Redroom.Installer.csproj"
INSTALLER_MANIFEST_SRC = INSTALLER_DIR / "installer.manifest.json"
CACHE_ROOT = DEV_ROOT / ".build_cache"

PYTHON_EMBED_VERSION = os.environ.get("REDROOM_PYTHON_EMBED_VERSION", "3.13.1")
PYTHON_EMBED_FILENAME = f"python-{PYTHON_EMBED_VERSION}-embed-amd64.zip"
PYTHON_EMBED_URL = os.environ.get(
    "REDROOM_PYTHON_EMBED_URL",
    f"https://www.python.org/ftp/python/{PYTHON_EMBED_VERSION}/{PYTHON_EMBED_FILENAME}",
)


def log(msg: str) -> None:
    """Emit timestamped packaging status line."""
    print(f"[REDROOM-PKG] {msg}", flush=True)


def _force_remove_readonly(func, path, _exc_info) -> None:
    os.chmod(path, stat.S_IWRITE)
    for attempt in range(5):
        try:
            func(path)
            return
        except PermissionError:
            gc.collect()
            if attempt == 4:
                raise
            time.sleep(0.15)


def clean_dir(path: Path) -> None:
    """Remove a directory tree reliably on Windows including read-only files."""
    if path.exists():
        shutil.rmtree(path, onexc=_force_remove_readonly)


def sha256_file(path: Path) -> str:
    """Compute lowercase SHA-256 hex digest of path."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _resolve_pip_command() -> list[str]:
    dev_pip = DEV_ROOT / ".venv" / "Scripts" / "pip.exe"
    if dev_pip.exists():
        return [str(dev_pip)]
    dev_py = DEV_ROOT / ".venv" / "Scripts" / "python.exe"
    if dev_py.exists():
        return [str(dev_py), "-m", "pip"]
    return [sys.executable, "-m", "pip"]


def ensure_python_embed_zip(*, cache_dir: Path | None = None, skip_download: bool = False) -> Path:
    """Download and cache official Windows embeddable Python 3.13 archive in Dev/.build_cache."""
    embed_cache = (cache_dir or CACHE_ROOT) / "python_embed"
    embed_cache.mkdir(parents=True, exist_ok=True)
    cached = sorted(embed_cache.glob("python-3.13.*-embed-amd64.zip"), reverse=True)
    if cached and cached[0].stat().st_size > 1_000_000 and zipfile.is_zipfile(cached[0]):
        return cached[0]

    target = embed_cache / PYTHON_EMBED_FILENAME
    if skip_download:
        raise RuntimeError(
            f"Embedded Python 3.13 archive not found in '{embed_cache}' and download was skipped."
        )

    log(f"Downloading embeddable Python {PYTHON_EMBED_VERSION} from {PYTHON_EMBED_URL}...")
    tmp_zip = embed_cache / f"{PYTHON_EMBED_FILENAME}.part"
    try:
        req = urllib.request.Request(PYTHON_EMBED_URL, headers={"User-Agent": "Redroom-Packager/1.0"})
        with urllib.request.urlopen(req, timeout=120) as resp, tmp_zip.open("wb") as out_fh:
            shutil.copyfileobj(resp, out_fh)
        if not zipfile.is_zipfile(tmp_zip):
            raise RuntimeError(f"Downloaded file '{tmp_zip}' is not a valid ZIP archive.")
        tmp_zip.replace(target)
    finally:
        tmp_zip.unlink(missing_ok=True)
    return target


def ensure_cp313_wheelhouse(
    *,
    requirements_path: Path | None = None,
    cache_dir: Path | None = None,
    skip_download: bool = False,
) -> Path:
    """Download and cache cp313 win_amd64 + pure-Python wheels matching Dev/requirements.txt."""
    req_file = requirements_path if requirements_path is not None else (DEV_ROOT / "requirements.txt")
    whl_cache = (cache_dir or CACHE_ROOT) / "wheelhouse"
    whl_cache.mkdir(parents=True, exist_ok=True)
    stamp_file = whl_cache / ".requirements.cp313.sha256"

    if not req_file.exists():
        raise FileNotFoundError(f"Missing requirements file: {req_file}")

    req_sha = hashlib.sha256(req_file.read_bytes()).hexdigest()
    cached_sha = stamp_file.read_text(encoding="utf-8").strip() if stamp_file.exists() else ""
    existing_wheels = list(whl_cache.glob("*.whl"))

    if cached_sha == req_sha and existing_wheels:
        return whl_cache

    if skip_download:
        if existing_wheels:
            log(f"Using cached wheelhouse in {whl_cache} ({len(existing_wheels)} wheel(s), download skipped).")
            return whl_cache
        raise RuntimeError(f"Wheelhouse cache '{whl_cache}' is empty and -SkipWheels was specified.")

    log(f"Downloading cp313 win_amd64 wheelhouse into {whl_cache}...")
    stamp_file.unlink(missing_ok=True)
    for stale_whl in existing_wheels:
        stale_whl.unlink()

    cmd = [
        *_resolve_pip_command(),
        "download",
        "--disable-pip-version-check",
        "--only-binary=:all:",
        "--python-version",
        "3.13",
        "--platform",
        "win_amd64",
        "--implementation",
        "cp",
        "--abi",
        "cp313",
        "-q",
        "-d",
        str(whl_cache),
        "-r",
        str(req_file),
    ]
    subprocess.run(cmd, cwd=str(DEV_ROOT), check=True, stdin=subprocess.DEVNULL)
    if not list(whl_cache.glob("*.whl")):
        raise RuntimeError(f"pip download produced zero cp313 wheels in {whl_cache}")
    stamp_file.write_text(req_sha + "\n", encoding="utf-8")
    return whl_cache


def ensure_embedded_python_and_site_packages(
    app_dir: Path,
    *,
    skip_wheels: bool = False,
    cache_dir: Path | None = None,
    requirements_path: Path | None = None,
) -> tuple[Path, int]:
    """Install relocatable embeddable Python 3.13 + cp313 site-packages inside app/python/."""
    embed_zip = ensure_python_embed_zip(cache_dir=cache_dir, skip_download=skip_wheels)
    whl_cache = ensure_cp313_wheelhouse(
        requirements_path=requirements_path,
        cache_dir=cache_dir,
        skip_download=skip_wheels,
    )

    py_dir = app_dir / "python"
    clean_dir(py_dir)
    py_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(embed_zip, "r") as zf:
        zf.extractall(py_dir)

    site_dir = py_dir / "Lib" / "site-packages"
    site_dir.mkdir(parents=True, exist_ok=True)
    req_file = requirements_path if requirements_path is not None else (DEV_ROOT / "requirements.txt")

    wheels = list(whl_cache.glob("*.whl"))
    if wheels:
        cmd = [
            *_resolve_pip_command(),
            "install",
            "--disable-pip-version-check",
            "--no-index",
            "--find-links",
            str(whl_cache),
            "--only-binary=:all:",
            "--no-compile",
            "--no-warn-script-location",
            "--python-version",
            "3.13",
            "--platform",
            "win_amd64",
            "--implementation",
            "cp",
            "--abi",
            "cp313",
            "--ignore-requires-python",
            "--target",
            str(site_dir),
            "-q",
            "-r",
            str(req_file),
        ]
        subprocess.run(cmd, cwd=str(DEV_ROOT), check=True, stdin=subprocess.DEVNULL)

    _scrub_site_packages_metadata(site_dir)
    _patch_embed_pth(py_dir)
    return py_dir, len(wheels)


def _scrub_site_packages_metadata(site_dir: Path) -> None:
    """Strip pip script shims, build-host JSON/DELVEWHEEL markers, bytecode, and CI builder strings."""
    clean_dir(site_dir / "bin")
    for cache_dir in list(site_dir.rglob("__pycache__")):
        clean_dir(cache_dir)
    for pattern in ("*.pyc", "*.pyo", "direct_url.json", "DELVEWHEEL"):
        for hit in list(site_dir.rglob(pattern)):
            if hit.is_file():
                hit.unlink(missing_ok=True)

    # Neutralize upstream PyPI CI builder paths inside generated Python config text files.
    for cfg_py in site_dir.glob("*/__config__.py"):
        raw = cfg_py.read_text(encoding="utf-8", errors="ignore")
        sanitized = re.sub(
            r"(?i)C:[\\/]+Users[\\/]+(?!Public|Default)[A-Za-z0-9._-]+",
            lambda _: "C:/Users/<Builder>",
            raw,
        )
        if sanitized != raw:
            cfg_py.write_text(sanitized, encoding="utf-8", newline="\n")


def _patch_embed_pth(py_dir: Path) -> Path:
    """Patch python313._pth so embedded interpreter resolves site-packages, app/, and app/lib/."""
    pth_files = sorted(py_dir.glob("python*._pth"))
    if not pth_files:
        raise RuntimeError(f"No python*._pth file found in '{py_dir}'.")
    pth = pth_files[0]
    zip_files = sorted(py_dir.glob("python*.zip"))
    zip_name = zip_files[0].name if zip_files else "python313.zip"
    pth_content = "\n".join(
        [
            ".",
            zip_name,
            "Lib/site-packages",
            "..",
            "../lib",
            "import site",
            "",
        ]
    )
    pth.write_text(pth_content, encoding="utf-8", newline="\n")
    return pth


def _smoke_test_embedded_python(stage_dir: Path) -> None:
    """Verify embedded interpreter imports all Redroom runtime packages without dev .venv."""
    py_exe = stage_dir / "app" / "python" / "python.exe"
    if not py_exe.exists():
        raise RuntimeError(f"Embedded Python interpreter missing at '{py_exe}'.")
    check_code = (
        "import redroom, foundation_core, starlette, sse_starlette, requests, "
        "typer, uvicorn, pydantic, PIL, faster_whisper; "
        "print('EMBED_OK:' + redroom.__version__)"
    )
    res = subprocess.run(
        [str(py_exe), "-B", "-c", check_code],
        cwd=str(stage_dir),
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    if res.returncode != 0 or "EMBED_OK:" not in (res.stdout or ""):
        raise RuntimeError(
            f"Embedded Python 3.13 smoke import failed (exit={res.returncode}):\n"
            f"STDOUT: {res.stdout}\nSTDERR: {res.stderr}"
        )
    log(f"Verified relocatable embedded Python imports cleanly ({res.stdout.strip()}).")

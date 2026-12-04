# @module: scripts.pkg_stage
# @purpose: Stage PII-free Builds/v<Version>/ bundle, embedded Python, Redroom.exe, and payload.zip.
# @depends-on: argparse, datetime, json, pathlib, shutil, sys, zipfile, pkg_docs, pkg_python_embed, pkg_stage_runtime
# @exports: read_locked_version, derive_numeric_file_version, build_launcher_executable, stage_clean_release_bundle
"""Stage clean Redroom release builds and deterministic payload archives."""

from __future__ import annotations

import json
import shutil
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path

_SCRIPTS_SELF_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_SELF_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_SELF_DIR)

from pkg_docs import (  # noqa: E402
    FORBIDDEN_EXTENSIONS as FORBIDDEN_EXTENSIONS,
    SENSITIVE_PATTERNS as SENSITIVE_PATTERNS,
    compile_user_guide_markdown as compile_user_guide_markdown,
    sanitize_doc_text as sanitize_doc_text,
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
from pkg_stage_runtime import (  # noqa: E402
    DEV_ONLY_SCRIPTS as DEV_ONLY_SCRIPTS,
    audit_staging_directory as audit_staging_directory,
    build_launcher_executable as build_launcher_executable,
    copy_sanitized_scripts_dir as _copy_sanitized_scripts_dir,
    derive_numeric_file_version as derive_numeric_file_version,
    read_locked_version as read_locked_version,
    sign_executable as sign_executable,
    write_deterministic_zip_entry,
)


def _stage_docs_and_metadata(app_dir: Path, version: str, include_test_automation: bool) -> None:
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
        "builtAtUtc": datetime.now(UTC).isoformat(),
    }
    (app_dir / "_build_meta.json").write_text(json.dumps(build_meta, indent=2) + "\n", encoding="utf-8")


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
    shutil.copytree(DEV_ROOT / "redroom", app_dir / "redroom", ignore=shutil.ignore_patterns(*ignore_globs))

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

    _stage_docs_and_metadata(app_dir, version, include_test_automation)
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


def create_deterministic_payload_zip(
    stage_dir: Path,
    payload_zip: Path,
    payload_meta: Path,
    version: str,
    wheel_count: int,
) -> str:
    """Create reproducible payload.zip + payload-meta.json from staged Builds/v<Version>/."""
    payload_zip.parent.mkdir(parents=True, exist_ok=True)
    entry_count = 0

    with zipfile.ZipFile(payload_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for file_path in sorted(stage_dir.rglob("*")):
            if not file_path.is_file():
                continue
            rel_posix = file_path.relative_to(stage_dir).as_posix()
            write_deterministic_zip_entry(zf, rel_posix, file_path.read_bytes())
            entry_count += 1

    digest = sha256_file(payload_zip)
    meta = {
        "product_name": "Redroom",
        "version": version,
        "payload_sha256": digest,
        "payload_size_bytes": payload_zip.stat().st_size,
        "entry_count": entry_count,
        "wheel_count": wheel_count,
        "built_at_utc": datetime.now(UTC).isoformat(),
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

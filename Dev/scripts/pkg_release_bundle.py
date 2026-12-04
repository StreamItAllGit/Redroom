# @module: scripts.pkg_release_bundle
# @purpose: DualSetup8 release bundler, installer manifest stamping, signing, and mirroring.
# @depends-on: argparse, datetime, json, pathlib, shutil, subprocess, sys, tempfile, pkg_release_archives, pkg_stage
# @exports: stamp_installer_manifest, publish_installer_executable, build_dual_release_bundle
"""Orchestrate DualSetup8 Online/Offline/Portable release bundling and verification."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from pkg_release_archives import (  # noqa: E402
    RELEASE_DOC_NAMES as RELEASE_DOC_NAMES,
    _load_universal_release_module,
    build_portable_zip as build_portable_zip,
    compile_release_docs as compile_release_docs,
    compress_release_archives as compress_release_archives,
    enforce_release_retention as enforce_release_retention,
    ensure_central_releases_junction as ensure_central_releases_junction,
    mirror_to_latest_hardlinked as mirror_to_latest_hardlinked,
    record_installer_history as record_installer_history,
    trim_changelog_minors as trim_changelog_minors,
)
from pkg_stage import (  # noqa: E402
    CACHE_ROOT,
    DEV_ROOT,
    INSTALLER_DIR,
    INSTALLER_MANIFEST_SRC,
    RELEASES_DIR,
    clean_dir,
    create_deterministic_payload_zip,
    derive_numeric_file_version,
    log,
    read_locked_version,
    sign_executable,
    stage_clean_release_bundle,
)

_REPO_URL_BASE = "https://github.com/StreamItAllGit/Redroom/releases/download"


def stamp_installer_manifest(
    dest_manifest: Path,
    version: str,
    delivery_kind: str,
    portable_zip_name: str,
    portable_size_bytes: int,
    portable_sha256: str,
    *,
    manifest_src: Path | None = None,
) -> Path:
    """Write a build-stamped installer.manifest.json preserving installProfile wildcard semantics."""
    data = json.loads((manifest_src or INSTALLER_MANIFEST_SRC).read_text(encoding="utf-8"))
    source_assets = data.get("payloadAssets") or []
    install_profile = "*"
    if source_assets and isinstance(source_assets[0], dict):
        install_profile = str(source_assets[0].get("installProfile") or "*").strip() or "*"

    data["version"] = version
    data["updatedAtUtc"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    data["installerDeliveryKind"] = delivery_kind
    data["payloadDownloadUrl"] = f"{_REPO_URL_BASE}/v{version}/{portable_zip_name}"
    data["payloadAssets"] = [
        {
            "installProfile": install_profile,
            "fileName": portable_zip_name,
            "expectedSizeBytes": int(portable_size_bytes),
            "expectedSha256": portable_sha256.lower(),
            "relativeSubdir": "",
        }
    ]
    dest_manifest.parent.mkdir(parents=True, exist_ok=True)
    dest_manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return dest_manifest


def _verify_built_setup_exe(exe_path: Path, *, verify_payload: bool) -> None:
    args = [str(exe_path), "--verify" if verify_payload else "--version"]
    res = subprocess.run(args, capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL)
    if res.returncode != 0:
        raise RuntimeError(
            f"Built setup verification failed ({args}): exit={res.returncode}\n"
            f"STDOUT: {res.stdout}\nSTDERR: {res.stderr}"
        )
    log(f"Verified {exe_path.name} ({args[-1]} -> exit 0).")


def publish_installer_executable(
    output_exe_path: Path,
    version: str,
    delivery_kind: str,
    stamped_manifest_path: Path,
    *,
    payload_zip: Path | None = None,
    payload_meta: Path | None = None,
    test_automation: bool = False,
    skip_signing: bool = False,
    cert_thumbprint: str = "",
) -> Path:
    """Compile zero-PII single-EXE installer from ephemeral temp directory and optionally sign it."""
    file_ver = derive_numeric_file_version(version)
    with tempfile.TemporaryDirectory(prefix=f"redroom_inst_{delivery_kind}_") as tmp_str:
        tmp_root = Path(tmp_str)
        tmp_dev = tmp_root / "Dev"
        tmp_inst = tmp_dev / "installer"
        tmp_lib = tmp_dev / "lib"
        tmp_assets = tmp_dev / "redroom" / "assets"
        pub_out = tmp_root / "pub"

        shutil.copytree(
            INSTALLER_DIR,
            tmp_inst,
            ignore=shutil.ignore_patterns("bin", "obj", "*.pdb", "*.user"),
        )
        tmp_lib.mkdir(parents=True, exist_ok=True)
        dll_names = ["Foundation.Core.dll", "Foundation.Installer.dll"]
        if test_automation:
            dll_names.extend(["Foundation.UI.dll", "Foundation.Automation.dll"])
        for dll_name in dll_names:
            src_dll = DEV_ROOT / "lib" / dll_name
            if not src_dll.exists():
                raise FileNotFoundError(
                    f"Missing Foundation SDK assembly '{src_dll}'. Run sync_foundation_sdk.py first."
                )
            shutil.copy2(src_dll, tmp_lib / dll_name)

        assets_src = DEV_ROOT / "redroom" / "assets"
        if assets_src.is_dir():
            tmp_assets.mkdir(parents=True, exist_ok=True)
            for asset_name in ("redroom.ico", "redroom_logo.png"):
                src_asset = assets_src / asset_name
                if src_asset.exists():
                    shutil.copy2(src_asset, tmp_assets / asset_name)

        shutil.copy2(stamped_manifest_path, tmp_inst / "installer.manifest.json")
        cmd = [
            "dotnet",
            "publish",
            str(tmp_inst / "Redroom.Installer.csproj"),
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
            f"-p:InstallerDeliveryKind={delivery_kind}",
            f"-p:InstallerVersion={version}",
            f"-p:InstallerFileVersion={file_ver}",
            f"-p:InstallerManifestJson={tmp_inst / 'installer.manifest.json'}",
            "-warnaserror",
            "-o",
            str(pub_out),
        ]

        if delivery_kind == "offlineSetup":
            if payload_zip is None or not payload_zip.is_file():
                raise FileNotFoundError(f"Offline setup requires payload.zip (missing: {payload_zip}).")
            staged_payload = tmp_root / "payload.zip"
            shutil.copy2(payload_zip, staged_payload)
            cmd.append(f"-p:InstallerPayloadZip={staged_payload}")
            if payload_meta is not None and payload_meta.is_file():
                staged_meta = tmp_root / "payload-meta.json"
                shutil.copy2(payload_meta, staged_meta)
                cmd.append(f"-p:InstallerPayloadMeta={staged_meta}")

        if test_automation:
            cmd.extend(["-p:RedroomTestAutomation=true", "-t:Rebuild,Publish"])

        res = subprocess.run(
            cmd, cwd=str(tmp_root), capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL
        )
        if res.returncode != 0:
            raise RuntimeError(f"Redroom.Installer ({delivery_kind}) publish failed:\n{res.stdout}\n{res.stderr}")

        built_exe = pub_out / "Redroom.Installer.exe"
        if not built_exe.exists():
            raise FileNotFoundError(f"Expected installer executable missing at '{built_exe}'.")
        output_exe_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(built_exe, output_exe_path)

    if not skip_signing:
        sign_executable(output_exe_path, thumbprint=cert_thumbprint)

    _verify_built_setup_exe(output_exe_path, verify_payload=(delivery_kind == "offlineSetup"))
    return output_exe_path


def _resolve_release_root(version: str, output_dir: Path | None, test_automation: bool) -> tuple[Path, Path, bool]:
    if output_dir is not None:
        release_root = Path(output_dir).resolve()
        return release_root, release_root / f"v{version}", True
    if test_automation:
        release_root = CACHE_ROOT / "test_automation_releases"
        return release_root, release_root / f"v{version}", True
    return RELEASES_DIR, RELEASES_DIR / f"v{version}", False


def _publish_dual_installers(
    version_dir: Path,
    version: str,
    online_name: str,
    offline_name: str,
    portable_name: str,
    portable_size: int,
    portable_sha: str,
    payload_zip: Path,
    payload_meta: Path,
    *,
    test_automation: bool,
    skip_signing: bool,
    cert_thumbprint: str,
) -> tuple[Path, Path]:
    with tempfile.TemporaryDirectory(prefix="redroom_manifests_") as mtmp:
        mtmp_dir = Path(mtmp)
        online_manifest = stamp_installer_manifest(
            mtmp_dir / "installer.online.manifest.json",
            version,
            "onlineSetup",
            portable_name,
            portable_size,
            portable_sha,
        )
        offline_manifest = stamp_installer_manifest(
            mtmp_dir / "installer.offline.manifest.json",
            version,
            "offlineSetup",
            portable_name,
            portable_size,
            portable_sha,
        )
        online_exe = publish_installer_executable(
            version_dir / online_name,
            version,
            "onlineSetup",
            online_manifest,
            test_automation=test_automation,
            skip_signing=skip_signing,
            cert_thumbprint=cert_thumbprint,
        )
        offline_exe = publish_installer_executable(
            version_dir / offline_name,
            version,
            "offlineSetup",
            offline_manifest,
            payload_zip=payload_zip,
            payload_meta=payload_meta,
            test_automation=test_automation,
            skip_signing=skip_signing,
            cert_thumbprint=cert_thumbprint,
        )
        return online_exe, offline_exe


def build_dual_release_bundle(
    version: str,
    *,
    skip_wheels: bool = False,
    test_automation: bool = False,
    skip_signing: bool = False,
    cert_thumbprint: str = "",
    output_dir: Path | None = None,
) -> Path:
    """Build complete DualSetup8 release bundle in Releases/v<Version>/ (or isolated output_dir for test builds)."""
    universal = _load_universal_release_module()
    release_root, version_dir, is_isolated_bundle = _resolve_release_root(version, output_dir, test_automation)

    stage_dir, wheel_count = stage_clean_release_bundle(
        version,
        skip_wheels=skip_wheels,
        include_test_automation=test_automation,
        skip_signing=skip_signing,
        cert_thumbprint=cert_thumbprint,
    )
    suffix = "-auto" if test_automation else ""
    payload_zip = CACHE_ROOT / f"payload-v{version}{suffix}.zip"
    payload_meta = CACHE_ROOT / f"payload-meta-v{version}{suffix}.json"
    payload_sha = create_deterministic_payload_zip(stage_dir, payload_zip, payload_meta, version, wheel_count)

    clean_dir(version_dir)
    version_dir.mkdir(parents=True, exist_ok=True)
    online_name = f"Redroom-Setup-v{version}-win-x64.exe"
    offline_name = f"Redroom-Offline-Setup-v{version}-win-x64.exe"
    portable_name = f"Redroom-v{version}-win-x64-Portable.zip"

    compile_release_docs(
        version,
        version_dir,
        online_exe_name=online_name,
        offline_exe_name=offline_name,
        portable_zip_name=portable_name,
    )
    portable_zip_path = version_dir / portable_name
    portable_size, portable_sha = build_portable_zip(stage_dir, version_dir, portable_zip_path)
    online_exe, offline_exe = _publish_dual_installers(
        version_dir,
        version,
        online_name,
        offline_name,
        portable_name,
        portable_size,
        portable_sha,
        payload_zip,
        payload_meta,
        test_automation=test_automation,
        skip_signing=skip_signing,
        cert_thumbprint=cert_thumbprint,
    )

    universal.generate_sha256sums(version_dir)
    ok, errs = universal.validate_six_file_release_bundle(version_dir, allow_dual_installer=True)
    if not ok:
        raise RuntimeError("DualSetup8 validation failed:\n  - " + "\n  - ".join(errs))

    record_installer_history(
        version, online_exe, offline_exe, portable_zip_path, payload_sha, test_automation=test_automation
    )

    if not is_isolated_bundle:
        latest_dir = release_root / "Latest"
        mirror_to_latest_hardlinked(version_dir, latest_dir)
        ok_latest, errs_latest = universal.validate_six_file_release_bundle(latest_dir, allow_dual_installer=True)
        if not ok_latest:
            raise RuntimeError("Releases/Latest DualSetup8 validation failed:\n  - " + "\n  - ".join(errs_latest))
        compress_release_archives(release_root, version_dir, latest_dir, version)
        enforce_release_retention(release_root, version)
        ensure_central_releases_junction(release_root)

    log(f"DualSetup8 bundle ready & verified at {version_dir}.")
    return version_dir


def _main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Build Redroom DualSetup8 Release Bundle.")
    parser.add_argument("--version", default="")
    parser.add_argument("--skip-wheels", action="store_true")
    parser.add_argument("--test-automation", action="store_true")
    parser.add_argument("--skip-signing", action="store_true")
    parser.add_argument("--cert-thumbprint", default="")
    parser.add_argument("--output-dir", default="")
    args = parser.parse_args()

    ver = args.version.strip() or read_locked_version()
    out_dir = Path(args.output_dir) if args.output_dir.strip() else None
    build_dual_release_bundle(
        ver,
        skip_wheels=args.skip_wheels,
        test_automation=args.test_automation,
        skip_signing=args.skip_signing,
        cert_thumbprint=args.cert_thumbprint,
        output_dir=out_dir,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())

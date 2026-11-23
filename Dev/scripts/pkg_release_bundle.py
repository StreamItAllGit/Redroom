# @module pkg_release_bundle.py
# @purpose DualSetup8 release bundler: doc compilation, Portable.zip, manifest stamping, dual setup EXE compilation, signing, NTFS hardlinks, .7z archives, 3-minor retention, and central junction.
# @inputs Staged Builds/v<Version>/, Dev/installer/, Root Quartet, Foundation build_release_universal.py (@depends-on importlib.util, pkg_stage, zipfile, subprocess)
# @outputs 8-file DualSetup8 bundle in Releases/v<Version>/ + hardlinked Releases/Latest/, .7z archives, Archive/*-win-x64.7z (@exports compile_release_docs, build_portable_zip, stamp_installer_manifest, build_dual_installers, mirror_to_latest_hardlinked, compress_release_archives, record_installer_history, enforce_release_retention, ensure_central_releases_junction)
from __future__ import annotations

from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from pkg_stage import (  # noqa: E402
    ARCHIVE_DIR,
    CACHE_ROOT,
    DEV_ROOT,
    INSTALLER_DIR,
    INSTALLER_MANIFEST_SRC,
    PROJECT_CONTAINER,
    RELEASES_DIR,
    clean_dir,
    compile_user_guide_markdown,
    create_deterministic_payload_zip,
    derive_numeric_file_version,
    log,
    read_locked_version,
    sanitize_doc_text,
    sha256_file,
    sign_executable,
    stage_clean_release_bundle,
)

RELEASE_DOC_NAMES = ("README.md", "FEATURES.md", "RELEASE_NOTES.md", "CHANGELOG.md")
_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(-.+)?$", re.IGNORECASE)
_REPO_URL_BASE = "https://github.com/StreamItAllGit/Redroom/releases/download"


def _resolve_main_project_container() -> Path:
    """Resolve primary repository root (handles git worktrees cleanly via git-common-dir)."""
    git_entry = PROJECT_CONTAINER / ".git"
    if git_entry.is_file():
        res = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=str(PROJECT_CONTAINER),
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
        )
        if res.returncode == 0 and res.stdout.strip():
            common_dir = Path(res.stdout.strip())
            if not common_dir.is_absolute():
                common_dir = (PROJECT_CONTAINER / common_dir).resolve()
            else:
                common_dir = common_dir.resolve()
            if common_dir.name == ".git":
                return common_dir.parent
    return PROJECT_CONTAINER


def _locate_build_release_universal() -> Path:
    """Find Foundation's build_release_universal.py without hardcoding developer drive paths."""
    env_tools = os.environ.get("FOUNDATION_TOOLS_DIR", "").strip()
    env_sdk = os.environ.get("FOUNDATION_SDK_ROOT", "").strip()
    main_container = _resolve_main_project_container()
    group_dir = main_container.parent
    projects_root = group_dir.parent

    candidates: list[Path] = []
    if env_tools:
        candidates.append(Path(env_tools) / "build_release_universal.py")
    if env_sdk:
        candidates.append(Path(env_sdk) / "tools" / "build_release_universal.py")
    candidates.extend(
        [
            DEV_ROOT / "lib" / "tools" / "build_release_universal.py",
            projects_root / "SharedLibs" / "Foundation" / "v0.5.5" / "tools" / "build_release_universal.py",
            projects_root / "SharedLibs" / "Foundation" / "Latest" / "tools" / "build_release_universal.py",
            group_dir / "Foundation" / "Dev" / "tools" / "build_release_universal.py",
            projects_root / "Personal" / "Foundation" / "Dev" / "tools" / "build_release_universal.py",
        ]
    )

    for cand in candidates:
        if cand.is_file():
            return cand
    raise FileNotFoundError(
        "Unable to locate Foundation build_release_universal.py in Dev/lib/tools, "
        "FOUNDATION_TOOLS_DIR/FOUNDATION_SDK_ROOT, SharedLibs/Foundation, or sibling Foundation/Dev/tools."
    )


def _load_universal_release_module():
    script_path = _locate_build_release_universal()
    spec = importlib.util.spec_from_file_location("foundation_build_release_universal", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed loading module spec for '{script_path}'.")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _resolve_seven_zip() -> str:
    for cand in (
        shutil.which("7z"),
        shutil.which("7z.exe"),
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
    ):
        if cand and Path(cand).exists():
            return cand
    raise RuntimeError("7z.exe is required for fail-closed .7z archive creation (ZIP fallback forbidden).")


def _compress_folder_to_7z(source_dir: Path, archive_path: Path) -> Path:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    archive_path.unlink(missing_ok=True)
    res = subprocess.run(
        [_resolve_seven_zip(), "a", "-t7z", "-mx=9", "-mmt=on", "-y", str(archive_path), "*"],
        cwd=str(source_dir),
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    if res.returncode != 0 or not archive_path.exists():
        raise RuntimeError(f"7z.exe failed archiving '{source_dir}' -> '{archive_path}': {res.stderr or res.stdout}")
    return archive_path


def trim_changelog_minors(changelog_text: str, max_minors: int = 3) -> str:
    """Retain Unreleased header plus current MINOR and up to 2 prior MINOR versions per Standard 28."""
    out: list[str] = []
    seen_minors: list[tuple[int, int]] = []
    keep_block = True
    for ln in changelog_text.splitlines():
        m = re.match(r"^##\s+\[v?(\d+)\.(\d+)\.\d+[^\]]*\]", ln.strip())
        if m:
            minor_key = (int(m.group(1)), int(m.group(2)))
            if minor_key not in seen_minors:
                keep_block = len(seen_minors) < max_minors
                if keep_block:
                    seen_minors.append(minor_key)
            else:
                keep_block = True
        if keep_block:
            out.append(ln)
    return "\n".join(out).rstrip() + "\n"


def _extract_release_highlights(changelog_text: str, version: str) -> str:
    capturing, extracted = False, []
    base_ver = re.sub(r"-(?:alpha|beta|rc|nightly|hf)\.\d+$", "", version, flags=re.IGNORECASE)
    for ln in changelog_text.splitlines():
        if (
            ln.startswith(f"## [{version}]")
            or ln.startswith(f"## [v{version}]")
            or ln.startswith(f"## [{base_ver}]")
            or ln.startswith(f"## [v{base_ver}]")
        ):
            capturing = True
            continue
        if capturing and ln.startswith("## ["):
            break
        if capturing:
            extracted.append(ln)
    return "\n".join(extracted).strip()


def compile_release_docs(
    version: str,
    target_dir: Path,
    *,
    online_exe_name: str = "",
    offline_exe_name: str = "",
    portable_zip_name: str = "",
) -> list[Path]:
    """Generate sanitized README.md, FEATURES.md, RELEASE_NOTES.md, and CHANGELOG.md in target_dir."""
    target_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    (target_dir / "README.md").write_text(compile_user_guide_markdown(), encoding="utf-8", newline="\n")
    written.append(target_dir / "README.md")

    features_src = PROJECT_CONTAINER / "FEATURES.md"
    if features_src.exists():
        cleaned_feat = sanitize_doc_text(features_src.read_text(encoding="utf-8"))
        live_lines = [
            ln
            for ln in cleaned_feat.splitlines()
            if not ln.lstrip().startswith("- [ ]")
            and not re.search(r"\|\s*`?(?:Planned|Roadmapped|In-Dev)`?\s*\|", ln, re.IGNORECASE)
        ]
        (target_dir / "FEATURES.md").write_text("\n".join(live_lines).rstrip() + "\n", encoding="utf-8", newline="\n")
        written.append(target_dir / "FEATURES.md")

    changelog_src = PROJECT_CONTAINER / "CHANGELOG.md"
    cleaned_changelog = ""
    if changelog_src.exists():
        cleaned_changelog = trim_changelog_minors(
            sanitize_doc_text(changelog_src.read_text(encoding="utf-8")),
            max_minors=3,
        )
        (target_dir / "CHANGELOG.md").write_text(cleaned_changelog, encoding="utf-8", newline="\n")
        written.append(target_dir / "CHANGELOG.md")

    highlights = _extract_release_highlights(cleaned_changelog, version) if cleaned_changelog else ""
    if not highlights:
        highlights = (
            f"### Highlights\n\n"
            f"- **Redroom v{version}:** Embedded Python 3.13 + cp313 wheelhouse runtime, "
            f"Foundation StandardInstallerHost wizard, StreamItAll Mother suite integration, dual Online/Offline Windows setup EXEs, and portable archive."
        )
    notes = (
        f"# Redroom v{version} — Release Notes\n\n"
        f"- **Release Version:** `v{version}`\n"
        f"- **Online Setup (Default):** `{online_exe_name or f'Redroom-Setup-v{version}-win-x64.exe'}`\n"
        f"- **Offline Setup (Zero Network):** `{offline_exe_name or f'Redroom-Offline-Setup-v{version}-win-x64.exe'}`\n"
        f"- **Portable Archive:** `{portable_zip_name or f'Redroom-v{version}-win-x64-Portable.zip'}`\n"
        f"- **Built At (UTC):** `{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}`\n\n"
        f"{highlights}\n"
    )
    (target_dir / "RELEASE_NOTES.md").write_text(sanitize_doc_text(notes), encoding="utf-8", newline="\n")
    written.append(target_dir / "RELEASE_NOTES.md")
    return written


def build_portable_zip(stage_dir: Path, docs_dir: Path, portable_zip_path: Path) -> tuple[int, str]:
    """Build deterministic Portable.zip from Builds/v<Version>/* + 4 sanitized .md docs (zero *Setup*.exe)."""
    portable_zip_path.parent.mkdir(parents=True, exist_ok=True)
    fixed_dt = (2026, 1, 1, 0, 0, 0)
    seen: set[str] = set()

    with zipfile.ZipFile(portable_zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for fp in sorted(stage_dir.rglob("*")):
            if not fp.is_file():
                continue
            rel = fp.relative_to(stage_dir).as_posix()
            if fp.name.lower() == "agents.md":
                raise RuntimeError(f"Portable release violation: AGENTS.md present in staging '{rel}'.")
            if "setup" in fp.name.lower() and fp.suffix.lower() == ".exe":
                raise RuntimeError(f"Portable release violation: installer executable in staging '{rel}'.")
            zi = zipfile.ZipInfo(filename=rel, date_time=fixed_dt)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            zf.writestr(zi, fp.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
            seen.add(rel)

        for doc_name in RELEASE_DOC_NAMES:
            doc_path = docs_dir / doc_name
            if doc_path.is_file() and doc_name not in seen:
                zi = zipfile.ZipInfo(filename=doc_name, date_time=fixed_dt)
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.external_attr = 0o644 << 16
                zf.writestr(zi, doc_path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)

    with zipfile.ZipFile(portable_zip_path, "r") as zf:
        names = zf.namelist()
        bad = [n for n in names if "setup" in Path(n).name.lower() and n.lower().endswith(".exe")]
        if bad:
            raise RuntimeError(f"Portable ZIP contains forbidden installer executables: {bad}")
        if "app/LICENSE" not in names:
            raise RuntimeError("Portable ZIP is missing required app/LICENSE.")
        if any(Path(n).name.lower() == "agents.md" for n in names):
            raise RuntimeError("Portable ZIP contains forbidden AGENTS.md.")

    size_bytes = portable_zip_path.stat().st_size
    digest = sha256_file(portable_zip_path).lower()
    log(f"Built Portable archive {portable_zip_path.name} ({size_bytes:,} bytes, SHA-256={digest}).")
    return size_bytes, digest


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
    """Write a build-stamped installer.manifest.json for onlineSetup or offlineSetup."""
    data = json.loads((manifest_src or INSTALLER_MANIFEST_SRC).read_text(encoding="utf-8"))
    data["version"] = version
    data["updatedAtUtc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data["installerDeliveryKind"] = delivery_kind
    data["payloadDownloadUrl"] = f"{_REPO_URL_BASE}/v{version}/{portable_zip_name}"
    data["payloadAssets"] = [
        {
            "installProfile": "full",
            "fileName": portable_zip_name,
            "expectedSizeBytes": int(portable_size_bytes),
            "expectedSha256": portable_sha256.lower(),
            "relativeSubdir": "",
        }
    ]
    dest_manifest.parent.mkdir(parents=True, exist_ok=True)
    dest_manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return dest_manifest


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

        res = subprocess.run(cmd, cwd=str(tmp_root), capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL)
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


def _verify_built_setup_exe(exe_path: Path, *, verify_payload: bool) -> None:
    args = [str(exe_path), "--verify" if verify_payload else "--version"]
    res = subprocess.run(args, capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL)
    if res.returncode != 0:
        raise RuntimeError(
            f"Built setup verification failed ({args}): exit={res.returncode}\n"
            f"STDOUT: {res.stdout}\nSTDERR: {res.stderr}"
        )
    log(f"Verified {exe_path.name} ({args[-1]} -> exit 0).")


def mirror_to_latest_hardlinked(version_dir: Path, latest_dir: Path) -> None:
    """Mirror Releases/v<Version>/ -> Releases/Latest/ via NTFS hardlinks (copy fallback on OSError)."""
    clean_dir(latest_dir)
    latest_dir.mkdir(parents=True, exist_ok=True)
    for src in sorted(version_dir.iterdir()):
        if src.is_file():
            try:
                os.link(src, latest_dir / src.name)
            except OSError:
                shutil.copy2(src, latest_dir / src.name)


def compress_release_archives(releases_dir: Path, version_dir: Path, latest_dir: Path, version: str) -> tuple[Path, Path]:
    """Create Release .7z archives for v<Version> and Latest."""
    return (
        _compress_folder_to_7z(version_dir, releases_dir / f"v{version}.7z"),
        _compress_folder_to_7z(latest_dir, releases_dir / "Latest.7z"),
    )


def record_installer_history(
    version: str,
    online_exe: Path,
    offline_exe: Path,
    portable_zip: Path,
    payload_sha256: str,
    *,
    test_automation: bool = False,
    archive_dir: Path | None = None,
    cache_dir: Path | None = None,
) -> Path:
    """Append release ledger record and archive Setup EXEs to Archive/*-win-x64.7z."""
    arch_dir = archive_dir if archive_dir is not None else ARCHIVE_DIR
    bld_cache = cache_dir if cache_dir is not None else CACHE_ROOT
    arch_dir.mkdir(parents=True, exist_ok=True)
    bld_cache.mkdir(parents=True, exist_ok=True)
    history_path = bld_cache / "installer-history.json"
    history: list[dict] = []
    if history_path.exists():
        try:
            loaded = json.loads(history_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                history = loaded
        except ValueError:
            history = []

    history.append(
        {
            "version": version,
            "test_automation": bool(test_automation),
            "online_exe": online_exe.name,
            "online_sha256": sha256_file(online_exe).lower(),
            "offline_exe": offline_exe.name,
            "offline_sha256": sha256_file(offline_exe).lower(),
            "portable_zip": portable_zip.name,
            "portable_sha256": sha256_file(portable_zip).lower(),
            "payload_sha256": payload_sha256.lower(),
            "built_at_utc": datetime.now(timezone.utc).isoformat(),
        }
    )
    history_json = json.dumps(history, indent=2) + "\n"
    history_path.write_text(history_json, encoding="utf-8")

    if not test_automation:
        for exe in (online_exe, offline_exe):
            with tempfile.TemporaryDirectory() as tmp:
                shutil.copy2(exe, Path(tmp) / exe.name)
                (Path(tmp) / "installer-history.json").write_text(history_json, encoding="utf-8")
                _compress_folder_to_7z(Path(tmp), arch_dir / f"{exe.stem}.7z")
        log(f"Updated archival ledger {history_path} ({len(history)} builds) and Archive/*-win-x64.7z.")
    return history_path


def _parse_version_key(name: str) -> tuple[tuple[int, int, int], str] | None:
    m = _SEMVER_RE.match(name[:-3] if name.lower().endswith(".7z") else name)
    return ((int(m.group(1)), int(m.group(2)), int(m.group(3))), (m.group(4) or "")) if m else None


def enforce_release_retention(
    releases_dir: Path,
    current_version: str,
    *,
    collapse_current_suffix: bool = False,
) -> list[str]:
    """Enforce Standard 28 §3: keep Latest/, current + 2 prior MINORs, max 2 unpacked Full Releases."""
    removed: list[str] = []
    cur = _parse_version_key(f"v{current_version}")
    minors: set[tuple[int, int]] = {(cur[0][0], cur[0][1])} if cur else set()
    entries: list[tuple[Path, tuple[tuple[int, int, int], str]]] = []
    for item in releases_dir.iterdir():
        if item.name.lower() in {"latest", "latest.7z"}:
            continue
        if (parsed := _parse_version_key(item.name)) is not None:
            minors.add((parsed[0][0], parsed[0][1]))
            entries.append((item, parsed))
    retained_minors = sorted(minors, reverse=True)[:3]
    for item, parsed in entries:
        if (parsed[0][0], parsed[0][1]) not in retained_minors:
            clean_dir(item) if item.is_dir() else item.unlink(missing_ok=True)
            removed.append(item.name)

    full_dirs: list[tuple[Path, tuple[tuple[int, int, int], str]]] = []
    for item in releases_dir.iterdir():
        if not item.is_dir() or item.name.lower() == "latest" or (parsed := _parse_version_key(item.name)) is None:
            continue
        if parsed[1]:
            if item.name != f"v{current_version}" or collapse_current_suffix:
                arc = releases_dir / f"{item.name}.7z"
                if not arc.exists():
                    _compress_folder_to_7z(item, arc)
                clean_dir(item)
                removed.append(item.name)
        else:
            full_dirs.append((item, parsed))

    full_dirs.sort(key=lambda pair: (pair[1][0], 1 if not pair[1][1] else 0), reverse=True)
    for old_dir, _ in full_dirs[2:]:
        arc = releases_dir / f"{old_dir.name}.7z"
        if not arc.exists():
            _compress_folder_to_7z(old_dir, arc)
        clean_dir(old_dir)
        removed.append(old_dir.name)
    return removed


def ensure_central_releases_junction(releases_dir: Path) -> Path | None:
    """Ensure <ProjectsRoot>/Releases/<Group>/<Project> points to <Project>/Releases when running in canonical repo."""
    main_container = _resolve_main_project_container()
    if main_container != PROJECT_CONTAINER:
        return None
    projects_root = main_container.parent.parent
    if projects_root.name.lower() != "projects":
        return None
    central_group = projects_root / "Releases" / main_container.parent.name
    central_group.mkdir(parents=True, exist_ok=True)
    junction = central_group / main_container.name
    if not junction.exists():
        res = subprocess.run(
            ["cmd.exe", "/c", "mklink", "/J", str(junction), str(releases_dir)],
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
        )
        if res.returncode != 0:
            raise RuntimeError(
                f"Failed creating junction '{junction}' -> '{releases_dir}': {res.stderr or res.stdout}"
            )
    return junction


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

    if output_dir is not None:
        release_root = Path(output_dir).resolve()
        version_dir = release_root / f"v{version}"
        is_isolated_bundle = True
    elif test_automation:
        release_root = CACHE_ROOT / "test_automation_releases"
        version_dir = release_root / f"v{version}"
        is_isolated_bundle = True
    else:
        release_root = RELEASES_DIR
        version_dir = release_root / f"v{version}"
        is_isolated_bundle = False

    stage_dir, wheel_count = stage_clean_release_bundle(
        version,
        skip_wheels=skip_wheels,
        include_test_automation=test_automation,
        skip_signing=skip_signing,
        cert_thumbprint=cert_thumbprint,
    )

    payload_zip = CACHE_ROOT / f"payload-v{version}{'-auto' if test_automation else ''}.zip"
    payload_meta = CACHE_ROOT / f"payload-meta-v{version}{'-auto' if test_automation else ''}.json"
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

    universal.generate_sha256sums(version_dir)
    ok, errs = universal.validate_six_file_release_bundle(version_dir, allow_dual_installer=True)
    if not ok:
        raise RuntimeError("DualSetup8 validation failed:\n  - " + "\n  - ".join(errs))

    record_installer_history(
        version,
        online_exe,
        offline_exe,
        portable_zip_path,
        payload_sha,
        test_automation=test_automation,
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

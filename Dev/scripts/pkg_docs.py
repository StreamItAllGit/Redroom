# @module: scripts.pkg_docs
# @purpose: Sanitize release docs, compile USER_GUIDE chapters, and supply PII scan patterns.
# @depends-on: datetime, pathlib, re
# @exports: SENSITIVE_PATTERNS, FORBIDDEN_EXTENSIONS, sanitize_doc_text, compile_user_guide_markdown
"""Release documentation sanitization, user guide compilation, and changelog trimming."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
PROJECT_CONTAINER = DEV_ROOT.parent

SENSITIVE_PATTERNS = [
    ("Local User Profile Path", re.compile(r"(?i)C:[\\/]+Users[\\/]+(?!Public|Default)[A-Za-z0-9._-]+")),
    ("Local Workspace Path", re.compile(r"(?i)D:[\\/]+Projects[\\/]+")),
    ("Local Production Path", re.compile(r"(?i)D:[\\/]+Programs[\\/]+")),
    ("Tailscale Node Domain", re.compile(r"(?i)[A-Za-z0-9-]+\.tail[0-9a-f]+\.ts\.net")),
    (
        "Notion Collection URI",
        re.compile(r"(?i)collection://[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"),
    ),
    ("Google API Key", re.compile(r"AIza[0-9A-Za-z\-_]{35}")),
    ("OpenAI/API Secret Key", re.compile(r"sk-[A-Za-z0-9]{20,}")),
    ("GitHub Token", re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}")),
    ("Private Key Block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    (
        "OAuth Client Secret",
        re.compile(r"""(?i)(client_secret|refresh_token)\s*[:=]\s*["'][A-Za-z0-9\-_/.]{12,}["']"""),
    ),
]

FORBIDDEN_EXTENSIONS = {".pdb", ".db", ".sqlite", ".sqlite3", ".log", ".key", ".pfx"}


def sanitize_doc_text(text: str) -> str:
    """Replace local developer workbench/production paths and internal Dev/ links with portable paths."""
    cleaned = re.sub(r"(?i)file:///[dD]:/Projects/Personal/Redroom(?:/Dev)?(?:/docs)?/?", "./", text)
    cleaned = re.sub(r"(?i)file:///[dD]:/Programs/Redroom/?", "./", cleaned)
    cleaned = re.sub(r"(?i)file:///[A-Za-z]:/Projects/", "./", cleaned)
    cleaned = re.sub(r"(?i)file:///[A-Za-z]:/Programs/", "./", cleaned)
    cleaned = re.sub(r"(?i)file:///[A-Za-z]:/[^)\s\"'>]+", "./", cleaned)
    cleaned = re.sub(r"\[Dev[\\/]+([^\]]+)\]", r"[\1]", cleaned)
    cleaned = re.sub(r"\((?:\./)?Dev[\\/]+([^)]+)\)", r"(./\1)", cleaned)
    cleaned = re.sub(
        r"(?i)https?://drive\.google\.com/[^\s)\]>\"']+",
        "https://github.com/StreamItAllGit/Redroom/releases",
        cleaned,
    )
    cleaned = re.sub(
        r"(?i)[dD]:[\\/]+Projects[\\/]+Personal[\\/]+Redroom(?:[\\/]+Dev)?[\\/]*",
        lambda _: "%LOCALAPPDATA%\\Programs\\StreamItAll\\Mother\\Redroom\\",
        cleaned,
    )
    cleaned = re.sub(
        r"(?i)[dD]:[\\/]+Programs[\\/]+Redroom[\\/]*",
        lambda _: "%LOCALAPPDATA%\\Programs\\StreamItAll\\Mother\\Redroom\\",
        cleaned,
    )
    cleaned = re.sub(r"(?i)[dD]:[\\/]+Projects[\\/]+", lambda _: "<ProjectsRoot>\\", cleaned)
    cleaned = re.sub(r"(?i)[dD]:[\\/]+Programs[\\/]+", lambda _: "%LOCALAPPDATA%\\Programs\\", cleaned)
    cleaned = re.sub(
        r"(?i)C:[\\/]+Users[\\/]+(?!Public|Default|<User>)[A-Za-z0-9._-]+",
        lambda _: "C:\\Users\\<User>",
        cleaned,
    )
    cleaned = re.sub(r"(?i)[A-Za-z0-9-]+\.tail[0-9a-f]+\.ts\.net", "<your-tailscale-node>.ts.net", cleaned)
    cleaned = re.sub(
        r"(?i)collection://[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
        "<notion-ref>",
        cleaned,
    )
    return cleaned


def compile_user_guide_markdown(docs_dir: Path | None = None) -> str:
    """Compile Dev/docs/USER_GUIDE.md + flat Dev/docs/USER_GUIDE.*.md chapters into sanitized Markdown."""
    docs_root = docs_dir if docs_dir is not None else (DEV_ROOT / "docs")
    hub_path = docs_root / "USER_GUIDE.md"
    if hub_path.exists():
        hub_text = hub_path.read_text(encoding="utf-8")
    elif (PROJECT_CONTAINER / "README.md").exists():
        hub_text = (PROJECT_CONTAINER / "README.md").read_text(encoding="utf-8")
    else:
        hub_text = "# Redroom User Guide\n"

    chapter_map = {p.name: p for p in sorted(docs_root.glob("USER_GUIDE.*.md")) if p.is_file()}
    ordered_names: list[str] = []
    for ref_name in re.findall(r"(USER_GUIDE\.[A-Za-z0-9_.-]+\.md)", hub_text):
        if ref_name in chapter_map and ref_name not in ordered_names:
            ordered_names.append(ref_name)
    for chap_name in sorted(chapter_map):
        if chap_name not in ordered_names:
            ordered_names.append(chap_name)

    sections = [hub_text.rstrip()]
    for chap_name in ordered_names:
        chap_body = chapter_map[chap_name].read_text(encoding="utf-8").strip()
        if chap_body:
            sections.append(chap_body)

    compiled = sanitize_doc_text("\n\n---\n\n".join(sections)).rstrip() + "\n"
    if "## License" not in compiled:
        compiled += (
            "\n---\n\n## License & Legal\n\n"
            "- **License:** Redroom is licensed under the **Mozilla Public License 2.0 (`MPL-2.0`)**. "
            "See `app\\LICENSE` in portable or installed builds for full terms.\n"
        )
    return compiled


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

    features_src = DEV_ROOT / "docs" / "FEATURES.md"
    if not features_src.exists():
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
            f"Foundation StandardInstallerHost wizard, StreamItAll Mother suite integration, "
            f"dual Online/Offline Windows setup EXEs, and portable archive."
        )
    notes = (
        f"# Redroom v{version} — Release Notes\n\n"
        f"- **Release Version:** `v{version}`\n"
        f"- **Online Setup (Default):** `{online_exe_name or f'Redroom-Setup-v{version}-win-x64.exe'}`\n"
        f"- **Offline Setup (Zero Network):** `{offline_exe_name or f'Redroom-Offline-Setup-v{version}-win-x64.exe'}`\n"
        f"- **Portable Archive:** `{portable_zip_name or f'Redroom-v{version}-win-x64-Portable.zip'}`\n"
        f"- **Built At (UTC):** `{datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%S UTC')}`\n\n"
        f"{highlights}\n"
    )
    (target_dir / "RELEASE_NOTES.md").write_text(sanitize_doc_text(notes), encoding="utf-8", newline="\n")
    written.append(target_dir / "RELEASE_NOTES.md")
    return written

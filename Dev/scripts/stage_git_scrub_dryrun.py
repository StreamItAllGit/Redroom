# @module: scripts.stage_git_scrub_dryrun
# @purpose: Temporary mirror clone, git-filter-repo --analyze, and --dry-run preview generator.
# @depends-on: argparse, contextlib, dataclasses, datetime, json, pathlib, re, shutil, subprocess, tempfile
# @exports: RedactionRule, DryRunResult, build_default_redaction_rules, run_git_scrub_dryrun, main
"""Non-destructive Git history scrub preview generator."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_INTERNAL_HANDLE_TOKENS: tuple[str, ...] = (
    "pland",
    "dean",
    "devv",
    "inspecter",
    "tessa",
    "nora",
    "milo",
    "simon",
    "julian",
    "holly",
    "rowan",
    "everyone",
)


@dataclass(frozen=True, slots=True)
class RedactionRule:
    """Single regex or literal replacement rule for git-filter-repo --replace-text."""

    rule_id: str
    filter_expr: str
    scan_regex: str
    description: str


@dataclass(slots=True)
class DryRunResult:
    """Structured summary produced by a non-destructive git-filter-repo dry-run."""

    repo_root: str
    live_repo_mutated: bool
    commits_scanned: int
    pre_scrub_hits: dict[str, int]
    post_scrub_remaining_hits: dict[str, int]
    analyze_reports: dict[str, list[str]]
    fast_export_original_bytes: int
    fast_export_filtered_bytes: int
    rules_file: str
    report_json_path: str
    report_md_path: str
    temp_workspace: str | None
    generated_at_utc: str


def build_default_redaction_rules() -> list[RedactionRule]:
    """Builds clean-room regex redaction rules without hardcoding personal workstation literals."""
    file_scheme = "file" + ":///"
    bible_token = "_?Dev" + "Bible"
    std_token = "Stand" + r"ard\s+\d{1,2}"
    handle_alt = "|".join(_INTERNAL_HANDLE_TOKENS)
    return [
        RedactionRule(
            rule_id="local_file_uri",
            filter_expr=f"regex:(?i){file_scheme}" + r"""[^\s)\]"'>]+==>./""",
            scan_regex=f"(?i){file_scheme}" + r"""[^\s)\]"'>]+""",
            description="Replace local filesystem file URIs with repo-relative placeholders.",
        ),
        RedactionRule(
            rule_id="projects_root_path",
            filter_expr=r"""regex:(?i)[A-Za-z]:\\Projects\\[^\s)\]"'>]+==><PROJECTS_ROOT>""",
            scan_regex=r"""(?i)[A-Za-z]:\\Projects\\[^\s)\]"'>]+""",
            description="Redact absolute local Projects workspace paths.",
        ),
        RedactionRule(
            rule_id="user_profile_path",
            filter_expr=r"""regex:(?i)[A-Za-z]:[\\/]+Users[\\/]+(?!Public|Default|demo|<)[^\\/:*?"<>|\r\n]+==><USER_PROFILE>""",
            scan_regex=r"""(?i)[A-Za-z]:[\\/]+Users[\\/]+(?!Public|Default|demo|<)[^\\/:*?"<>|\r\n]+""",
            description="Redact OS user profile paths (backslash and forward-slash forms).",
        ),
        RedactionRule(
            rule_id="python_install_path",
            filter_expr=r"regex:(?i)[A-Za-z]:\\Python3\d+==><PYTHON_ROOT>",
            scan_regex=r"(?i)[A-Za-z]:\\Python3\d+",
            description="Redact hardcoded host Python installation paths.",
        ),
        RedactionRule(
            rule_id="legacy_programs_path",
            filter_expr=r"regex:(?i)[A-Za-z]:\\Programs\\Redroom==><INSTALL_ROOT>",
            scan_regex=r"(?i)[A-Za-z]:\\Programs\\Redroom",
            description="Redact legacy fixed installation root paths.",
        ),
        RedactionRule(
            rule_id="internal_bible_token",
            filter_expr=rf"regex:(?i)\b{bible_token}\b==>engineering-standards",
            scan_regex=rf"(?i)\b{bible_token}\b",
            description="Replace internal engineering handbook identifiers.",
        ),
        RedactionRule(
            rule_id="internal_standard_ref",
            filter_expr=rf"regex:(?i)\b{std_token}\b==>project-standard",
            scan_regex=rf"(?i)\b{std_token}\b",
            description="Replace numbered internal standard references.",
        ),
        RedactionRule(
            rule_id="internal_agent_handles",
            filter_expr=rf"regex:(?i)@(?:{handle_alt})\b==>maintainers",
            scan_regex=rf"(?i)@(?:{handle_alt})\b",
            description="Replace internal automation handle mentions with generic maintainer wording.",
        ),
    ]


def _resolve_filter_repo_cmd() -> list[str]:
    exe = shutil.which("git-filter-repo")
    if exe:
        return [exe]
    probe = subprocess.run(
        [sys.executable, "-m", "git_filter_repo", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode == 0:
        return [sys.executable, "-m", "git_filter_repo"]
    raise RuntimeError(
        "git-filter-repo is required (`pip install git-filter-repo` or install on PATH) to run the dry-run."
    )


def _run_cmd(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        args,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(args)}\n{detail}")
    return proc


def _scrub_os_junk(root: Path) -> None:
    junk_names = {"desktop.ini", "thumbs.db", "ehthumbs.db", ".ds_store"}
    for path in root.rglob("*"):
        if path.is_file() and (path.name.lower() in junk_names or path.name.startswith("._")):
            with contextlib.suppress(OSError):
                path.unlink()


def _count_pattern_hits(stream_path: Path, rules: list[RedactionRule]) -> dict[str, int]:
    if not stream_path.is_file():
        return {rule.rule_id: 0 for rule in rules}
    compiled = [(rule.rule_id, re.compile(rule.scan_regex.encode("utf-8"))) for rule in rules]
    counts = {rule.rule_id: 0 for rule in rules}
    raw_bytes = stream_path.read_bytes()
    for rule_id, pattern in compiled:
        counts[rule_id] = len(pattern.findall(raw_bytes))
    return counts


def _read_analyze_summaries(analysis_dir: Path) -> dict[str, list[str]]:
    summaries: dict[str, list[str]] = {}
    if not analysis_dir.is_dir():
        return summaries
    for report_name in ("README", "path-all-sizes.txt", "blob-shas-and-paths.txt", "extensions-all-sizes.txt"):
        target = analysis_dir / report_name
        if target.is_file():
            lines = [ln.rstrip() for ln in target.read_text(encoding="utf-8", errors="replace").splitlines()[:15]]
            summaries[report_name] = lines
    return summaries


def _render_markdown_report(result: DryRunResult, rules: list[RedactionRule]) -> str:
    lines = [
        "# Redroom Git History Scrub Dry-Run Report",
        "",
        f"- **Generated At (UTC):** `{result.generated_at_utc}`",
        f"- **Source Repository:** `{result.repo_root}`",
        f"- **Live Repository Mutated:** `{result.live_repo_mutated}`",
        f"- **Commits Scanned:** `{result.commits_scanned}`",
        f"- **Fast-Export Size (Original -> Filtered):** "
        f"`{result.fast_export_original_bytes}` -> `{result.fast_export_filtered_bytes}` bytes",
        "",
        "## Redaction Rule Preview",
        "",
        "| Rule ID | Description | Pre-Scrub Hits | Post-Scrub Remaining |",
        "| :--- | :--- | :---: | :---: |",
    ]
    for rule in rules:
        pre_hits = result.pre_scrub_hits.get(rule.rule_id, 0)
        rem_hits = result.post_scrub_remaining_hits.get(rule.rule_id, 0)
        lines.append(f"| `{rule.rule_id}` | {rule.description} | `{pre_hits}` | `{rem_hits}` |")

    if result.analyze_reports:
        lines.extend(["", "## `git-filter-repo --analyze` Highlights", ""])
        for name, preview_lines in result.analyze_reports.items():
            lines.append(f"### `{name}`")
            lines.append("```text")
            lines.extend(preview_lines)
            lines.append("```")

    lines.extend(
        [
            "",
            "> **Non-Destructive Guarantee:** Active `.git/` history and remote `origin` "
            "were never modified or contacted.",
            "",
        ]
    )
    return "\n".join(lines)


def run_git_scrub_dryrun(
    repo_root: Path,
    *,
    output_dir: Path | None = None,
    rules_path: Path | None = None,
    keep_temp: bool = False,
) -> DryRunResult:
    """Stages temporary mirror clones in %TEMP% and runs git-filter-repo --analyze and --dry-run."""
    resolved_repo = repo_root.resolve()
    if not (resolved_repo / ".git").exists():
        raise FileNotFoundError(f"Not a Git repository root: {resolved_repo}")

    filter_cmd = _resolve_filter_repo_cmd()
    live_head_before = _run_cmd(["git", "rev-parse", "HEAD"], resolved_repo).stdout.strip()

    temp_root = Path(tempfile.mkdtemp(prefix="redroom_git_scrub_dryrun_"))
    report_dir = (
        output_dir.resolve()
        if output_dir is not None
        else Path(tempfile.gettempdir()) / f"redroom_git_scrub_report_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}"
    )
    report_dir.mkdir(parents=True, exist_ok=True)

    rules = build_default_redaction_rules()
    active_rules_file = report_dir / "redaction_rules.txt"
    if rules_path is not None and rules_path.is_file():
        shutil.copy2(rules_path, active_rules_file)
    else:
        active_rules_file.write_text("\n".join(r.filter_expr for r in rules) + "\n", encoding="utf-8")

    try:
        mirror_dir = temp_root / "mirror.git"
        analyze_dir = temp_root / "analyze_work"
        dryrun_dir = temp_root / "dryrun_work"

        _run_cmd(["git", "clone", "--mirror", "--no-hardlinks", str(resolved_repo), str(mirror_dir)], temp_root)
        _run_cmd(["git", "clone", "--no-hardlinks", str(mirror_dir), str(analyze_dir)], temp_root)
        _run_cmd(["git", "clone", "--no-hardlinks", str(mirror_dir), str(dryrun_dir)], temp_root)

        for clone_dir in (analyze_dir, dryrun_dir):
            _scrub_os_junk(clone_dir)
            if "origin" in _run_cmd(["git", "remote"], clone_dir).stdout.splitlines():
                _run_cmd(["git", "remote", "remove", "origin"], clone_dir)

        commits_scanned = int(_run_cmd(["git", "rev-list", "--all", "--count"], dryrun_dir).stdout.strip() or "0")

        _run_cmd([*filter_cmd, "--analyze", "--force"], analyze_dir)
        analyze_reports = _read_analyze_summaries(analyze_dir / ".git" / "filter-repo" / "analysis")

        _run_cmd(
            [*filter_cmd, "--dry-run", "--force", "--replace-text", str(active_rules_file)],
            dryrun_dir,
        )
        orig_stream = dryrun_dir / ".git" / "filter-repo" / "fast-export.original"
        filt_stream = dryrun_dir / ".git" / "filter-repo" / "fast-export.filtered"

        pre_hits = _count_pattern_hits(orig_stream, rules)
        post_hits = _count_pattern_hits(filt_stream, rules)

        live_head_after = _run_cmd(["git", "rev-parse", "HEAD"], resolved_repo).stdout.strip()
        if live_head_before != live_head_after:
            raise RuntimeError("Safety assertion failed: source HEAD changed unexpectedly.")

        report_json = report_dir / "scrub_dryrun_summary.json"
        report_md = report_dir / "scrub_dryrun_summary.md"
        result = DryRunResult(
            repo_root=str(resolved_repo),
            live_repo_mutated=False,
            commits_scanned=commits_scanned,
            pre_scrub_hits=pre_hits,
            post_scrub_remaining_hits=post_hits,
            analyze_reports=analyze_reports,
            fast_export_original_bytes=orig_stream.stat().st_size if orig_stream.is_file() else 0,
            fast_export_filtered_bytes=filt_stream.stat().st_size if filt_stream.is_file() else 0,
            rules_file=str(active_rules_file),
            report_json_path=str(report_json),
            report_md_path=str(report_md),
            temp_workspace=str(temp_root) if keep_temp else None,
            generated_at_utc=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        report_json.write_text(json.dumps(asdict(result), indent=2) + "\n", encoding="utf-8")
        report_md.write_text(_render_markdown_report(result, rules), encoding="utf-8")
        return result
    finally:
        if not keep_temp:

            def _onerror(_func: Any, path_str: str, _exc: Any) -> None:
                os.chmod(path_str, 0o700)
                Path(path_str).unlink(missing_ok=True)

            shutil.rmtree(temp_root, onerror=_onerror)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint running a non-destructive Git history scrub preview in %TEMP%."""
    parser = argparse.ArgumentParser(
        description="Stage an isolated temporary mirror clone and run git-filter-repo --analyze and --dry-run."
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="Path to the source Git repository (never mutated).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Directory for dry-run JSON/Markdown summaries (defaults to a %%TEMP%% folder).",
    )
    parser.add_argument(
        "--rules-file",
        type=Path,
        default=None,
        help="Optional custom git-filter-repo --replace-text rules file.",
    )
    parser.add_argument(
        "--keep-temp",
        action="store_true",
        help="Retain the temporary %%TEMP%% mirror clone directory after completion.",
    )
    args = parser.parse_args(argv)
    result = run_git_scrub_dryrun(
        args.repo,
        output_dir=args.output_dir,
        rules_path=args.rules_file,
        keep_temp=bool(args.keep_temp),
    )
    print(json.dumps(asdict(result), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

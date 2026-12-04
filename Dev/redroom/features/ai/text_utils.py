# @module: redroom.features.ai.text_utils
# @purpose: Dialogue token cleaning, JSON extraction, timestamp parsing, and VobSub window slicing.
# @depends-on: contextlib, json, re, pathlib
# @exports: STOPWORDS, clean_dialogue_fragment, extract_json_object, clean_ai_episode_title
"""Text normalization, timestamp math, JSON extraction, and VobSub window slicing helpers."""

import contextlib
import json
import re
from pathlib import Path
from typing import Any

STOPWORDS = {
    "a",
    "about",
    "above",
    "after",
    "again",
    "against",
    "all",
    "am",
    "an",
    "and",
    "any",
    "are",
    "aren't",
    "as",
    "at",
    "be",
    "because",
    "been",
    "before",
    "being",
    "below",
    "between",
    "both",
    "but",
    "by",
    "can't",
    "cannot",
    "could",
    "couldn't",
    "did",
    "didn't",
    "do",
    "does",
    "doesn't",
    "doing",
    "don't",
    "down",
    "during",
    "each",
    "few",
    "for",
    "from",
    "further",
    "had",
    "hadn't",
    "has",
    "hasn't",
    "have",
    "haven't",
    "having",
    "he",
    "he'd",
    "he'll",
    "he's",
    "her",
    "here",
    "here's",
    "hers",
    "herself",
    "him",
    "himself",
    "his",
    "how",
    "how's",
    "i",
    "i'd",
    "i'll",
    "i'm",
    "i've",
    "if",
    "in",
    "into",
    "is",
    "isn't",
    "it",
    "it's",
    "its",
    "itself",
    "let's",
    "me",
    "more",
    "most",
    "mustn't",
    "my",
    "myself",
    "no",
    "nor",
    "not",
    "of",
    "off",
    "on",
    "once",
    "only",
    "or",
    "other",
    "ought",
    "our",
    "ours",
    "ourselves",
    "out",
    "over",
    "own",
    "same",
    "shan't",
    "she",
    "she'd",
    "she'll",
    "she's",
    "should",
    "shouldn't",
    "so",
    "some",
    "such",
    "than",
    "that",
    "that's",
    "the",
    "their",
    "theirs",
    "them",
    "themselves",
    "then",
    "there",
    "there's",
    "these",
    "they",
    "they'd",
    "they'll",
    "they're",
    "they've",
    "this",
    "those",
    "through",
    "to",
    "too",
    "under",
    "until",
    "up",
    "very",
    "was",
    "wasn't",
    "we",
    "we'd",
    "we'll",
    "we're",
    "we've",
    "were",
    "weren't",
    "what",
    "what's",
    "when",
    "when's",
    "where",
    "where's",
    "which",
    "while",
    "who",
    "who's",
    "whom",
    "why",
    "why's",
    "with",
    "won't",
    "would",
    "wouldn't",
    "you",
    "you'd",
    "you'll",
    "you're",
    "you've",
    "your",
    "yours",
    "yourself",
    "yourselves",
}

_VOBSUB_TIMESTAMP_RE = re.compile(
    r"^\s*timestamp:\s*(\d{2}):(\d{2}):(\d{2}):(\d{3})\s*,",
    re.IGNORECASE,
)


def clean_dialogue_fragment(text: str, max_chars: int = 120) -> str:
    """Strips stopwords and cleanly truncates dialogue sample to high-signal tokens."""
    if not text:
        return ""
    words = re.findall(r"\b[A-Za-z0-9']+\b", text)
    filtered = [w for w in words if w.lower() not in STOPWORDS]
    cleaned = " ".join(filtered)
    if len(cleaned) <= max_chars:
        return cleaned
    truncated = cleaned[:max_chars]
    if " " in truncated:
        truncated = truncated.rsplit(" ", 1)[0]
    return truncated.strip()


def extract_json_object(text: str) -> dict[str, Any] | None:
    """Extracts first valid JSON object handling markdown fences and preamble/postscript text."""
    if not text:
        return None
    cleaned = text.strip()
    with contextlib.suppress(json.JSONDecodeError, UnicodeDecodeError):
        data = json.loads(cleaned)
        if isinstance(data, dict):
            return data

    m_block = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if m_block:
        with contextlib.suppress(json.JSONDecodeError, UnicodeDecodeError):
            data = json.loads(m_block.group(1))
            if isinstance(data, dict):
                return data

    start = cleaned.find("{")
    if start != -1:
        depth = 0
        in_string = False
        escape = False
        for idx in range(start, len(cleaned)):
            ch = cleaned[idx]
            if escape:
                escape = False
                continue
            if ch == "\\":
                escape = True
                continue
            if ch == '"':
                in_string = not in_string
                continue
            if not in_string:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        with contextlib.suppress(json.JSONDecodeError, UnicodeDecodeError):
                            data = json.loads(cleaned[start : idx + 1])
                            if isinstance(data, dict):
                                return data
    return None


def _hms_to_seconds(ts_str: str) -> float:
    """Converts HH:MM:SS(.mmm) or numeric seconds string into float seconds."""
    raw = str(ts_str or "").strip().replace(",", ".")
    if not raw:
        return 0.0
    if ":" not in raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            return 0.0
    parts = raw.split(":")
    try:
        if len(parts) == 3:
            return max(0.0, int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2]))
        if len(parts) == 2:
            return max(0.0, int(parts[0]) * 60.0 + float(parts[1]))
    except ValueError:
        return 0.0
    return 0.0


def _seconds_to_hms(sec: float) -> str:
    """Formats float seconds as HH:MM:SS."""
    s_int = max(0, round(float(sec or 0.0)))
    hh = s_int // 3600
    mm = (s_int % 3600) // 60
    ss = s_int % 60
    return f"{hh:02d}:{mm:02d}:{ss:02d}"


def _seconds_to_hms_ms(sec: float) -> str:
    """Formats float seconds as HH:MM:SS.mmm with millisecond precision."""
    total_ms = max(0, round(float(sec or 0.0) * 1000.0))
    hh = total_ms // 3_600_000
    rem = total_ms % 3_600_000
    mm = rem // 60_000
    rem = rem % 60_000
    ss = rem // 1000
    ms = rem % 1000
    return f"{hh:02d}:{mm:02d}:{ss:02d}.{ms:03d}"


def _slice_vobsub_idx_to_window(idx_path: Path, start_sec: float, end_sec: float) -> int:
    """Filters VobSub .idx timestamps to `[start_sec, end_sec]` and returns the retained cue count."""
    if not idx_path.exists():
        return 0
    try:
        raw_text = idx_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    s_bound = max(0.0, float(start_sec) - 1.0)
    e_bound = max(s_bound + 1.0, float(end_sec) + 1.0)
    out_lines: list[str] = []
    kept_cues = 0
    for line in raw_text.splitlines():
        m = _VOBSUB_TIMESTAMP_RE.match(line)
        if m:
            hh, mm, ss, ms = (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)))
            cue_sec = hh * 3600.0 + mm * 60.0 + ss + (ms / 1000.0)
            if s_bound <= cue_sec <= e_bound:
                out_lines.append(line)
                kept_cues += 1
        else:
            out_lines.append(line)
    with contextlib.suppress(OSError):
        idx_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return kept_cues


def clean_ai_episode_title(raw_title: str, show_title: str = "") -> str:
    """Strips redundant show/season/episode stem prefixes and edition suffixes from AI-returned episode titles."""
    txt = str(raw_title or "").strip()
    if not txt:
        return ""
    show_clean = str(show_title or "").strip()
    show_no_yr = re.sub(r"\s*\(\d{4}\)\s*$", "", show_clean).strip()

    txt = re.sub(
        r"\s+-\s+(?:DVD|BR|Blu-ray|WEB-DL|WEBRip|HDTV|Remux)\s*\(Original\).*$",
        "",
        txt,
        flags=re.IGNORECASE,
    ).strip()

    for _ in range(2):
        if show_no_yr:
            pat_show = (
                r"^" + re.escape(show_no_yr) + r"(?:\s*\(\d{4}\))?\s*-\s*S\d{1,2}E\d{1,3}(?:\s*-\s*E?\d{1,3})?\s*-\s*"
            )
            txt = re.sub(pat_show, "", txt, flags=re.IGNORECASE).strip()
        txt = re.sub(
            r"^(?:.*?\(\d{4}\)\s*-\s*)?S\d{1,2}E\d{1,3}(?:\s*-\s*E?\d{1,3})?\s*-\s*",
            "",
            txt,
            flags=re.IGNORECASE,
        ).strip()

    low = txt.lower()
    if not txt or re.fullmatch(r"s\d{1,2}e\d{1,3}(?:\s*-\s*e?\d{1,3})?", low):
        return ""
    if show_clean and low in (show_clean.lower(), show_no_yr.lower()):
        return ""
    return txt

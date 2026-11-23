# @module: redroom.core.hashing
# @purpose: Single-pass streaming CRC32 + MD5 + SHA1 + SHA256 file hasher and Universal Sister-App Hash Sidecar v1 formatter/parser.
# @depends-on: dataclasses, hashlib, pathlib, re, typing, zlib
# @exports: StreamHashDigest, compute_stream_hashes, compute_file_hashes_single_pass, compute_crc32_hex, compute_sha256_hex, format_hash_sidecar_v1, parse_hash_sidecar_v1, write_hash_sidecar, read_hash_sidecar

from __future__ import annotations

import hashlib
import re
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

_SIDECAR_LINE_RE = re.compile(
    r"^(?:#\s*Container:\s*(?P<c_name>[^|]+)\|\s*SIZE:\s*(?P<c_size>\d+)\s*\|\s*CRC32:\s*(?P<c_crc>[0-9A-Fa-f]{8}))"
    r"|(?:FILE:\s*(?P<f_name>[^|]+)\|\s*SIZE:\s*(?P<f_size>\d+)\s*\|\s*CRC32:\s*(?P<f_crc>[0-9A-Fa-f]{8})"
    r"(?:\s*\|\s*MD5:\s*(?P<f_md5>[0-9A-Fa-f]*))?(?:\s*\|\s*SHA1:\s*(?P<f_sha1>[0-9A-Fa-f]*))?)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class StreamHashDigest:
    """Immutable single-pass hash digest for a media file or hash sidecar entry."""

    filename: str
    size_bytes: int
    crc32: str
    md5: str = ""
    sha1: str = ""
    sha256: str = ""


def compute_stream_hashes(
    file_path: str | Path,
    *,
    include_md5: bool = False,
    include_sha1: bool = False,
    include_sha256: bool = False,
    chunk_size: int = 8 * 1024 * 1024,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> StreamHashDigest:
    """Computes uppercase CRC32 and optional MD5/SHA1/SHA256 digests in one streaming read pass."""
    target = Path(file_path)
    total_size = int(target.stat().st_size)
    crc_val = 0
    md5_hasher = hashlib.md5() if include_md5 else None
    sha1_hasher = hashlib.sha1() if include_sha1 else None
    sha256_hasher = hashlib.sha256() if include_sha256 else None
    bytes_read = 0
    block_bytes = max(65536, int(chunk_size))

    with target.open("rb") as fh:
        while True:
            buf = fh.read(block_bytes)
            if not buf:
                break
            crc_val = zlib.crc32(buf, crc_val)
            if md5_hasher is not None:
                md5_hasher.update(buf)
            if sha1_hasher is not None:
                sha1_hasher.update(buf)
            if sha256_hasher is not None:
                sha256_hasher.update(buf)
            bytes_read += len(buf)
            if progress_callback is not None:
                progress_callback(bytes_read, total_size)

    return StreamHashDigest(
        filename=target.name,
        size_bytes=bytes_read,
        crc32=f"{crc_val & 0xFFFFFFFF:08X}",
        md5=md5_hasher.hexdigest().upper() if md5_hasher is not None else "",
        sha1=sha1_hasher.hexdigest().upper() if sha1_hasher is not None else "",
        sha256=sha256_hasher.hexdigest().lower() if sha256_hasher is not None else "",
    )


def compute_file_hashes_single_pass(
    file_path: str | Path,
    include_md5: bool = False,
    include_sha1: bool = False,
    chunk_size: int = 8 * 1024 * 1024,
    progress_callback: Optional[Callable[[int, int], None]] = None,
    include_sha256: bool = False,
) -> StreamHashDigest:
    """Backward-compatible positional wrapper over `compute_stream_hashes`."""
    return compute_stream_hashes(
        file_path=file_path,
        include_md5=include_md5,
        include_sha1=include_sha1,
        include_sha256=include_sha256,
        chunk_size=chunk_size,
        progress_callback=progress_callback,
    )


def compute_crc32_hex(file_path: str | Path, chunk_size: int = 8 * 1024 * 1024) -> tuple[str, int]:
    """Computes uppercase 8-hex CRC32 and byte size for `file_path`."""
    digest = compute_stream_hashes(file_path, chunk_size=chunk_size)
    return digest.crc32, digest.size_bytes


def compute_sha256_hex(file_path: str | Path, chunk_size: int = 8 * 1024 * 1024) -> tuple[str, int]:
    """Computes lowercase 64-hex SHA-256 and byte size for `file_path`."""
    target = Path(file_path)
    hasher = hashlib.sha256()
    bytes_read = 0
    block_bytes = max(65536, int(chunk_size))
    with target.open("rb") as fh:
        while True:
            buf = fh.read(block_bytes)
            if not buf:
                break
            hasher.update(buf)
            bytes_read += len(buf)
    return hasher.hexdigest().lower(), bytes_read


def format_hash_sidecar_v1(
    filename: str,
    size_bytes: int,
    crc32_hex: str,
    md5_hex: str = "",
    sha1_hex: str = "",
) -> str:
    """Formats a Universal Sister-App Hash Sidecar v1 document."""
    crc_clean = (crc32_hex or "").strip().upper()
    return (
        "# Format: Universal Sister-App Hash Sidecar v1\n"
        f"# Container: {filename} | SIZE: {int(size_bytes)} | CRC32: {crc_clean}\n"
        f"FILE: {filename} | SIZE: {int(size_bytes)} | CRC32: {crc_clean} "
        f"| MD5: {(md5_hex or '').strip().upper()} | SHA1: {(sha1_hex or '').strip().upper()}\n"
    )


def parse_hash_sidecar_v1(content: str, expected_size: Optional[int] = None) -> Optional[StreamHashDigest]:
    """Parses a Universal Sister-App Hash Sidecar v1 text block and validates size_bytes when provided."""
    for raw_line in (content or "").splitlines():
        match = _SIDECAR_LINE_RE.search(raw_line.strip())
        if not match:
            continue
        name = (match.group("f_name") or match.group("c_name") or "").strip()
        sz_s = match.group("f_size") or match.group("c_size")
        crc_s = match.group("f_crc") or match.group("c_crc")
        if not sz_s or not crc_s:
            continue
        try:
            sz_val = int(sz_s)
        except ValueError:
            continue
        if expected_size is not None and sz_val != int(expected_size):
            continue
        return StreamHashDigest(
            filename=name,
            size_bytes=sz_val,
            crc32=crc_s.upper(),
            md5=(match.group("f_md5") or "").strip().upper(),
            sha1=(match.group("f_sha1") or "").strip().upper(),
        )
    return None


def write_hash_sidecar(
    media_path: str | Path,
    crc32_hex: str,
    size_bytes: Optional[int] = None,
    md5_hex: str = "",
    sha1_hex: str = "",
) -> Optional[Path]:
    """Writes `<media_path>.hash` sidecar alongside `media_path`."""
    target = Path(media_path)
    crc_clean = (crc32_hex or "").strip().upper()
    if len(crc_clean) != 8 or not all(ch in "0123456789ABCDEF" for ch in crc_clean):
        return None
    if size_bytes is None:
        try:
            size_bytes = int(target.stat().st_size)
        except OSError:
            return None
    sidecar_path = target.with_name(f"{target.name}.hash")
    payload = format_hash_sidecar_v1(target.name, size_bytes, crc_clean, md5_hex=md5_hex, sha1_hex=sha1_hex)
    try:
        sidecar_path.write_text(payload, encoding="utf-8", newline="\n")
        return sidecar_path
    except OSError:
        return None


def read_hash_sidecar(media_path: str | Path, expected_size: Optional[int] = None) -> Optional[StreamHashDigest]:
    """Reads `<media_path>.hash` and returns parsed `StreamHashDigest` if size matches."""
    target = Path(media_path)
    sidecar_path = target.with_name(f"{target.name}.hash")
    if not sidecar_path.exists():
        return None
    if expected_size is None:
        try:
            expected_size = int(target.stat().st_size)
        except OSError:
            return None
    try:
        content = sidecar_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    return parse_hash_sidecar_v1(content, expected_size=expected_size)

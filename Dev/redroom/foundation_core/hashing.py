# @module: redroom.foundation_core.hashing
# @purpose: Single-pass streaming CRC32 + MD5 + SHA1 + SHA256 file hasher and Universal Sister-App Hash Sidecar v1 formatter/parser (Standard 17 §6.2).
# @depends-on: dataclasses, hashlib, pathlib, re, typing, zlib
# @exports: StreamHashDigest, compute_file_hashes_single_pass, compute_crc32_hex, compute_sha256_hex, format_hash_sidecar_v1, parse_hash_sidecar_v1

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
from typing import Callable, Optional
import zlib

_SIDECAR_LINE_RE = re.compile(
    r"^(?:#\s*Container:\s*(?P<c_name>[^|]+)\|\s*SIZE:\s*(?P<c_size>\d+)\s*\|\s*CRC32:\s*(?P<c_crc>[0-9A-Fa-f]{8}))"
    r"|(?:FILE:\s*(?P<f_name>[^|]+)\|\s*SIZE:\s*(?P<f_size>\d+)\s*\|\s*CRC32:\s*(?P<f_crc>[0-9A-Fa-f]{8})"
    r"(?:\s*\|\s*MD5:\s*(?P<f_md5>[0-9A-Fa-f]*))?(?:\s*\|\s*SHA1:\s*(?P<f_sha1>[0-9A-Fa-f]*))?)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class StreamHashDigest:
    filename: str
    size_bytes: int
    crc32: str
    md5: str = ""
    sha1: str = ""


def compute_file_hashes_single_pass(
    file_path: str | Path,
    include_md5: bool = False,
    include_sha1: bool = False,
    chunk_size: int = 8 * 1024 * 1024,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> StreamHashDigest:
    """Computes uppercase 8-hex CRC32 (and optionally MD5/SHA1) in a single streaming read pass."""
    target = Path(file_path)
    total_size = int(target.stat().st_size)
    crc_val = 0
    md5_hasher = hashlib.md5() if include_md5 else None
    sha1_hasher = hashlib.sha1() if include_sha1 else None
    bytes_read = 0

    with target.open("rb") as fh:
        while True:
            buf = fh.read(max(65536, int(chunk_size)))
            if not buf:
                break
            crc_val = zlib.crc32(buf, crc_val)
            if md5_hasher is not None:
                md5_hasher.update(buf)
            if sha1_hasher is not None:
                sha1_hasher.update(buf)
            bytes_read += len(buf)
            if progress_callback is not None:
                progress_callback(bytes_read, total_size)

    return StreamHashDigest(
        filename=target.name,
        size_bytes=bytes_read,
        crc32=f"{crc_val & 0xFFFFFFFF:08X}",
        md5=md5_hasher.hexdigest().upper() if md5_hasher is not None else "",
        sha1=sha1_hasher.hexdigest().upper() if sha1_hasher is not None else "",
    )


def compute_crc32_hex(file_path: str | Path, chunk_size: int = 8 * 1024 * 1024) -> tuple[str, int]:
    """Computes uppercase 8-hex CRC32 and byte size for `file_path`."""
    digest = compute_file_hashes_single_pass(file_path, chunk_size=chunk_size)
    return digest.crc32, digest.size_bytes


def compute_sha256_hex(file_path: str | Path, chunk_size: int = 8 * 1024 * 1024) -> tuple[str, int]:
    """Computes lowercase 64-hex SHA-256 and byte size for `file_path`."""
    target = Path(file_path)
    hasher = hashlib.sha256()
    bytes_read = 0
    with target.open("rb") as fh:
        while True:
            buf = fh.read(max(65536, int(chunk_size)))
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
    """Formats a Standard 17 §6.2 Universal Sister-App Hash Sidecar v1 document."""
    crc_clean = (crc32_hex or "").strip().upper()
    return (
        "# Format: Universal Sister-App Hash Sidecar v1\n"
        f"# Container: {filename} | SIZE: {int(size_bytes)} | CRC32: {crc_clean}\n"
        f"FILE: {filename} | SIZE: {int(size_bytes)} | CRC32: {crc_clean} | MD5: {(md5_hex or '').strip().upper()} | SHA1: {(sha1_hex or '').strip().upper()}\n"
    )


def parse_hash_sidecar_v1(content: str, expected_size: Optional[int] = None) -> Optional[StreamHashDigest]:
    """Parses a Universal Sister-App Hash Sidecar v1 text block and validates size_bytes when provided."""
    for raw_line in (content or "").splitlines():
        m = _SIDECAR_LINE_RE.search(raw_line.strip())
        if not m:
            continue
        name = (m.group("f_name") or m.group("c_name") or "").strip()
        sz_s = m.group("f_size") or m.group("c_size")
        crc_s = m.group("f_crc") or m.group("c_crc")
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
            md5=(m.group("f_md5") or "").strip().upper(),
            sha1=(m.group("f_sha1") or "").strip().upper(),
        )
    return None

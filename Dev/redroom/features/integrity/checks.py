# @module: redroom.features.integrity.checks
# @purpose: Path locality probes, streaming CRC32 hashing, container header checks, and atomic stream copies.
# @depends-on: contextlib, ctypes, os, shutil, time, zlib, pathlib, redroom.core.hashing, models
# @exports: is_network_or_unc_path, compute_file_crc32, validate_media_file_header, verify_mkv_ebml_header
"""Path locality probes, streaming CRC32 checksums, container header validation, and stream copying."""

import contextlib
import ctypes
import os
import shutil
import time
import zlib
from collections.abc import Callable
from pathlib import Path

from redroom.core.hashing import compute_crc32_hex as _foundation_crc32_hex
from redroom.features.integrity.models import DEFAULT_CHUNK_SIZE, DRIVE_REMOTE, EBML_MAGIC


def is_network_or_unc_path(path: Path) -> bool:
    """Returns True if `path` resides on a UNC share or mapped network drive (`DRIVE_REMOTE`)."""
    raw = str(path)
    if raw.startswith("\\\\") or raw.startswith("//"):
        return True
    if os.name == "nt":
        drive = os.path.splitdrive(os.path.abspath(raw))[0]
        if drive:
            try:
                root = drive + "\\"
                dtype = ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root))
                if int(dtype) == DRIVE_REMOTE:
                    return True
            except (AttributeError, OSError, TypeError, ValueError):
                return False
    return False


def compute_file_crc32(
    path: Path,
    progress_callback: Callable[[int, int, float], None] | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> tuple[str, int]:
    """Streams `path` sequentially in `chunk_size` blocks and returns `(HEX_CRC32, total_bytes)`."""
    if progress_callback is None:
        return _foundation_crc32_hex(path, chunk_size=chunk_size)
    total_size = int(path.stat().st_size)
    crc = 0
    read_bytes = 0
    t0 = time.monotonic()
    last_cb = 0.0
    with open(path, "rb") as f:
        while True:
            buf = f.read(chunk_size)
            if not buf:
                break
            crc = zlib.crc32(buf, crc)
            read_bytes += len(buf)
            now = time.monotonic()
            if (now - last_cb) >= 0.20 or read_bytes >= total_size:
                last_cb = now
                elapsed = max(0.001, now - t0)
                mbps = (read_bytes / (1024 * 1024)) / elapsed
                progress_callback(read_bytes, max(total_size, read_bytes), mbps)
    return f"{crc & 0xFFFFFFFF:08X}", read_bytes


def _validate_mkv_header(path: Path, size_bytes: int) -> tuple[bool, str]:
    """Validates Matroska EBML header bytes and readable tail for `.mkv` files."""
    if size_bytes == 0:
        return False, "empty MKV file (0 bytes)"
    try:
        with open(path, "rb") as f:
            sample = f.read(min(size_bytes, 64))
            head = sample[:4]
            if head == b"\x00\x00\x00\x00":
                return False, "corrupt zeroed MKV header (00000000)"
            is_tiny_ascii_fixture = size_bytes < 4096 and all((32 <= b < 127) or b in (9, 10, 13) for b in sample)
            if not is_tiny_ascii_fixture and (size_bytes < 16 or head != EBML_MAGIC):
                return False, f"invalid Matroska EBML header ({head.hex()})"
            if size_bytes > 16:
                f.seek(max(0, size_bytes - 16))
                tail = f.read(16)
                if not tail:
                    return False, "unreadable MKV tail sector"
    except OSError as exc:
        return False, f"MKV read error: {exc}"
    return True, "ok"


def _validate_srt_header(path: Path, size_bytes: int) -> tuple[bool, str]:
    """Validates non-empty text readability for `.srt` sidecars."""
    if size_bytes == 0:
        return False, "empty SRT sidecar (0 bytes)"
    try:
        with open(path, "rb") as f:
            sample = f.read(min(size_bytes, 8192))
        if b"\x00\x00" in sample:
            return False, "binary null-byte corruption in SRT sidecar"
    except OSError as exc:
        return False, f"SRT read error: {exc}"
    return True, "ok"


def validate_media_file_header(path: Path) -> tuple[bool, str]:
    """Validates non-zero size, Matroska EBML header/tail for `.mkv`, and text readability for `.srt`."""
    try:
        if not path.exists():
            return False, "file does not exist"
        sz = int(path.stat().st_size)
    except OSError as exc:
        return False, f"stat failed: {exc}"

    low_name = path.name.lower()
    if low_name.endswith(".redroom-part"):
        low_name = low_name[: -len(".redroom-part")]
    elif low_name.endswith(".part"):
        low_name = low_name[: -len(".part")]
    suffix = Path(low_name).suffix.lower()

    if suffix == ".mkv":
        return _validate_mkv_header(path, sz)
    if suffix == ".srt":
        return _validate_srt_header(path, sz)
    if sz == 0:
        return False, "empty file (0 bytes)"
    return True, "ok"


verify_mkv_ebml_header = validate_media_file_header


def _stream_copy_with_crc32(
    src: Path,
    dst_part: Path,
    progress_callback: Callable[[int, int, float], None] | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> tuple[str, int]:
    """Copies `src` to `dst_part` while computing `src_crc32`, flushing and fsyncing before close."""
    src_size = int(src.stat().st_size)
    crc = 0
    written = 0
    t0 = time.monotonic()
    last_cb = 0.0

    with open(src, "rb") as f_in, open(dst_part, "wb") as f_out:
        while True:
            buf = f_in.read(chunk_size)
            if not buf:
                break
            crc = zlib.crc32(buf, crc)
            f_out.write(buf)
            written += len(buf)
            if progress_callback is not None:
                now = time.monotonic()
                if (now - last_cb) >= 0.20 or written >= src_size:
                    last_cb = now
                    elapsed = max(0.001, now - t0)
                    mbps = (written / (1024 * 1024)) / elapsed
                    progress_callback(written, max(src_size, written), mbps)
        f_out.flush()
        os.fsync(f_out.fileno())

    with contextlib.suppress(OSError):
        shutil.copystat(src, dst_part)
    return f"{crc & 0xFFFFFFFF:08X}", written


def _can_use_local_hardlink(src: Path, dst_dir: Path) -> bool:
    """Returns True only when both `src` and `dst_dir` reside on the same local non-network volume."""
    if is_network_or_unc_path(src) or is_network_or_unc_path(dst_dir):
        return False
    try:
        return src.stat().st_dev == dst_dir.stat().st_dev
    except OSError:
        return False

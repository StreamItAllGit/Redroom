# @module: redroom.features.integrity.models
# @purpose: Shared constants, error types, and dataclasses for promotion integrity verification.
# @depends-on: dataclasses, pathlib
# @exports: EBML_MAGIC, DEFAULT_CHUNK_SIZE, PromotionIntegrityError, VerifiedFileRecord, PromotionReport
"""Shared constants, error types, and dataclasses for promotion integrity verification."""

from dataclasses import dataclass, field
from pathlib import Path

EBML_MAGIC = b"\x1a\x45\xdf\xa3"
DEFAULT_CHUNK_SIZE = 16 * 1024 * 1024
FAST_LOCAL_VERIFY_LIMIT_BYTES = 64 * 1024 * 1024
DRIVE_REMOTE = 4


class PromotionIntegrityError(RuntimeError):
    """Raised when a promotion fails CRC32 or I/O verification across all automatic retry/repair attempts."""


@dataclass
class VerifiedFileRecord:
    """Verification outcome for a single promoted file."""

    source_name: str
    target_path: Path
    size_bytes: int
    crc32: str = ""
    verified: bool = False
    attempts: int = 1
    repaired: bool = False
    transfer_mode: str = "copy"


@dataclass
class PromotionReport:
    """Aggregated outcome and diagnostics for a transactional item promotion."""

    ok: bool = True
    files: list[VerifiedFileRecord] = field(default_factory=list)
    total_bytes: int = 0
    total_attempts: int = 0
    repaired_files: int = 0
    elapsed_seconds: float = 0.0
    conflict_resolution: str = ""
    purged_replaced_files: list[str] = field(default_factory=list)
    mux_failures: list[str] = field(default_factory=list)
    subtitle_injection_failed: bool = False

    @property
    def primary_mkv_crc32(self) -> str:
        """Returns the verified CRC32 hex digest for the primary MKV file, if present."""
        for rec in self.files:
            if rec.target_path.suffix.lower() == ".mkv" and rec.crc32:
                return rec.crc32
        return ""

# @module: redroom.features.integrity
# @purpose: Modular promotion integrity, CRC32 verification, ledger, and self-healing subpackage.
# @depends-on: checks, cleanup, ledger, models, planning, promote
# @exports: IntegrityLedger, PromotionIntegrityError, PromotionReport, VerifiedFileRecord, transactional_promote_item
"""Modular promotion integrity, CRC32 verification, ledger, and self-healing subpackage."""

from redroom.features.integrity.checks import (
    _can_use_local_hardlink,
    _stream_copy_with_crc32,
    compute_file_crc32,
    is_network_or_unc_path,
    validate_media_file_header,
    verify_mkv_ebml_header,
)
from redroom.features.integrity.ledger import IntegrityLedger
from redroom.features.integrity.models import (
    DEFAULT_CHUNK_SIZE,
    DRIVE_REMOTE,
    EBML_MAGIC,
    FAST_LOCAL_VERIFY_LIMIT_BYTES,
    PromotionIntegrityError,
    PromotionReport,
    VerifiedFileRecord,
)
from redroom.features.integrity.promote import transactional_promote_item

__all__ = [
    "DEFAULT_CHUNK_SIZE",
    "DRIVE_REMOTE",
    "EBML_MAGIC",
    "FAST_LOCAL_VERIFY_LIMIT_BYTES",
    "IntegrityLedger",
    "PromotionIntegrityError",
    "PromotionReport",
    "VerifiedFileRecord",
    "_can_use_local_hardlink",
    "_stream_copy_with_crc32",
    "compute_file_crc32",
    "is_network_or_unc_path",
    "transactional_promote_item",
    "validate_media_file_header",
    "verify_mkv_ebml_header",
]

# @module: redroom.core.integrity
# @purpose: Backward-compatible facade for transactional promotion verification, CRC32 checksums, and ledger.
# @depends-on: ctypes, json, os, re, shutil, threading, time, uuid, zlib, redroom.features.integrity
# @exports: IntegrityLedger, PromotionIntegrityError, PromotionReport, VerifiedFileRecord, transactional_promote_item
"""Transactional promotion verification, CRC32 checksums, and integrity ledger facade."""

import ctypes as ctypes
import json as json
import os as os
import re as re
import shutil as shutil
import threading as threading
import time as time
import uuid as uuid
import zlib as zlib

from redroom.core.coexistence import (
    acquire_directory_hklock as acquire_directory_hklock,
    has_active_foreign_hklock as has_active_foreign_hklock,
    try_read_mkv_hash_sidecar as try_read_mkv_hash_sidecar,
    write_mkv_hash_sidecar as write_mkv_hash_sidecar,
)
from redroom.core.config import (
    RedroomConfig as RedroomConfig,
    safe_unlink as safe_unlink,
)
from redroom.core.hashing import compute_crc32_hex as _foundation_crc32_hex
from redroom.features.integrity.checks import (
    _can_use_local_hardlink as _can_use_local_hardlink,
    _stream_copy_with_crc32 as _stream_copy_with_crc32,
    compute_file_crc32 as compute_file_crc32,
    is_network_or_unc_path as is_network_or_unc_path,
    validate_media_file_header as validate_media_file_header,
    verify_mkv_ebml_header as verify_mkv_ebml_header,
)
from redroom.features.integrity.ledger import IntegrityLedger as IntegrityLedger
from redroom.features.integrity.models import (
    DEFAULT_CHUNK_SIZE as DEFAULT_CHUNK_SIZE,
    DRIVE_REMOTE as DRIVE_REMOTE,
    EBML_MAGIC as EBML_MAGIC,
    FAST_LOCAL_VERIFY_LIMIT_BYTES as FAST_LOCAL_VERIFY_LIMIT_BYTES,
    PromotionIntegrityError as PromotionIntegrityError,
    PromotionReport as PromotionReport,
    VerifiedFileRecord as VerifiedFileRecord,
)
from redroom.features.integrity.promote import transactional_promote_item as transactional_promote_item

__all__ = [
    "DEFAULT_CHUNK_SIZE",
    "DRIVE_REMOTE",
    "EBML_MAGIC",
    "FAST_LOCAL_VERIFY_LIMIT_BYTES",
    "IntegrityLedger",
    "PromotionIntegrityError",
    "PromotionReport",
    "RedroomConfig",
    "VerifiedFileRecord",
    "_can_use_local_hardlink",
    "_foundation_crc32_hex",
    "_stream_copy_with_crc32",
    "acquire_directory_hklock",
    "compute_file_crc32",
    "ctypes",
    "has_active_foreign_hklock",
    "is_network_or_unc_path",
    "json",
    "os",
    "re",
    "safe_unlink",
    "shutil",
    "threading",
    "time",
    "transactional_promote_item",
    "try_read_mkv_hash_sidecar",
    "uuid",
    "validate_media_file_header",
    "verify_mkv_ebml_header",
    "write_mkv_hash_sidecar",
    "zlib",
]

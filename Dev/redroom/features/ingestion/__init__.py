# @module: redroom.features.ingestion
# @purpose: Modular media ingestion, discovery, staging, matching, and compilation splitting package.
# @depends-on: ai_pinning, candidates, discovery, models, runner, staging, staging_paths
# @exports: WORK_UID_PATTERN, strip_work_uid, StagedItem, process_file
"""Modular ingestion subpackage for Redroom's MediaPipeline."""

from redroom.features.ingestion.ai_pinning import pin_ai_candidate_suggestion
from redroom.features.ingestion.candidates import (
    get_tv_season_episodes,
    refresh_candidates_for_item,
)
from redroom.features.ingestion.discovery import (
    GENERIC_STEM_REGEX,
    NOISE_FOLDER_REGEX,
    clean_raw_title_token,
    clean_title_from_path,
    extract_title_candidates_from_path,
    has_individual_disc_episode_siblings,
    infer_disc_episode_index,
    is_probable_compilation_file,
    order_standalone_before_compilations,
    scan_source,
)
from redroom.features.ingestion.models import WORK_UID_PATTERN, StagedItem, strip_work_uid
from redroom.features.ingestion.runner import process_file
from redroom.features.ingestion.staging import (
    compute_working_uid,
    get_covered_episodes,
    load_staged_items,
    safe_link_or_copy,
    save_staged_meta,
)
from redroom.features.ingestion.staging_paths import (
    resolve_staging_paths,
    restage_item,
)

__all__ = [
    "GENERIC_STEM_REGEX",
    "NOISE_FOLDER_REGEX",
    "WORK_UID_PATTERN",
    "StagedItem",
    "clean_raw_title_token",
    "clean_title_from_path",
    "compute_working_uid",
    "extract_title_candidates_from_path",
    "get_covered_episodes",
    "get_tv_season_episodes",
    "has_individual_disc_episode_siblings",
    "infer_disc_episode_index",
    "is_probable_compilation_file",
    "load_staged_items",
    "order_standalone_before_compilations",
    "pin_ai_candidate_suggestion",
    "process_file",
    "refresh_candidates_for_item",
    "resolve_staging_paths",
    "restage_item",
    "safe_link_or_copy",
    "save_staged_meta",
    "scan_source",
    "strip_work_uid",
]

# @module: redroom.features.ai
# @purpose: Modular AI disambiguation, runtime discovery, forensic toolchains, and folder solvers.
# @depends-on: batch_consult, candidate_pool, cli_runner, consult_ladder, folder_solver, runtime_discovery
# @exports: text_utils, runtime_discovery, cli_runner, candidate_pool, tool_registry, consult_ladder
"""Modular AI bridge subpackage for Redroom's Tier 1-4 disambiguation and folder solvers."""

from redroom.features.ai import (
    batch_consult,
    candidate_pool,
    cli_runner,
    consult_ladder,
    folder_solver,
    runtime_discovery,
    sdk_consult,
    text_utils,
    tool_registry,
    topology_scoring,
)

__all__ = [
    "batch_consult",
    "candidate_pool",
    "cli_runner",
    "consult_ladder",
    "folder_solver",
    "runtime_discovery",
    "sdk_consult",
    "text_utils",
    "tool_registry",
    "topology_scoring",
]

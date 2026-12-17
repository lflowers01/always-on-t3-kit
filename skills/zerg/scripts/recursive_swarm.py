#!/usr/bin/env python3
"""Unified recursive swarm-in-swarm validator and BFS transcript harvester.

Synthesizes:
  1. Lattice & Nested-Worktree Validator (`validate_recursive_swarm_hierarchy`)
  2. Recursive BFS Transcript Harvester (`harvest_subagent_tree`)
"""

from __future__ import annotations

from pathlib import Path
import sys

sys.dont_write_bytecode = True
_THIS_DIR = Path(__file__).resolve().parent
_s = str(_THIS_DIR)
if _s not in sys.path:
    sys.path.insert(0, _s)

from lattice_validator import (
    ValidationResult,
    is_path_contained,
    paths_overlap,
    validate_recursive_swarm_hierarchy,
)
from tree_harvester import (
    FORBIDDEN_FLASH_MODELS,
    HarvestResult,
    TAG_DESCENDANT_FLASH_LEAK,
    TAG_DESCENDANT_SILENT_DROP,
    TAG_DESCENDANT_STILL_RUNNING,
    TAG_OVERSIZED_UPWARD_RELAY,
    TAG_UNREAPED_DESCENDANT_SUBAGENTS,
    harvest_subagent_tree,
)

__all__ = [
    "FORBIDDEN_FLASH_MODELS",
    "HarvestResult",
    "TAG_DESCENDANT_FLASH_LEAK",
    "TAG_DESCENDANT_SILENT_DROP",
    "TAG_DESCENDANT_STILL_RUNNING",
    "TAG_OVERSIZED_UPWARD_RELAY",
    "TAG_UNREAPED_DESCENDANT_SUBAGENTS",
    "ValidationResult",
    "harvest_subagent_tree",
    "is_path_contained",
    "paths_overlap",
    "validate_recursive_swarm_hierarchy",
]

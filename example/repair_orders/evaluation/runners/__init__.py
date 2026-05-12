"""Evaluation runners — local and foundry execution backends."""

from .local import run_local
from .foundry import run_foundry

__all__ = ["run_local", "run_foundry"]


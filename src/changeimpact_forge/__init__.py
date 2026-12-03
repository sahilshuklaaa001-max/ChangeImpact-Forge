"""Static repository intelligence; analyzed code is never imported or run."""

from .engine import analyze_repository

__all__ = ["analyze_repository"]

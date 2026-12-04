"""Typed exception hierarchy for DecisionEngine."""

from __future__ import annotations


class DecisionEngineError(Exception):
    """Base exception for all DecisionEngine errors."""


class RequestValidationError(DecisionEngineError, ValueError):
    """Raised when an incoming request violates schema or reserved-token constraints."""


class ContextLengthError(DecisionEngineError, ValueError):
    """Raised when rendered input tokens exceed max_length (truncation is forbidden)."""


class MediaError(DecisionEngineError, ValueError):
    """Raised when an image URI/payload is invalid, disallowed, or fails to fetch/decode."""


class ModelArtifactError(DecisionEngineError, RuntimeError):
    """Raised when checkpoint, tokenizer, or calibration artifacts are invalid or mismatched."""


class SchemaAlignmentError(DecisionEngineError, ValueError):
    """Raised when a DecisionResponse diverges from its originating DecisionRequest."""

"""Domain errors. Each carries a stable machine-readable ``code``.

Processing errors are split into *permanent* failures (corrupted/encrypted/
unsupported input — retrying cannot help) and *transient* failures (timeouts,
locked database, upstream API hiccups — the job queue retries them).
"""

from __future__ import annotations


class VerityError(Exception):
    code = "INTERNAL_ERROR"
    http_status = 500
    retryable = False

    def __init__(self, message: str | None = None, *, code: str | None = None, retryable: bool | None = None,
                 details: dict | None = None):
        super().__init__(message or self.__class__.__doc__ or self.code)
        self.message = message or (self.__class__.__doc__ or self.code).strip()
        self.details = details or {}
        if code:
            self.code = code  # instance-level override of the class code
        if retryable is not None:
            self.retryable = retryable


# --- Input / processing (permanent) -----------------------------------------
class ProcessingError(VerityError):
    """Document processing failed."""

    code = "PROCESSING_FAILED"
    http_status = 422


class UnsupportedFileError(ProcessingError):
    """File type is not supported."""

    code = "UNSUPPORTED_FILE_TYPE"
    http_status = 415


class EmptyFileError(ProcessingError):
    """File is empty."""

    code = "EMPTY_FILE"


class CorruptedFileError(ProcessingError):
    """File is corrupted or truncated and could not be parsed."""

    code = "CORRUPTED_FILE"


class EncryptedFileError(ProcessingError):
    """File is password protected / encrypted."""

    code = "ENCRYPTED_FILE"


class FileTooLargeError(ProcessingError):
    """File exceeds the configured size or complexity limits."""

    code = "FILE_TOO_LARGE"
    http_status = 413


class NoContentError(ProcessingError):
    """No readable content could be extracted from the document."""

    code = "NO_READABLE_CONTENT"


# --- Transient --------------------------------------------------------------
class TransientError(VerityError):
    """A temporary failure; the operation can be retried."""

    code = "TRANSIENT_ERROR"
    http_status = 503
    retryable = True


class LLMError(VerityError):
    """The LLM provider call failed permanently (auth, refusal, invalid output).

    The pipeline treats this as non-fatal: extraction falls back to the
    deterministic extractor and the invoice is flagged for review."""

    code = "LLM_ERROR"
    http_status = 502


# --- API-level --------------------------------------------------------------
class NotFoundError(VerityError):
    """Resource not found."""

    code = "NOT_FOUND"
    http_status = 404


class ConflictError(VerityError):
    """Resource state conflict (e.g. stale version)."""

    code = "CONFLICT"
    http_status = 409


class ValidationFailed(VerityError):
    """Request validation failed."""

    code = "INVALID_REQUEST"
    http_status = 422


class AuthError(VerityError):
    """Authentication required or failed."""

    code = "UNAUTHORIZED"
    http_status = 401


class ForbiddenError(VerityError):
    """Insufficient permissions."""

    code = "FORBIDDEN"
    http_status = 403


class RateLimitedError(VerityError):
    """Too many requests."""

    code = "RATE_LIMITED"
    http_status = 429

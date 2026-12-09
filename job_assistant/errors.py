"""Exception hierarchy.

Every error the CLI is expected to show a user derives from :class:`JobAssistantError`,
so the CLI can print a clean message instead of a traceback.
"""

from __future__ import annotations


class JobAssistantError(Exception):
    """Base class for all expected, user-facing errors."""

    hint: str | None = None

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        if hint is not None:
            self.hint = hint


class ConfigError(JobAssistantError):
    """Invalid or missing configuration."""


class ProfileError(JobAssistantError):
    """The user profile is missing or invalid."""


class ResumeError(JobAssistantError):
    """A resume could not be imported or parsed."""


class NotFoundError(JobAssistantError):
    """A requested record does not exist."""


class DuplicateJobError(JobAssistantError):
    """The job already exists in the local database."""

    def __init__(self, message: str, *, existing_job_id: int, reason: str) -> None:
        super().__init__(message)
        self.existing_job_id = existing_job_id
        self.reason = reason


class DuplicateApplicationError(JobAssistantError):
    """An application for this job (or an equivalent one) was already made."""


class InvalidStatusTransitionError(JobAssistantError):
    """A job/application status change is not allowed by the state machine."""


class IngestionError(JobAssistantError):
    """A job posting could not be fetched or parsed."""


class UnsupportedSourceError(IngestionError):
    """No ingestion adapter can handle this input."""


class FetchBlockedError(IngestionError):
    """The site refused automated access (e.g. 403, CAPTCHA). We do not bypass this."""


class LLMError(JobAssistantError):
    """An LLM call failed."""


class LLMNotConfiguredError(LLMError):
    """An LLM feature was requested but no provider is configured."""

    hint = "Set LLM_PROVIDER and the matching API key in .env, or run without --llm."


class LLMRefusalError(LLMError):
    """The model declined to answer."""


class LLMResponseFormatError(LLMError):
    """The model response did not match the expected structure."""


class BrowserError(JobAssistantError):
    """Browser automation failed."""


class UnsupportedApplicationError(BrowserError):
    """No application adapter can handle this URL."""


class FormInspectionError(BrowserError):
    """The application form could not be located or inspected."""


class SubmissionBlockedError(BrowserError):
    """Raised if any code path attempts to submit an application automatically."""

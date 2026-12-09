"""Ingestion adapter interfaces.

A *URL source* turns one posting URL into a :class:`RawJobPosting`; a *board source*
lists postings from a public job-board feed. Add new sources by implementing one of
these protocols and registering it in :mod:`job_assistant.ingestion.registry`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from job_assistant.models.job import RawJobPosting
from job_assistant.utils.http import HttpClient


class UrlJobSource(ABC):
    """Fetches a single posting from its URL."""

    name: str

    def __init__(self, http: HttpClient) -> None:
        self.http = http

    @abstractmethod
    def can_handle(self, url: str) -> bool:
        """Return True if this source understands the URL."""

    @abstractmethod
    def fetch(self, url: str) -> RawJobPosting:
        """Fetch and parse the posting. Raise IngestionError on failure."""


class BoardJobSource(ABC):
    """Lists postings from a public board/feed (e.g. a company's Greenhouse board)."""

    name: str

    def __init__(self, http: HttpClient) -> None:
        self.http = http

    @abstractmethod
    def list_postings(self, board: str) -> list[RawJobPosting]:
        """Return every open posting on the board."""

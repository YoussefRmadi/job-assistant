"""Registry of ingestion sources. Order matters: specific sources before the fallback."""

from __future__ import annotations

from job_assistant.errors import UnsupportedSourceError
from job_assistant.ingestion.base import BoardJobSource, UrlJobSource
from job_assistant.ingestion.greenhouse import GreenhouseBoard, GreenhouseSource
from job_assistant.ingestion.lever import LeverBoard, LeverSource
from job_assistant.ingestion.web import WebPageSource
from job_assistant.utils.http import HttpClient

URL_SOURCES: list[type[UrlJobSource]] = [GreenhouseSource, LeverSource, WebPageSource]
BOARD_SOURCES: dict[str, type[BoardJobSource]] = {
    "greenhouse": GreenhouseBoard,
    "lever": LeverBoard,
}


def source_for_url(url: str, http: HttpClient) -> UrlJobSource:
    for source_cls in URL_SOURCES:
        source = source_cls(http)
        if source.can_handle(url):
            return source
    raise UnsupportedSourceError(
        f"No ingestion source can handle: {url}",
        hint="Use `job-assistant job paste` for this posting.",
    )


def board_source(kind: str, http: HttpClient) -> BoardJobSource:
    try:
        return BOARD_SOURCES[kind.lower()](http)
    except KeyError as exc:
        raise UnsupportedSourceError(
            f"Unknown board type '{kind}'. Supported: {', '.join(BOARD_SOURCES)}"
        ) from exc

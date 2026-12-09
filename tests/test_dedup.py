from __future__ import annotations

import pytest

from job_assistant.database.base import Database
from job_assistant.errors import IngestionError
from job_assistant.ingestion.service import IngestionService
from job_assistant.models.enums import JobSource
from job_assistant.models.job import RawJobPosting
from job_assistant.utils.http import HttpClient

DESC = (
    "Requirements:\n- 3+ years of experience with Python and SQL\n- Docker\n"
    "We build payment infrastructure for small businesses across the country and care deeply "
    "about reliability, observability and clean APIs."
)


@pytest.fixture
def service(db: Database) -> IngestionService:
    return IngestionService(db, HttpClient(), llm=None)


def _raw(**kw: object) -> RawJobPosting:
    base: dict[str, object] = {
        "title": "Backend Engineer",
        "company": "Acme",
        "description": DESC,
        "location": "Chicago, IL",
        "posting_url": "https://acme.com/jobs/1",
    }
    base.update(kw)
    return RawJobPosting(**base)  # type: ignore[arg-type]


def test_same_url_is_duplicate(service: IngestionService) -> None:
    first = service.store(_raw())
    second = service.store(
        _raw(
            posting_url="https://www.acme.com/jobs/1/?utm_source=linkedin",
            description=DESC + " Updated.",
        )
    )
    assert first.created and not second.created
    assert second.job_id == first.job_id and second.duplicate_reason == "same URL"


def test_same_external_id_is_duplicate(service: IngestionService) -> None:
    service.store(_raw(source=JobSource.GREENHOUSE, external_id="acme:1", posting_url=None))
    dup = service.store(
        _raw(
            source=JobSource.GREENHOUSE,
            external_id="acme:1",
            posting_url="https://other.example/1",
            description=DESC + " x",
        )
    )
    assert not dup.created and "posting id" in (dup.duplicate_reason or "")


def test_identical_content_is_duplicate_even_with_different_url(service: IngestionService) -> None:
    service.store(_raw())
    dup = service.store(_raw(posting_url="https://linkedin.example/view/99"))
    assert not dup.created and dup.duplicate_reason == "identical description"


def test_company_suffix_and_near_identical_text(service: IngestionService) -> None:
    service.store(_raw())
    dup = service.store(
        _raw(
            company="Acme, Inc.",
            posting_url=None,
            description=DESC.replace("small businesses", "small  businesses!!") + " Apply today.",
        )
    )
    assert not dup.created
    assert (
        "similar" in (dup.duplicate_reason or "") or dup.duplicate_reason == "identical description"
    )


def test_same_title_different_location_and_text_is_kept(service: IngestionService) -> None:
    service.store(_raw())
    other = service.store(
        _raw(
            location="Berlin, Germany",
            posting_url="https://acme.com/jobs/2",
            description="Anforderungen: Java, Kotlin und Kafka. Wir bauen "
            "Zahlungsinfrastruktur in Berlin fuer Haendler.",
        )
    )
    assert other.created


def test_different_company_same_text_url_distinct(service: IngestionService) -> None:
    a = service.store(_raw())
    b = service.store(
        _raw(
            company="Globex",
            title="Platform Engineer",
            posting_url="https://globex.com/jobs/1",
            description=DESC.replace("payment", "logistics"),
        )
    )
    assert a.created and b.created and a.job_id != b.job_id


def test_too_short_description_rejected(service: IngestionService) -> None:
    with pytest.raises(IngestionError):
        service.store(_raw(description="Great job!"))


def test_stored_job_has_requirements(service: IngestionService, db: Database) -> None:
    from job_assistant.database.repositories import JobRepository, job_to_record

    result = service.store(_raw())
    with db.session() as session:
        record = job_to_record(JobRepository(session).get(result.job_id))
    assert set(record.requirements.required_skills) == {"python", "sql", "docker", "observability"}
    assert record.requirements.min_years_experience == 3

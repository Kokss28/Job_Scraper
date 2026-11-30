from datetime import datetime, timedelta

from scrapers.linkedin.scraper import (
    get_canonical_job_id,
    has_absolute_posted_time,
    is_recent_posted_time,
    normalize_linkedin_job_url,
    parse_relative_posted_time,
)


def test_normalize_linkedin_job_url_extracts_canonical_view_url():
    url = "https://www.linkedin.com/jobs/view/4213567890/?refId=abc&trackingId=xyz"
    assert normalize_linkedin_job_url(url) == "https://www.linkedin.com/jobs/view/4213567890/"


def test_normalize_linkedin_job_url_handles_missing_url():
    assert normalize_linkedin_job_url("") == "N/A"
    assert normalize_linkedin_job_url(None) == "N/A"


def test_normalize_linkedin_job_url_falls_back_for_non_matching_urls():
    url = "https://www.linkedin.com/jobs/collections/recommended/?query=abc"
    result = normalize_linkedin_job_url(url)
    assert result.endswith("/")
    assert "?" not in result


def test_get_canonical_job_id_uses_numeric_id():
    url = "https://www.linkedin.com/jobs/view/4213567890/"
    assert get_canonical_job_id(url) == "linkedin_4213567890"


def test_get_canonical_job_id_falls_back_to_hash_for_unusual_urls():
    job_id = get_canonical_job_id("https://www.linkedin.com/jobs/collections/recommended/")
    assert job_id.startswith("linkedin_unknown_")


def test_has_absolute_posted_time_true_for_dd_mm_yyyy_hh_mm():
    assert has_absolute_posted_time("20-09-2026 10:00") is True


def test_has_absolute_posted_time_false_for_relative_text():
    assert has_absolute_posted_time("2 hours ago") is False
    assert has_absolute_posted_time("Not Specified") is False
    assert has_absolute_posted_time(None) is False


def test_parse_relative_posted_time_minutes_and_hours():
    now = datetime.now()
    parsed_minutes = parse_relative_posted_time("30 minutes ago")
    parsed_hours = parse_relative_posted_time("2 hours ago")
    assert abs((now - parsed_minutes).total_seconds() - 30 * 60) < 5
    assert abs((now - parsed_hours).total_seconds() - 2 * 3600) < 5


def test_parse_relative_posted_time_today_and_yesterday():
    now = datetime.now()
    assert abs((parse_relative_posted_time("Today") - now).total_seconds()) < 5
    yesterday = parse_relative_posted_time("Yesterday")
    assert abs((now - yesterday) - timedelta(days=1)) < timedelta(seconds=5)


def test_parse_relative_posted_time_unparsable_returns_none():
    assert parse_relative_posted_time("") is None
    assert parse_relative_posted_time("Not Specified") is None
    assert parse_relative_posted_time("gibberish text with no time info") is None


def test_is_recent_posted_time_within_window():
    assert is_recent_posted_time("30 minutes ago", max_age_hours=1) is True


def test_is_recent_posted_time_outside_window():
    assert is_recent_posted_time("3 hours ago", max_age_hours=1) is False


def test_is_recent_posted_time_unparsable_is_not_recent():
    assert is_recent_posted_time("Not Specified", max_age_hours=1) is False


def test_extract_experience_from_text_ranges_and_singles():
    from scrapers.linkedin.scraper import extract_experience_from_text

    assert extract_experience_from_text("Requires 3-5 years of hands-on experience in AWS.") == "3 to 5 years"
    assert extract_experience_from_text("Looking for 5+ years of experience with Python.") == "5+ years"
    assert extract_experience_from_text("Candidate should have minimum 4 years of experience.") == "4 years"
    assert extract_experience_from_text("Overall experience of 8 years in DevOps.") == "8 years"


def test_enrich_job_structured_experience_population():
    from unittest.mock import MagicMock, patch
    from scrapers.linkedin.scraper import enrich_job

    fake_response = MagicMock()
    fake_response.status_code = 200
    fake_element = MagicMock()
    fake_element.text = "Role description: Must have 4 to 7 years of experience in Azure and Kubernetes."
    fake_response.css.return_value = [fake_element]

    job = {
        "job_url": "https://www.linkedin.com/jobs/view/4483430798/",
        "title": "Cloud Engineer",
    }

    with patch("scrapers.linkedin.scraper.safe_fetch_get", return_value=fake_response):
        enriched = enrich_job(job)

    assert enriched.get("job_description") is not None
    assert enriched.get("full_description") is not None
    assert enriched.get("experience") == "4 to 7 years"
    assert enriched.get("min_experience_years") == "4"
    assert enriched.get("max_experience_years") == "7"


def test_linkedin_enrich_job_retries_when_response_uses_status_attr():
    from types import SimpleNamespace
    from unittest.mock import MagicMock, patch
    from scrapers.linkedin.scraper import enrich_job

    resp_429 = SimpleNamespace(status=429)
    fake_el = MagicMock()
    fake_el.text = "Full job description: 2-4 years experience in SQL and Python required."
    resp_200 = MagicMock()
    resp_200.status_code = None
    resp_200.status = 200
    resp_200.css.return_value = [fake_el]

    job = {
        "job_url": "https://www.linkedin.com/jobs/view/4496099530/",
        "title": "Data Analyst",
    }

    with patch("scrapers.linkedin.scraper.safe_fetch_get", side_effect=[resp_429, resp_200]) as mock_get, \
         patch("scrapers.linkedin.scraper.time.sleep"):
        enriched = enrich_job(job)

    assert mock_get.call_count == 2
    assert enriched.get("min_experience_years") == "2"
    assert enriched.get("max_experience_years") == "4"

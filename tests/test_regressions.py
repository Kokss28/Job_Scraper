from pipeline.normalizer import normalize_linkedin_job, normalize_naukri_job
from ml.ml_predictor import detect_explicit_specialization
from scrapers.linkedin.scraper import NOT_SPECIFIED as LINKEDIN_NOT_SPECIFIED


def test_naukri_generic_title_recovers_from_slug():
    job = normalize_naukri_job({
        "title": "Job description",
        "company": "Acme",
        "location": "Bengaluru",
        "url": "https://www.naukri.com/job-listings-senior-python-developer-acme-bengaluru-0-to-1-years-123456",
    })
    assert job.title == "senior python developer"


def test_software_architecture_is_not_civil_but_civil_engineer_is():
    assert detect_explicit_specialization(
        "Python developer building microservice architecture"
    ) != "Civil Engineering"
    assert detect_explicit_specialization(
        "Civil engineer designing structural systems"
    ) == "Civil Engineering"


def test_naukri_html_is_stripped():
    job = normalize_naukri_job({
        "title": "Python Developer",
        "url": "https://www.naukri.com/job-listings-python-developer-acme-bengaluru-1-to-2-years-1",
        "full_description": "<p>Build &amp; test</p><li>APIs</li>",
    })
    assert job.full_description == "Build & test APIs"


def test_naukri_url_supplies_min_and_max_experience():
    job = normalize_naukri_job({
        "title": "Python Developer",
        "url": "https://www.naukri.com/job-listings-python-developer-acme-bengaluru-2-to-5-years-1",
        "full_description": "2 months experience",
    })
    assert job.min_experience_years == "2"
    assert job.max_experience_years == "5"


def test_bare_degree_is_removed():
    job = normalize_linkedin_job({
        "title": "Python Developer",
        "link": "https://www.linkedin.com/jobs/view/1",
        "degree_required": "degree",
    })
    assert job.degree_required == "Not Specified"


def test_placeholder_casing_is_unified():
    assert LINKEDIN_NOT_SPECIFIED == "Not Specified"


def test_naukri_url_wins_over_fractional_experience():
    job = normalize_naukri_job({
        "title": "Python Developer",
        "url": "https://www.naukri.com/job-listings-python-developer-acme-bengaluru-0-to-1-years-1",
        "full_description": "1 month experience",
    })
    assert job.min_experience_years == "0"
    assert job.max_experience_years == "1"


def test_naukri_location_recovers_from_url_slug_when_missing():
    job = normalize_naukri_job({
        "title": "Data Analyst",
        "company": "Peroptyx",
        "url": "https://www.naukri.com/job-listings-data-analyst-odia-speaker-india-peroptyx-bhubaneswar-0-to-5-years-201126029841",
    })
    assert job.city == "Bhubaneswar"
    assert job.state == "Odisha"
    assert job.country == "India"
    assert job.min_experience_years == "0"
    assert job.max_experience_years == "5"


def test_naukri_multicity_and_remote_url_location_recovery():
    from pipeline.normalizer import normalize

    multi = normalize({
        "source": "Naukri",
        "title": "Data Analyst",
        "url": "https://www.naukri.com/job-listings-data-analyst-epam-systems-hyderabad-chennai-bengaluru-3-to-8-years-201126025035",
    })
    assert multi.city == "Hyderabad, Chennai, Bengaluru"
    assert multi.country == "India"

    remote = normalize({
        "source": "Naukri",
        "title": "Data Analyst",
        "url": "https://www.naukri.com/job-listings-data-analyst-gururo-remote-1-to-3-years-201126504887",
    })
    assert remote.city == "Remote"
    assert remote.country == "India"


def test_indeed_recovers_city_from_description_when_state_only():
    from pipeline.normalizer import normalize

    job = normalize({
        "source": "Indeed",
        "job_id": "indeed_in-123",
        "title": "Associate Engineer",
        "company": "Wipro",
        "location": "TS, India",
        "link": "https://in.indeed.com/viewjob?jk=123",
        "full_description": "Job Title: ASSOCIATE ENGINEER L1 City: Hyderabad State/Province: Telangana",
    })
    assert job.city == "Hyderabad"
    assert job.state == "Telangana"
    assert job.country == "India"


def test_clean_job_record_resolves_collected_at_and_raw_naukri_dict():
    from database import clean_job_record

    raw = {
        "job_id": "naukri_201126029841",
        "source": "Naukri",
        "title": "Data Analyst",
        "company": "Peroptyx",
        "experience": "0 to 5 years",
        "link": "https://www.naukri.com/job-listings-data-analyst-odia-speaker-india-peroptyx-bhubaneswar-0-to-5-years-201126029841",
        "collected_at": "Not Specified",
    }
    cleaned = clean_job_record(raw)
    assert cleaned is not None
    assert cleaned["collected_at"] != "Not Specified"
    assert cleaned["collected_at"].startswith("20")
    assert cleaned["city"] == "Bhubaneswar"
    assert cleaned["min_experience_years"] == "0"
    assert cleaned["max_experience_years"] == "5"


def test_indeed_recovers_tier2_city_rajahmundry_and_naukri_state_inference():
    from pipeline.normalizer import normalize

    indeed_job = normalize({
        "source": "Indeed",
        "job_id": "indeed_in-e4686e75f6b60ad6",
        "title": "Android Developer",
        "company": "TITY GLOBAL PVT LTD",
        "location": "AP, India",
        "link": "https://in.indeed.com/viewjob?jk=e4686e75f6b60ad6",
        "full_description": "Experience Required: 0-3 years Work Location: Rajahmundry, Andhra Pradesh, India.",
    })
    assert indeed_job.city == "Rajahmundry"
    assert indeed_job.state == "Andhra Pradesh"
    assert indeed_job.min_experience_years == "0"
    assert indeed_job.max_experience_years == "3"

    nk_hybrid = normalize({
        "source": "Naukri",
        "title": "Data Analyst",
        "location": "Hybrid - Hyderabad",
        "url": "https://www.naukri.com/job-listings-data-analyst-hcltech-hyderabad-6-to-11-years-1",
    })
    assert nk_hybrid.city == "Hybrid - Hyderabad"
    assert nk_hybrid.state == "Telangana"

    nk_paren = normalize({
        "source": "Naukri",
        "title": "Data Analyst",
        "location": "Surat(Bhimrad)",
        "url": "https://www.naukri.com/job-listings-data-analyst-surat-1-to-3-years-2",
    })
    assert nk_paren.city == "Surat(Bhimrad)"
    assert nk_paren.state == "Gujarat"

    nk_same_state = normalize({
        "source": "Naukri",
        "title": "Data Analyst",
        "location": "Dholka, Bavla",
        "url": "https://www.naukri.com/job-listings-data-analyst-dholka-bavla-0-to-3-years-3",
    })
    assert nk_same_state.state == "Gujarat"

    nk_multi_state = normalize({
        "source": "Naukri",
        "title": "Data Analyst",
        "location": "Hyderabad, Chennai, Bengaluru",
        "url": "https://www.naukri.com/job-listings-data-analyst-hyderabad-chennai-bengaluru-8-to-13-years-4",
    })
    assert nk_multi_state.state == "Not Specified"

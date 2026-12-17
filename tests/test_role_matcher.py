"""Unit tests for pipeline/role_matcher.py covering existing and new domain tracks."""

from pipeline.role_matcher import is_job_role_relevant


def test_qa_and_testing_matching():
    assert is_job_role_relevant("QA Engineer", "qa engineer") is True
    assert is_job_role_relevant("Senior SDET", "automation test engineer") is True
    assert is_job_role_relevant("Software Test Engineer - Selenium", "qa engineer") is True
    assert is_job_role_relevant("Mechanical Engineer", "qa engineer") is False
    assert is_job_role_relevant("Cloud Automation Engineer", "automation test engineer") is False


def test_cyber_security_matching():
    assert is_job_role_relevant("SOC Analyst L1", "soc analyst") is True
    assert is_job_role_relevant("Cyber Security Analyst", "cyber security analyst") is True
    assert is_job_role_relevant("Information Security Engineer", "soc analyst") is True
    assert is_job_role_relevant("Financial Analyst", "soc analyst") is False
    assert is_job_role_relevant("Security Guard", "cyber security analyst") is False


def test_ui_ux_design_matching():
    assert is_job_role_relevant("UI/UX Designer", "ui ux designer") is True
    assert is_job_role_relevant("Senior Product Designer", "ui ux designer") is True
    assert is_job_role_relevant("UI/UX & Graphic Designer", "ui ux designer") is True
    assert is_job_role_relevant("Interior Designer", "ui designer") is False
    assert is_job_role_relevant("Graphic Designer", "Python Developer") is False


def test_digital_marketing_matching():
    assert is_job_role_relevant("Digital Marketing Executive", "digital marketing") is True
    assert is_job_role_relevant("SEO & Performance Marketer", "performance marketing") is True
    assert is_job_role_relevant("Social Media Manager", "social media marketing") is True
    assert is_job_role_relevant("Content Marketing Lead", "content marketing") is True
    assert is_job_role_relevant("Supply Chain Specialist", "seo specialist") is False
    assert is_job_role_relevant("Digital Marketing Specialist", "Python Developer") is False


def test_existing_tech_matching_preserved():
    assert is_job_role_relevant("Python Backend Developer", "python developer") is True
    assert is_job_role_relevant("Data Analyst", "data analyst") is True
    assert is_job_role_relevant("Java Spring Boot Developer", "java developer") is True
    assert is_job_role_relevant("Data Scientist", "python developer") is False

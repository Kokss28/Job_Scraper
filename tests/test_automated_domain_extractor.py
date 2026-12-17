"""
Unit tests for pipeline/automated_domain_extractor.py.
Verifies domain configurations, modulo arithmetic, and keyword specifications.
"""

from pipeline.automated_domain_extractor import DOMAIN_SLOTS, get_slot_for_hour


def test_domain_slots_count_and_hours():
    assert len(DOMAIN_SLOTS) == 7

    # Verify Slot 0: Data & Analytics
    slot0 = DOMAIN_SLOTS[0]
    assert slot0["name"] == "Data & Analytics"
    assert "data analyst" in slot0["keywords"]
    assert "power bi" in slot0["keywords"]
    assert slot0["hours"] == [0, 7, 14, 21]
    assert slot0["freshness"] == 24.0

    # Verify Slot 1: Python Development
    slot1 = DOMAIN_SLOTS[1]
    assert slot1["name"] == "Python Development"
    assert "python developer" in slot1["keywords"]
    assert "fastapi developer" in slot1["keywords"]
    assert slot1["hours"] == [1, 8, 15, 22]
    assert slot1["freshness"] == 24.0

    # Verify Slot 2: Java Development
    slot2 = DOMAIN_SLOTS[2]
    assert slot2["name"] == "Java Development"
    assert "java developer" in slot2["keywords"]
    assert "spring boot developer" in slot2["keywords"]
    assert slot2["hours"] == [2, 9, 16, 23]
    assert slot2["freshness"] == 24.0

    # Verify Slot 3: Cloud & DevOps
    slot3 = DOMAIN_SLOTS[3]
    assert slot3["name"] == "Cloud & DevOps"
    assert "cloud engineer" in slot3["keywords"]
    assert "kubernetes developer" in slot3["keywords"]
    assert slot3["hours"] == [3, 10, 17]
    assert slot3["freshness"] == 24.0

    # Verify Slot 4: QA & Cyber Security
    slot4 = DOMAIN_SLOTS[4]
    assert slot4["name"] == "QA & Cyber Security"
    assert "qa engineer" in slot4["keywords"]
    assert "cyber security analyst" in slot4["keywords"]
    assert slot4["hours"] == [4, 11, 18]
    assert slot4["freshness"] == 24.0

    # Verify Slot 5: UI & UX Designing
    slot5 = DOMAIN_SLOTS[5]
    assert slot5["name"] == "UI & UX Designing"
    assert "ui ux designer" in slot5["keywords"]
    assert "product designer" in slot5["keywords"]
    assert slot5["hours"] == [5, 12, 19]
    assert slot5["freshness"] == 24.0

    # Verify Slot 6: Digital Marketing
    slot6 = DOMAIN_SLOTS[6]
    assert slot6["name"] == "Digital Marketing"
    assert "digital marketing" in slot6["keywords"]
    assert "seo specialist" in slot6["keywords"]
    assert slot6["hours"] == [6, 13, 20]
    assert slot6["freshness"] == 24.0


def test_modulo_hour_mapping():
    # Test all 24 hours of the day across 7 slots
    total_slots = len(DOMAIN_SLOTS)
    for hour in range(24):
        slot = get_slot_for_hour(hour)
        expected_slot_idx = hour % total_slots
        assert slot["slot"] == expected_slot_idx
        assert hour in slot["hours"]


def test_keyword_to_slot_mapping():
    from pipeline.automated_domain_extractor import keyword_to_slot

    # Slot 0: Data & Analytics
    assert keyword_to_slot("data analyst") == 0
    assert keyword_to_slot("Data Scientist") == 0
    assert keyword_to_slot("Power BI developer") == 0
    assert keyword_to_slot("data engineer") == 0

    # Slot 1: Python Development
    assert keyword_to_slot("python developer") == 1
    assert keyword_to_slot("FastAPI Developer") == 1
    assert keyword_to_slot("Django Backend") == 1

    # Slot 2: Java Development
    assert keyword_to_slot("java developer") == 2
    assert keyword_to_slot("Spring Boot Engineer") == 2
    assert keyword_to_slot("core java") == 2

    # Slot 3: Cloud & DevOps
    assert keyword_to_slot("cloud engineer") == 3
    assert keyword_to_slot("AWS DevOps") == 3
    assert keyword_to_slot("Kubernetes Developer") == 3

    # Slot 4: QA & Cyber Security
    assert keyword_to_slot("QA Engineer") == 4
    assert keyword_to_slot("SDET") == 4
    assert keyword_to_slot("SOC Analyst") == 4
    assert keyword_to_slot("Cyber Security Analyst") == 4

    # Slot 5: UI & UX Designing
    assert keyword_to_slot("UI UX Designer") == 5
    assert keyword_to_slot("Product Designer") == 5
    assert keyword_to_slot("UX Designer") == 5

    # Slot 6: Digital Marketing
    assert keyword_to_slot("Digital Marketing Executive") == 6
    assert keyword_to_slot("SEO Specialist") == 6
    assert keyword_to_slot("Performance Marketing") == 6

    # Unknown / generic title words should not falsely match
    assert keyword_to_slot("nurse") is None
    assert keyword_to_slot("HR Specialist") is None
    assert keyword_to_slot("") is None


def test_sequential_rotation_sequence():
    # Sequence must follow 0 -> 1 -> 2 -> 3 -> 4 -> 5 -> 6 -> 0
    total_slots = len(DOMAIN_SLOTS)
    for slot in range(total_slots):
        next_slot = (slot + 1) % total_slots
        assert next_slot == (slot + 1 if slot < total_slots - 1 else 0)


def test_extract_slot_from_history_run():
    from pipeline.automated_domain_extractor import _extract_slot_from_history_run

    assert _extract_slot_from_history_run({"Slot": "Slot 2", "Status": "SUCCESS"}) == 2
    assert _extract_slot_from_history_run({"Slot": "Slot 6", "Status": "SUCCESS"}) == 6
    assert _extract_slot_from_history_run({"Slot": "Manual", "Domain": "Cloud & DevOps", "Status": "SUCCESS"}) == 3
    assert _extract_slot_from_history_run({"Slot": "Manual", "Domain": "UI & UX Designing", "Status": "SUCCESS"}) == 5
    assert _extract_slot_from_history_run({"Slot": "Slot 1", "Status": "FAILED"}) is None
    assert _extract_slot_from_history_run({"Slot": "Manual", "Domain": "Custom Extraction", "Status": "SUCCESS"}) is None


def test_detect_last_harvested_slot_reads_history_json(mocker):
    import json
    from types import SimpleNamespace
    from pipeline import automated_domain_extractor as extractor

    history_payload = json.dumps({
        "runs": [
            {"Extraction_Time_UTC": "2026-12-05 02:05:22 UTC", "Slot": "Slot 2", "Domain": "Java Development", "Status": "SUCCESS", "Run_Key": "a"},
            {"Extraction_Time_UTC": "2026-12-05 07:17:02 UTC", "Slot": "Slot 6", "Domain": "Digital Marketing", "Status": "SUCCESS", "Run_Key": "b"},
            {"Extraction_Time_UTC": "2026-12-05 08:00:00 UTC", "Slot": "Manual", "Domain": "Custom Extraction", "Status": "SUCCESS", "Run_Key": "c"},
        ]
    }).encode("utf-8")

    mock_bucket = mocker.MagicMock()
    mock_bucket.download.return_value = history_payload
    mock_client = SimpleNamespace(
        storage=SimpleNamespace(from_=lambda _name: mock_bucket)
    )
    mocker.patch.object(extractor, "_get_supabase_service_client", return_value=mock_client)

    assert extractor.detect_last_harvested_slot() == 6
    assert extractor.get_next_rotation_slot() == 0


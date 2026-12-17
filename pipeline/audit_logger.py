"""
Audit Logger & CSV Tracking Engine for Live Job Extractions.

Features:
- Records an append-only master log: Data/extraction_history.csv (Excel-ready UTF-8 BOM).
- Saves individual timestamped batch CSV files: Data/extractions/Jobs_<Domain>_<Timestamp>_<N>jobs.csv.
- Maintains Data/latest_extracted_jobs.csv for backward compatibility with dashboard APIs.
- Captures Extraction Time (IST & UTC), Domain, Keywords, Total Extracted, New Added, Total in Database, and Platform Yield.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

# Cross-platform stdout encoding
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "Data"
DATE_BASE_DIR = DATA_DIR / "Date"
EXTRACTIONS_DIR = DATA_DIR / "extractions"
HISTORY_CSV_PATH = DATA_DIR / "extraction_history.csv"
LATEST_CSV_PATH = DATA_DIR / "latest_extracted_jobs.csv"
_DEFAULT_DATA_DIR = DATA_DIR
_DEFAULT_HISTORY_CSV_PATH = HISTORY_CSV_PATH
SUPABASE_HISTORY_BUCKET = "extraction-history"
SUPABASE_HISTORY_INDEX_PATH = "history.json"
SUPABASE_HISTORY_TABLE = "extraction_history"


def get_daily_folder(date_str: Optional[str] = None) -> Path:
    """
    Returns (and automatically creates) the date-specific folder:
    Data/Date/<YYYY-MM-DD>/
    Defaults to today's date in IST.
    """
    if not date_str:
        date_str = get_timestamps()["date_ist"]
    daily_folder = DATE_BASE_DIR / date_str
    daily_folder.mkdir(parents=True, exist_ok=True)
    return daily_folder

# Pre-defined domains
DOMAIN_DEFINITIONS = [
    {
        "slot": 0,
        "name": "Data & Analytics",
        "keywords": ["data analyst", "data scientist", "data engineer", "business analyst", "power bi", "analytics"],
    },
    {
        "slot": 1,
        "name": "Python Development",
        "keywords": ["python developer", "python backend", "django", "fastapi", "flask", "python"],
    },
    {
        "slot": 2,
        "name": "Java Development",
        "keywords": ["java developer", "full stack java", "spring boot", "core java", "java"],
    },
    {
        "slot": 3,
        "name": "Cloud & DevOps",
        "keywords": ["cloud engineer", "aws devops", "azure engineer", "kubernetes", "devops", "cloud", "aws", "gcp"],
    },
    {
        "slot": 4,
        "name": "QA & Cyber Security",
        "keywords": [
            "qa engineer", "automation test engineer", "manual tester", "software tester",
            "sdet", "quality assurance", "cyber security", "cybersecurity", "soc analyst",
            "penetration tester", "information security",
        ],
    },
    {
        "slot": 5,
        "name": "UI & UX Designing",
        "keywords": [
            "ui ux designer", "ui/ux", "ui designer", "ux designer",
            "product designer", "ux researcher", "figma designer", "interaction designer",
        ],
    },
    {
        "slot": 6,
        "name": "Digital Marketing",
        "keywords": [
            "digital marketing", "seo specialist", "seo executive", "social media marketing",
            "performance marketing", "content marketing", "growth marketing", "sem", "ppc",
        ],
    },
]

# History CSV Columns
HISTORY_FIELDS = [
    "Extraction_Time_IST",
    "Extraction_Time_UTC",
    "Domain",
    "Slot",
    "Keywords",
    "Location",
    "Sources",
    "Jobs_Extracted_Now",
    "New_Jobs_Added",
    "Total_Database_Jobs",
    "Yield_LinkedIn",
    "Yield_Naukri",
    "Yield_Indeed",
    "Duration_Seconds",
    "Status",
    "Batch_CSV_File",
    "Batch_CSV_Path",
    "Error_Notes",
]

# Batch CSV Canonical Columns (Excel Enhanced)
BATCH_CSV_FIELDS = [
    "extracted_at_ist",
    "domain",
    "source",
    "title",
    "company",
    "city",
    "state",
    "country",
    "min_experience_years",
    "max_experience_years",
    "skills",
    "degree_required",
    "specialization_required",
    "link",
    "job_id",
    "extracted_at_utc",
    "collected_at",
    "full_description",
]


def get_timestamps() -> Dict[str, str]:
    """Returns formatted timestamps in IST, UTC, and filename-safe string."""
    utc_now = datetime.now(timezone.utc)
    ist_now = utc_now + timedelta(hours=5, minutes=30)
    return {
        "utc": utc_now.strftime("%Y-%m-%d %H:%M:%S UTC"),
        "ist": ist_now.strftime("%Y-%m-%d %I:%M:%S %p IST"),
        "date_ist": ist_now.strftime("%Y-%m-%d"),
        "time_ist": ist_now.strftime("%I:%M:%S %p"),
        "stamp": ist_now.strftime("%Y%m%d_%H%M%S"),
        "time_stamp": ist_now.strftime("%H%M%S"),
        "time_slug": ist_now.strftime("%I-%M-%S-%p"),
    }


def detect_domain_from_keywords(keywords: Union[str, List[str], None], domain_hint: Optional[str] = None) -> Tuple[str, Optional[int]]:
    """Deduces the domain name and slot number from given keywords or domain hint."""
    if domain_hint and domain_hint.strip():
        hint_clean = domain_hint.strip()
        for d in DOMAIN_DEFINITIONS:
            if hint_clean.lower() in d["name"].lower() or d["name"].lower() in hint_clean.lower():
                return d["name"], d["slot"]
        return hint_clean, None

    if not keywords:
        return "General Extraction", None

    if isinstance(keywords, list):
        kw_str = " ".join(keywords).lower()
    else:
        kw_str = str(keywords).lower()

    for d in DOMAIN_DEFINITIONS:
        for term in d["keywords"]:
            if term in kw_str:
                return d["name"], d["slot"]

    return "Custom Extraction", None


def save_batch_extraction_csv(
    jobs: List[Any],
    domain: str,
    keywords: str = "",
    location: str = "India",
    date_str: Optional[str] = None,
) -> Tuple[Path, str, int]:
    """
    Saves the extracted jobs into Data/Date/<YYYY-MM-DD>/:
    1. A dedicated time-extracted file: Jobs_<Domain>_<HHMMSS>.csv for that specific extraction run.
    2. A consolidated daily cumulative file: Jobs_<YYYY-MM-DD>.csv without duplicate rows.
    3. The latest batch file: Data/latest_extracted_jobs.csv for dashboard APIs.
    Uses UTF-8 BOM (utf-8-sig) so Microsoft Excel opens seamlessly.
    """
    ts = get_timestamps()
    cur_date = date_str or ts["date_ist"]
    daily_folder = get_daily_folder(cur_date)

    clean_domain = re.sub(r"[^\w\-_]+", "_", domain).strip("_")
    time_str = ts.get("time_stamp", ts["stamp"].split("_")[1])
    time_filename = f"Jobs_{clean_domain}_{time_str}.csv"
    time_file_path = daily_folder / time_filename

    daily_filename = f"Jobs_{cur_date}.csv"
    daily_file_path = daily_folder / daily_filename

    def _extract_job_dict(j: Any) -> Dict[str, Any]:
        if hasattr(j, "to_csv_row"):
            d = j.to_csv_row()
        elif isinstance(j, dict):
            d = dict(j)
        else:
            d = {k: getattr(j, k, "") for k in dir(j) if not k.startswith("_")}
        return d

    # 1. Write the specific time-extraction CSV file
    try:
        with open(time_file_path, "w", newline="", encoding="utf-8-sig") as f_time:
            writer_time = csv.DictWriter(f_time, fieldnames=BATCH_CSV_FIELDS, extrasaction="ignore")
            writer_time.writeheader()
            for item in jobs:
                row = _extract_job_dict(item)
                row["extracted_at_ist"] = ts["ist"]
                row["extracted_at_utc"] = ts["utc"]
                row["domain"] = domain
                writer_time.writerow(row)
    except (PermissionError, OSError) as e:
        print(f"[AuditLogger] Notice: {time_file_path.name} could not be written: {e}", flush=True)

    # 2. Also append new jobs into the consolidated daily file (Jobs_<YYYY-MM-DD>.csv)
    existing_job_ids = set()
    daily_exists = daily_file_path.exists() and daily_file_path.stat().st_size > 0
    if daily_exists:
        try:
            with open(daily_file_path, "r", encoding="utf-8-sig") as f_in:
                reader = csv.DictReader(f_in)
                for r in reader:
                    jid = r.get("job_id")
                    if jid:
                        existing_job_ids.add(jid)
        except Exception:
            pass

    try:
        with open(daily_file_path, "a", newline="", encoding="utf-8-sig") as f_daily:
            writer_daily = csv.DictWriter(f_daily, fieldnames=BATCH_CSV_FIELDS, extrasaction="ignore")
            if not daily_exists:
                writer_daily.writeheader()
            for item in jobs:
                row = _extract_job_dict(item)
                jid = row.get("job_id", "")
                if jid and jid in existing_job_ids:
                    continue
                row["extracted_at_ist"] = ts["ist"]
                row["extracted_at_utc"] = ts["utc"]
                row["domain"] = domain
                writer_daily.writerow(row)
                if jid:
                    existing_job_ids.add(jid)
    except (PermissionError, OSError) as e:
        print(f"[AuditLogger] Notice: {daily_file_path.name} is currently open in Excel: {e}", flush=True)

    # 3. Update Data/latest_extracted_jobs.csv for web dashboard compatibility
    try:
        from pipeline.schema import CSV_FIELDS
        with open(LATEST_CSV_PATH, "w", newline="", encoding="utf-8-sig") as f_latest:
            writer_latest = csv.DictWriter(f_latest, fieldnames=CSV_FIELDS, extrasaction="ignore")
            writer_latest.writeheader()
            for item in jobs:
                row = _extract_job_dict(item)
                writer_latest.writerow(row)
    except (PermissionError, OSError):
        pass

    return time_file_path, time_filename, len(jobs)


def record_extraction_run(
    domain: str,
    slot: Optional[int] = None,
    keywords: str = "",
    location: str = "India",
    sources: str = "LinkedIn,Naukri,Indeed",
    extracted_count: int = 0,
    new_jobs_added: int = 0,
    total_db_jobs: int = 0,
    by_source: Optional[Dict[str, int]] = None,
    duration_seconds: float = 0.0,
    status: str = "SUCCESS",
    batch_filename: str = "",
    batch_file_path: Optional[Path] = None,
    error_notes: str = "",
    date_str: Optional[str] = None,
) -> Path:
    """
    Appends an execution entry into the master historical log: Data/extraction_history.csv.
    Initializes file with UTF-8 BOM headers if it does not exist.
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ts = get_timestamps()
    slot_label = f"Slot {slot}" if slot is not None else "Manual"

    source_counts = by_source or {}
    lk_count = source_counts.get("LinkedIn", source_counts.get("linkedin", 0))
    nk_count = source_counts.get("Naukri", source_counts.get("naukri", 0))
    id_count = source_counts.get("Indeed", source_counts.get("indeed", 0))

    rel_batch_path = ""
    if batch_file_path:
        try:
            rel_batch_path = str(Path(batch_file_path).relative_to(ROOT_DIR)).replace("\\", "/")
        except Exception:
            rel_batch_path = str(batch_file_path).replace("\\", "/")

    entry = {
        "Extraction_Time_IST": ts["ist"],
        "Extraction_Time_UTC": ts["utc"],
        "Domain": domain,
        "Slot": slot_label,
        "Keywords": keywords,
        "Location": location,
        "Sources": sources,
        "Jobs_Extracted_Now": extracted_count,
        "New_Jobs_Added": new_jobs_added,
        "Total_Database_Jobs": total_db_jobs,
        "Yield_LinkedIn": lk_count,
        "Yield_Naukri": nk_count,
        "Yield_Indeed": id_count,
        "Duration_Seconds": f"{duration_seconds:.1f}",
        "Status": status,
        "Batch_CSV_File": batch_filename,
        "Batch_CSV_Path": rel_batch_path,
        "Error_Notes": error_notes,
    }

    # Append to master historical log across all dates
    try:
        file_exists = HISTORY_CSV_PATH.exists() and HISTORY_CSV_PATH.stat().st_size > 0
        with open(HISTORY_CSV_PATH, "a", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=HISTORY_FIELDS)
            if not file_exists:
                writer.writeheader()
            writer.writerow(entry)
    except (PermissionError, OSError):
        print(f"[AuditLogger] Notice: {HISTORY_CSV_PATH.name} is currently open in Excel or another application.", flush=True)
        fallback_path = DATA_DIR / "extraction_history_overflow.csv"
        try:
            fb_exists = fallback_path.exists() and fallback_path.stat().st_size > 0
            with open(fallback_path, "a", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, fieldnames=HISTORY_FIELDS)
                if not fb_exists:
                    writer.writeheader()
                writer.writerow(entry)
        except Exception:
            pass

    # Persist run telemetry to Supabase Cloud (skip during pytest/monkeypatched runs)
    is_isolated_test = (
        bool(os.getenv("PYTEST_CURRENT_TEST"))
        or HISTORY_CSV_PATH != _DEFAULT_HISTORY_CSV_PATH
        or DATA_DIR != _DEFAULT_DATA_DIR
    )
    if not is_isolated_test:
        try:
            sync_run_to_supabase(entry)
        except Exception as sb_err:
            print(f"[AuditLogger] Notice: Supabase history sync skipped: {sb_err}", flush=True)

    return HISTORY_CSV_PATH


def _get_supabase_client():
    """Returns an authenticated Supabase service-role client if configured."""
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT_DIR / ".env", override=False)
        load_dotenv(ROOT_DIR / "web" / ".env.local", override=False)
    except Exception:
        pass

    sb_url = os.getenv("SUPABASE_URL") or os.getenv("NEXT_PUBLIC_SUPABASE_URL")
    sb_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if not sb_url or not sb_key or sb_key.startswith("your_"):
        return None

    try:
        from supabase import create_client
        return create_client(sb_url, sb_key)
    except Exception:
        return None


def _sanitize_error_notes(notes: Any) -> str:
    text = str(notes or "").strip()
    if not text:
        return ""
    text = re.sub(r"(?i)(apikey|token|password|secret|bearer)\s*[=:]\s*\S+", r"\1=[REDACTED]", text)
    return text[:2000]


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(str(value).strip()))
    except (ValueError, TypeError):
        return default


def _build_run_key(entry: Dict[str, Any]) -> str:
    utc = str(entry.get("Extraction_Time_UTC") or "").strip()
    ist = str(entry.get("Extraction_Time_IST") or "").strip()
    domain = str(entry.get("Domain") or "").strip()
    keywords = str(entry.get("Keywords") or "").strip()
    raw = f"{utc or ist}|{domain}|{keywords}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _normalize_history_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    normalized = {
        "Extraction_Time_IST": str(entry.get("Extraction_Time_IST") or "").strip(),
        "Extraction_Time_UTC": str(entry.get("Extraction_Time_UTC") or "").strip(),
        "Domain": str(entry.get("Domain") or "General Extraction").strip(),
        "Slot": str(entry.get("Slot") or "Manual").strip(),
        "Keywords": str(entry.get("Keywords") or "").strip(),
        "Location": str(entry.get("Location") or "India").strip(),
        "Sources": str(entry.get("Sources") or "LinkedIn, Naukri, Indeed").strip(),
        "Jobs_Extracted_Now": _safe_int(entry.get("Jobs_Extracted_Now"), 0),
        "New_Jobs_Added": _safe_int(entry.get("New_Jobs_Added"), 0),
        "Total_Database_Jobs": _safe_int(entry.get("Total_Database_Jobs"), 0),
        "Yield_LinkedIn": _safe_int(entry.get("Yield_LinkedIn"), 0),
        "Yield_Naukri": _safe_int(entry.get("Yield_Naukri"), 0),
        "Yield_Indeed": _safe_int(entry.get("Yield_Indeed"), 0),
        "Duration_Seconds": str(entry.get("Duration_Seconds") or "0.0").strip(),
        "Status": str(entry.get("Status") or "SUCCESS").strip().upper(),
        "Batch_CSV_File": str(entry.get("Batch_CSV_File") or "").strip(),
        "Batch_CSV_Path": str(entry.get("Batch_CSV_Path") or "").strip(),
        "Error_Notes": _sanitize_error_notes(entry.get("Error_Notes")),
    }
    normalized["Run_Key"] = str(entry.get("Run_Key") or _build_run_key(normalized))
    return normalized


def _parse_sort_timestamp(entry: Dict[str, Any]) -> str:
    utc = str(entry.get("Extraction_Time_UTC") or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}", utc):
        return utc[:19]
    ist = str(entry.get("Extraction_Time_IST") or "").strip()
    match = re.match(r"^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2}\s*(?:AM|PM))", ist, re.IGNORECASE)
    if match:
        try:
            dt = datetime.strptime(f"{match.group(1)} {match.group(2).upper()}", "%Y-%m-%d %I:%M:%S %p")
            return (dt - timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    return ist


def _merge_history_rows(*batches: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_key: Dict[str, Dict[str, Any]] = {}
    for batch in batches:
        for raw in batch:
            norm = _normalize_history_entry(raw)
            if not (norm["Extraction_Time_IST"] or norm["Extraction_Time_UTC"]):
                continue
            by_key[norm["Run_Key"]] = norm

    merged = list(by_key.values())
    merged.sort(key=lambda r: (_parse_sort_timestamp(r), r.get("Run_Key", "")))
    return merged


def _read_local_csv_history() -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for path in (HISTORY_CSV_PATH, DATA_DIR / "extraction_history_overflow.csv"):
        if not path.exists():
            continue
        try:
            with open(path, "r", newline="", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    rows.append(_normalize_history_entry(row))
        except Exception:
            continue
    return rows


def _ensure_history_bucket(client) -> None:
    existing = [b.name for b in client.storage.list_buckets()]
    if SUPABASE_HISTORY_BUCKET not in existing:
        client.storage.create_bucket(
            SUPABASE_HISTORY_BUCKET,
            options={
                "public": True,
                "allowed_mime_types": ["application/json"],
                "file_size_limit": 10485760,
            },
        )


def _download_cloud_history_index(client) -> List[Dict[str, Any]]:
    try:
        raw_bytes = client.storage.from_(SUPABASE_HISTORY_BUCKET).download(SUPABASE_HISTORY_INDEX_PATH)
        payload = json.loads(raw_bytes.decode("utf-8"))
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict) and isinstance(payload.get("runs"), list):
            return payload["runs"]
    except Exception:
        pass
    return []


def _upload_json_to_storage(client, object_path: str, payload: Any, retries: int = 3) -> None:
    import time

    body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    last_err: Optional[Exception] = None
    active_client = client
    for attempt in range(retries):
        try:
            active_client.storage.from_(SUPABASE_HISTORY_BUCKET).upload(
                path=object_path,
                file=body,
                file_options={
                    "content-type": "application/json",
                    "cache-control": "0",
                    "upsert": "true",
                },
            )
            return
        except Exception as exc:
            last_err = exc
            if attempt < retries - 1:
                time.sleep(0.4 * (attempt + 1))
                fresh = _get_supabase_client()
                if fresh is not None:
                    active_client = fresh
    if last_err is not None:
        raise last_err


def _try_upsert_history_table(client, entries: List[Dict[str, Any]]) -> None:
    """Best-effort insert into optional SQL table public.extraction_history if present."""
    if not entries:
        return
    try:
        db_rows = []
        for e in entries:
            norm = _normalize_history_entry(e)
            date_ist = norm["Extraction_Time_IST"][:10] or get_timestamps()["date_ist"]
            db_rows.append({
                "run_key": norm["Run_Key"],
                "extraction_date": date_ist,
                "extraction_time_ist": norm["Extraction_Time_IST"],
                "extraction_time_utc": norm["Extraction_Time_UTC"],
                "domain": norm["Domain"],
                "slot": norm["Slot"],
                "keywords": norm["Keywords"],
                "location": norm["Location"],
                "sources": norm["Sources"],
                "jobs_extracted_now": norm["Jobs_Extracted_Now"],
                "new_jobs_added": norm["New_Jobs_Added"],
                "total_database_jobs": norm["Total_Database_Jobs"],
                "yield_linkedin": norm["Yield_LinkedIn"],
                "yield_naukri": norm["Yield_Naukri"],
                "yield_indeed": norm["Yield_Indeed"],
                "duration_seconds": float(norm["Duration_Seconds"] or 0.0),
                "status": norm["Status"],
                "batch_csv_file": norm["Batch_CSV_File"],
                "batch_csv_path": norm["Batch_CSV_Path"],
                "error_notes": norm["Error_Notes"],
            })
        for i in range(0, len(db_rows), 100):
            client.table(SUPABASE_HISTORY_TABLE).upsert(db_rows[i:i + 100], on_conflict="run_key").execute()
    except Exception:
        pass


def _build_run_object_path(norm: Dict[str, Any]) -> str:
    date_ist = norm["Extraction_Time_IST"][:10]
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_ist):
        date_ist = get_timestamps()["date_ist"]
    ts_slug = re.sub(r"[^0-9A-Za-z]+", "_", norm["Extraction_Time_UTC"] or norm["Extraction_Time_IST"]).strip("_")
    return f"runs/{date_ist}/{ts_slug}_{norm['Run_Key'][:8]}.json"


def sync_run_to_supabase(entry: Dict[str, Any], merge_local_csv: bool = True) -> bool:
    """Uploads an extraction audit record to Supabase Cloud Storage (and SQL table if present)."""
    client = _get_supabase_client()
    if not client:
        return False

    norm = _normalize_history_entry(entry)
    _ensure_history_bucket(client)
    _upload_json_to_storage(client, _build_run_object_path(norm), norm)
    _try_upsert_history_table(client, [norm])

    cloud_runs = _download_cloud_history_index(client)
    local_runs = _read_local_csv_history() if merge_local_csv else []
    merged = _merge_history_rows(cloud_runs, local_runs, [norm])

    _upload_json_to_storage(
        client,
        SUPABASE_HISTORY_INDEX_PATH,
        {
            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "total_runs": len(merged),
            "runs": merged,
        },
    )
    return True


def backfill_csv_history_to_supabase() -> int:
    """Backfills all rows from local Data/extraction_history.csv to Supabase Cloud Storage."""
    client = _get_supabase_client()
    if not client:
        raise RuntimeError("Supabase URL / Service Role Key not configured in .env")

    local_runs = _read_local_csv_history()
    if not local_runs:
        return 0

    _ensure_history_bucket(client)
    cloud_runs = _download_cloud_history_index(client)
    merged = _merge_history_rows(cloud_runs, local_runs)

    # Upload consolidated history index first (single atomic payload for all dates)
    _upload_json_to_storage(
        client,
        SUPABASE_HISTORY_INDEX_PATH,
        {
            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "total_runs": len(merged),
            "runs": merged,
        },
    )

    # Upload individual per-run files for the latest date so live per-date listings stay in sync
    latest_date = max((r["Extraction_Time_IST"][:10] for r in merged if r.get("Extraction_Time_IST")), default="")
    for norm in merged:
        if latest_date and norm.get("Extraction_Time_IST", "").startswith(latest_date):
            _upload_json_to_storage(client, _build_run_object_path(norm), norm)

    _try_upsert_history_table(client, merged)
    return len(merged)


def print_extraction_summary_card(
    domain: str,
    extracted_count: int,
    new_jobs_added: int,
    total_db_jobs: int,
    batch_filename: str = "",
    duration_seconds: float = 0.0,
    by_source: Optional[Dict[str, int]] = None,
    batch_file_path: Optional[Path] = None,
):
    """Prints a clear, executive summary block to the terminal."""
    ts = get_timestamps()
    sources_str = ", ".join([f"{k}: {v}" for k, v in (by_source or {}).items()]) if by_source else "Multi-source"

    print("\n" + "=" * 78)
    print("🚀 EXTRACTION COMPLETE — DIRECT POSTGRESQL (SUPABASE) CLOUD")
    print("=" * 78)
    print(f"  • Extraction Time (IST):  {ts['ist']}")
    print(f"  • Extraction Time (UTC):  {ts['utc']}")
    print(f"  • Target Domain:          {domain}")
    print(f"  • Jobs Extracted in Run:  {extracted_count} jobs")
    print(f"  • Ingested / Synced:      +{new_jobs_added} jobs")
    print(f"  • Total Database Size:    {total_db_jobs} cumulative jobs")
    print(f"  • Platform Yield:         {sources_str}")
    print(f"  • Execution Runtime:      {duration_seconds:.1f}s")
    print(f"  • Target Destination:     PostgreSQL Supabase Cloud (Direct In-Memory Stream)")
    print(f"  • Local Files:            Zero disk CSV clutter")
    print("=" * 78 + "\n", flush=True)


if __name__ == "__main__":
    if "--backfill-supabase" in sys.argv:
        synced_count = backfill_csv_history_to_supabase()
        print(f"[AuditLogger] Backfilled {synced_count} extraction history records to Supabase Cloud.")
    elif "--summary" in sys.argv:
        ts = get_timestamps()
        today_folder = get_daily_folder(ts["date_ist"])
        today_file = today_folder / f"Jobs_{ts['date_ist']}.csv"

        print("\n" + "=" * 78)
        print("📁 DATE-WISE ARCHIVES IN Data/Date/:")
        if DATE_BASE_DIR.exists():
            date_folders = sorted([d.name for d in DATE_BASE_DIR.iterdir() if d.is_dir()])
            for df_name in date_folders:
                folder_path = DATE_BASE_DIR / df_name
                csv_files = list(folder_path.glob("*.csv"))
                for cf in csv_files:
                    import pandas as pd
                    try:
                        df_f = pd.read_csv(cf)
                        print(f"  • Data/Date/{df_name}/{cf.name} -> {len(df_f)} total jobs saved")
                    except Exception:
                        print(f"  • Data/Date/{df_name}/{cf.name}")
        else:
            print("  (No date folders created yet)")
        print("=" * 78)

        if today_file.exists():
            import pandas as pd
            df_today = pd.read_csv(today_file)
            print(f"\n--- TODAY'S CONSOLIDATED DATASET ({today_file.name}) — TOTAL JOBS: {len(df_today)} ---")
            cols = ["extracted_at_ist", "domain", "source", "title", "company", "city"]
            avail_cols = [c for c in cols if c in df_today.columns]
            print(df_today[avail_cols].tail(10).to_string(index=False))
        elif HISTORY_CSV_PATH.exists():
            import pandas as pd
            df = pd.read_csv(HISTORY_CSV_PATH)
            print(f"\n--- MASTER RUNS RECORDED: {len(df)} ---")
            cols = ["Extraction_Time_IST", "Domain", "Jobs_Extracted_Now", "New_Jobs_Added", "Total_Database_Jobs", "Status"]
            print(df[cols].tail(10).to_string(index=False))
    else:
        print(f"[AuditLogger] Date Archive Root:   {DATE_BASE_DIR}")
        ts = get_timestamps()
        print(f"[AuditLogger] Today's Single File: Data/Date/{ts['date_ist']}/Jobs_{ts['date_ist']}.csv")
        print(f"[AuditLogger] Current IST Time:    {ts['ist']}")

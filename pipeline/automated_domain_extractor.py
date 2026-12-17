"""
Automated 4-Hour Rolling Domain Extractor & Cron Runner.

Defines the 7 target domains and executes rolling extractions based on sequential rotation:
- Slot 0: Data & Analytics
- Slot 1: Python Development
- Slot 2: Java Development
- Slot 3: Cloud & DevOps
- Slot 4: QA & Cyber Security
- Slot 5: UI & UX Designing
- Slot 6: Digital Marketing

Features:
- Time window: Last 24 Hours for reliable gapless coverage across Naukri, LinkedIn, and Indeed.
- NO MAX JOB LIMIT: Extracts all matching jobs available within the time window.
- Auto-syncs new records to local SQLite and Supabase Cloud.
- Single-slot mode: Perfect for GitHub Actions cron or Linux/Windows cron.
- Daemon mode (--daemon): Runs continuously in the background on a local machine or server.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

# Configure utf-8 stdout for cross-platform compatibility
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

# Domain & Keyword Configurations Table
DOMAIN_SLOTS: List[Dict[str, Any]] = [
    {
        "slot": 0,
        "name": "Data & Analytics",
        "hours": [0, 7, 14, 21],
        "keywords": "data analyst, data scientist, data engineer, business analyst, power bi",
        "freshness": 24.0,
        "description": "All data-related roles, BI reporting, analytics, and data engineering",
    },
    {
        "slot": 1,
        "name": "Python Development",
        "hours": [1, 8, 15, 22],
        "keywords": "python developer, python backend, django developer, fastapi developer",
        "freshness": 24.0,
        "description": "Python core, backend web frameworks, APIs, and microservices",
    },
    {
        "slot": 2,
        "name": "Java Development",
        "hours": [2, 9, 16, 23],
        "keywords": "java developer, full stack java, spring boot developer, core java",
        "freshness": 24.0,
        "description": "Java enterprise, Spring Boot ecosystem, and Full Stack Java engineering",
    },
    {
        "slot": 3,
        "name": "Cloud & DevOps",
        "hours": [3, 10, 17],
        "keywords": "cloud engineer, aws devops, azure engineer, kubernetes developer",
        "freshness": 24.0,
        "description": "Cloud infrastructure (AWS/Azure/GCP), CI/CD pipelines, and Kubernetes",
    },
    {
        "slot": 4,
        "name": "QA & Cyber Security",
        "hours": [4, 11, 18],
        "keywords": "qa engineer, automation test engineer, sdet, cyber security analyst, soc analyst",
        "freshness": 24.0,
        "description": "Quality assurance, test automation, cyber security operations, and security engineering",
    },
    {
        "slot": 5,
        "name": "UI & UX Designing",
        "hours": [5, 12, 19],
        "keywords": "ui ux designer, ui designer, ux designer, product designer",
        "freshness": 24.0,
        "description": "User interface design, user experience research, Figma prototyping, and product design",
    },
    {
        "slot": 6,
        "name": "Digital Marketing",
        "hours": [6, 13, 20],
        "keywords": "digital marketing, seo specialist, social media marketing, performance marketing, content marketing",
        "freshness": 24.0,
        "description": "SEO, paid acquisition, performance campaigns, social media, and content marketing",
    },
]


STATE_FILE = ROOT_DIR / ".cache" / "rolling_state.json"

GENERIC_TITLE_TOKENS = {
    "developer", "engineer", "analyst", "lead", "senior", "jr", "sr",
    "backend", "full", "stack", "designer", "specialist", "executive",
    "manager", "associate", "intern", "test", "marketing",
}


def log(msg: str):
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{timestamp}] {msg}", flush=True)


def get_slot_for_hour(hour: int) -> Dict[str, Any]:
    """Returns the domain config for a given hour using modulo over all slots."""
    slot_index = hour % len(DOMAIN_SLOTS)
    return DOMAIN_SLOTS[slot_index]


def keyword_to_slot(kw: str) -> Optional[int]:
    """Matches a search keyword string to its corresponding domain slot index."""
    if not kw:
        return None
    import re
    kw_clean = str(kw).lower().strip()

    # 1. Exact or substring match against full slot keyword phrases
    for config in DOMAIN_SLOTS:
        slot_kws = [k.strip().lower() for k in config["keywords"].split(",")]
        for sk in slot_kws:
            if sk in kw_clean or kw_clean in sk:
                return config["slot"]

    # 2. Significant token matching (e.g. django, fastapi, kubernetes, sdet, soc, seo, ui, ux)
    tokens = [t.strip() for t in re.split(r"[\s,\-/]+", kw_clean) if t.strip()]
    for config in DOMAIN_SLOTS:
        slot_kws = [k.strip().lower() for k in config["keywords"].split(",")]
        for sk in slot_kws:
            sk_tokens = [t.strip() for t in re.split(r"[\s,\-/]+", sk) if t.strip()]
            for t in tokens:
                if t in GENERIC_TITLE_TOKENS:
                    continue
                if t in sk_tokens:
                    return config["slot"]
    return None


def _extract_slot_from_history_run(run: Dict[str, Any]) -> Optional[int]:
    """Extract a valid domain slot (0..N-1) from an extraction history entry."""
    if not isinstance(run, dict):
        return None

    status = str(run.get("Status") or "").strip().upper()
    if status.startswith("FAIL"):
        return None

    import re
    slot_raw = str(run.get("Slot") or "").strip()
    match = re.search(r"\b(\d+)\b", slot_raw)
    if match:
        slot_num = int(match.group(1))
        if 0 <= slot_num < len(DOMAIN_SLOTS):
            return slot_num

    domain_name = str(run.get("Domain") or "").strip().lower()
    if domain_name:
        for config in DOMAIN_SLOTS:
            if config["name"].lower() == domain_name:
                return config["slot"]
    return None


def _get_supabase_service_client():
    """Create a Supabase service client when configured, or return None."""
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT_DIR / ".env")
    except Exception:
        pass

    sb_url = os.getenv("SUPABASE_URL") or os.getenv("NEXT_PUBLIC_SUPABASE_URL")
    sb_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if not sb_url or not sb_key or sb_key.startswith("your_"):
        return None

    from supabase import create_client
    return create_client(sb_url, sb_key)


def detect_last_harvested_slot() -> Optional[int]:
    """
    Checks Supabase extraction history, recent jobs, and local state to identify
    the domain slot executed most recently.
    """
    try:
        client = _get_supabase_service_client()
        if client is not None:
            # 1. Primary source: exact completed slot from cloud extraction-history/history.json
            try:
                from pipeline.audit_logger import (
                    SUPABASE_HISTORY_BUCKET,
                    SUPABASE_HISTORY_INDEX_PATH,
                    _parse_sort_timestamp,
                )
                raw_bytes = client.storage.from_(SUPABASE_HISTORY_BUCKET).download(SUPABASE_HISTORY_INDEX_PATH)
                payload = json.loads(raw_bytes.decode("utf-8"))
                runs = payload.get("runs", []) if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
                if runs:
                    sorted_runs = sorted(runs, key=lambda r: (_parse_sort_timestamp(r), str(r.get("Run_Key") or "")), reverse=True)
                    for run in sorted_runs:
                        slot = _extract_slot_from_history_run(run)
                        if slot is not None:
                            log(f"Supabase extraction history last completed Slot {slot} ({DOMAIN_SLOTS[slot]['name']}) at {run.get('Extraction_Time_IST', 'unknown')}")
                            return slot
            except Exception as hist_exc:
                log(f"Supabase history slot lookup note: {hist_exc}")

            # 2. Secondary fallback: match recent job titles in Supabase jobs table
            res = client.table("jobs").select("title, created_at").order("created_at", desc=True).limit(25).execute()
            if res.data:
                for r in res.data:
                    slot = keyword_to_slot(r.get("title"))
                    if slot is not None:
                        log(f"Supabase recent job title '{r.get('title')}' matches completed Slot {slot} ({DOMAIN_SLOTS[slot]['name']})")
                        return slot
    except Exception as exc:
        log(f"Supabase state check note: {exc}")

    # 3. Local state file fallback
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                last_slot = data.get("last_completed_slot")
                if last_slot is not None and 0 <= last_slot < len(DOMAIN_SLOTS):
                    log(f"Local state file matches completed Slot {last_slot} ({DOMAIN_SLOTS[last_slot]['name']})")
                    return last_slot
        except Exception:
            pass

    return None


def save_completed_slot(slot: int):
    """Persists the completed slot to the local state file."""
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({
                "last_completed_slot": slot,
                "domain_name": DOMAIN_SLOTS[slot]["name"],
                "completed_at": datetime.now().isoformat(),
            }, f, indent=2)
    except Exception as e:
        log(f"Warning: Could not save state file: {e}")


def get_next_rotation_slot() -> int:
    """
    Determines next sequential slot across all configured domains (0 -> 1 -> ... -> N-1 -> 0).
    If no history is found, falls back to clock hour % len(DOMAIN_SLOTS).
    """
    total_slots = len(DOMAIN_SLOTS)
    last_slot = detect_last_harvested_slot()
    if last_slot is not None:
        next_slot = (last_slot + 1) % total_slots
        log(f"Sequential Rotation: Last completed slot was {last_slot} ({DOMAIN_SLOTS[last_slot]['name']}) -> Next slot: {next_slot} ({DOMAIN_SLOTS[next_slot]['name']})")
        return next_slot

    fallback_slot = datetime.now().hour % total_slots
    log(f"No prior run detected. Fallback to clock hour {datetime.now().hour} -> Slot {fallback_slot} ({DOMAIN_SLOTS[fallback_slot]['name']})")
    return fallback_slot


def execute_extraction(
    domain_config: Dict[str, Any],
    sources: str = "LinkedIn,Naukri,Indeed",
    location: str = "India",
    dry_run: bool = False,
    enable_details: bool = False,
    freshness_hours: Optional[float] = None,
) -> int:
    """Executes a single domain extraction without any max job limits."""
    slot = domain_config["slot"]
    name = domain_config["name"]
    keywords = domain_config["keywords"]
    freshness = float(freshness_hours) if freshness_hours is not None else float(domain_config["freshness"])

    log("=" * 78)
    log(f"STARTING AUTOMATED EXTRACTION: SLOT {slot} -> {name.upper()}")
    log("=" * 78)
    log(f"  • Domain: {name}")
    log(f"  • Description: {domain_config['description']}")
    log(f"  • Target Keywords: {keywords}")
    log(f"  • Recency Time Window: Last {freshness} Hours")
    log(f"  • Target Location: {location}")
    log(f"  • Sources: {sources}")
    log(f"  • Max Jobs Limit: NONE (Unlimited harvest across all accessible pages)")
    log(f"  • Fast Card Extraction: {'ENABLED (Fast ~2min)' if not enable_details else 'DISABLED (Deep ~15min)'}")

    if dry_run:
        log("  [DRY-RUN] Simulating execution only. No network calls dispatched.")
        log("=" * 78)
        return 0

    cmd = [
        sys.executable,
        str(ROOT_DIR / "pipeline" / "live_scrape_runner.py"),
        "--domain",
        name,
        "--sources",
        sources,
        "--keywords",
        keywords,
        "--freshness",
        str(freshness),
        "--location",
        location,
        # Default to fast card extraction so automated hourly cron never exceeds GitHub Actions timeout
        "--enable-details" if enable_details else "--no-details",
    ]

    log(f"Dispatching runner: {' '.join(cmd)}")
    start_time = time.time()
    try:
        proc = subprocess.run(cmd, cwd=str(ROOT_DIR), check=True)
        duration = time.time() - start_time
        log(f"Extraction for '{name}' completed successfully in {duration:.1f}s.")
        save_completed_slot(slot)
        return proc.returncode
    except subprocess.CalledProcessError as err:
        duration = time.time() - start_time
        log(f"Extraction for '{name}' exited with error code {err.returncode}")
        return err.returncode
    except Exception as exc:
        duration = time.time() - start_time
        log(f"Unexpected error running extraction: {exc}")
        return 1


def run_daemon_loop(sources: str = "LinkedIn,Naukri,Indeed", location: str = "India", enable_details: bool = False):
    """Runs continuously, cycling sequentially through all configured domains."""
    total_slots = len(DOMAIN_SLOTS)
    cycle_names = " -> ".join(s["name"] for s in DOMAIN_SLOTS)
    log("Starting Continuous 24/7 Automated Rolling Domain Scraper...")
    log(f"Cycle: {cycle_names} -> Repeat")
    log("Press Ctrl+C to terminate the daemon at any time.\n")

    while True:
        next_slot = get_next_rotation_slot()
        domain_config = DOMAIN_SLOTS[next_slot]
        log(f"Next rotation slot in queue: Slot {domain_config['slot']} ({domain_config['name']})")

        execute_extraction(domain_config, sources=sources, location=location, enable_details=enable_details)

        upcoming_slot = (domain_config["slot"] + 1) % total_slots
        upcoming_domain = DOMAIN_SLOTS[upcoming_slot]
        log(f"Sleeping 1 Hour (3600s). Next domain in queue: Slot {upcoming_slot} ({upcoming_domain['name']})...\n")
        try:
            time.sleep(3600)
        except KeyboardInterrupt:
            log("Daemon interrupted by user. Exiting cleanly.")
            break


def main():
    parser = argparse.ArgumentParser(description="Automated Rolling Domain Extractor")
    slot_summary = ", ".join(f"{s['slot']}={s['name']}" for s in DOMAIN_SLOTS)
    parser.add_argument(
        "--slot",
        type=int,
        choices=list(range(len(DOMAIN_SLOTS))),
        default=None,
        help=f"Explicitly run a specific slot ({slot_summary}). If omitted, uses sequential rotation.",
    )
    parser.add_argument(
        "--domain",
        type=str,
        default=None,
        help="Select slot by domain name or keyword (e.g. data, python, java, cloud, qa, cyber, ui, ux, marketing).",
    )
    parser.add_argument(
        "--daemon",
        action="store_true",
        help="Run continuously in a background loop sleeping 1 hour between slots.",
    )
    parser.add_argument(
        "--sources",
        type=str,
        default="LinkedIn,Naukri,Indeed",
        help="Comma-separated target sources (default: LinkedIn,Naukri,Indeed).",
    )
    parser.add_argument(
        "--location",
        type=str,
        default="India",
        help="Target geographic location (default: India).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show scheduled slot and keywords without executing scrapers.",
    )
    parser.add_argument(
        "--enable-details",
        dest="enable_details",
        action="store_true",
        default=os.getenv("AUTOMATED_ENABLE_DETAILS", "").lower() in ("1", "true", "yes"),
        help="Enable bounded detail page fetching for full descriptions, JSON-LD company names, and education.",
    )
    parser.add_argument(
        "--no-details",
        dest="enable_details",
        action="store_false",
        help="Disable Naukri detail page fetching for faster card-only scraping.",
    )
    parser.add_argument(
        "--freshness",
        type=float,
        default=None,
        help="Override recency lookback window in hours (defaults to slot setting: 24.0h).",
    )

    args = parser.parse_args()

    if args.daemon:
        run_daemon_loop(sources=args.sources, location=args.location, enable_details=args.enable_details)
        return

    # Determine target slot
    selected_config: Optional[Dict[str, Any]] = None

    if args.slot is not None:
        selected_config = DOMAIN_SLOTS[args.slot]
        log(f"Manually targeted Slot {selected_config['slot']}: {selected_config['name']}")
    elif args.domain:
        query = args.domain.strip().lower()
        for s in DOMAIN_SLOTS:
            if query in s["name"].lower() or query in s["keywords"].lower():
                selected_config = s
                break
        if not selected_config:
            log(f"Error: No domain slot matching '{args.domain}'. Options: data, python, java, cloud, qa, cyber, ui, ux, marketing.")
            sys.exit(1)
    else:
        # Intelligent Sequential Rotation (Supabase Cloud + state tracker)
        next_slot_idx = get_next_rotation_slot()
        selected_config = DOMAIN_SLOTS[next_slot_idx]
        log(f"Active Rolling Slot: Slot {selected_config['slot']} -> {selected_config['name']}")

    code = execute_extraction(
        selected_config,
        sources=args.sources,
        location=args.location,
        dry_run=args.dry_run,
        enable_details=args.enable_details,
        freshness_hours=args.freshness,
    )
    sys.exit(code)



if __name__ == "__main__":
    main()

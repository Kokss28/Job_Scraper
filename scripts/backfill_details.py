"""
Direct Database Backfill Script for Supabase Cloud and Local Stores.
Directly queries the database for 'Not Specified' job descriptions and enriches them in real-time.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

# Fix terminal encoding on Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from datetime import datetime, timezone
import pandas as pd
from database import import_csv_to_database, get_supabase_client
from scrapers.naukri.scraper import fetch_page as fetch_naukri_page, enrich_job_from_detail as enrich_naukri_detail
from scrapers.linkedin.scraper import enrich_job as enrich_linkedin_job
from ml.ml_predictor import predict_degree, predict_specialization
from pipeline.normalizer import (
    NOT_SPECIFIED,
    _extract_city_from_description,
    _extract_experience_range,
    _extract_skills_from_text,
    _infer_single_state_from_city,
    _normalize_naukri_location,
)


def repair_metadata_in_supabase(batch_size: int = 100) -> dict:
    """
    Backfill missing collected_at timestamps, Naukri URL-derived locations/experience,
    and Indeed description-derived cities directly inside Supabase Cloud.
    """
    supabase = get_supabase_client()
    if not supabase:
        print("[Error] Supabase client could not be initialized.")
        return {"naukri_repaired": 0, "indeed_repaired": 0}

    print("=" * 70)
    print("SUPABASE METADATA REPAIR (TIMESTAMPS, NAUKRI SLUGS, INDEED CITIES)")
    print("=" * 70)

    def _upsert_updates(updates: list[dict]) -> int:
        saved = 0
        for i in range(0, len(updates), batch_size):
            chunk = updates[i : i + batch_size]
            supabase.table("jobs").upsert(chunk, on_conflict="job_id").execute()
            saved += len(chunk)
        return saved

    # 1. Repair all rows with broken collected_at or missing Naukri metadata
    broken_col = (
        supabase.table("jobs")
        .select("*")
        .eq("collected_at", NOT_SPECIFIED)
        .limit(1000)
        .execute()
        .data
        or []
    )
    nk_missing_loc = (
        supabase.table("jobs")
        .select("*")
        .eq("source", "Naukri")
        .eq("city", NOT_SPECIFIED)
        .limit(1000)
        .execute()
        .data
        or []
    )
    nk_missing_exp = (
        supabase.table("jobs")
        .select("*")
        .eq("source", "Naukri")
        .eq("min_experience_years", NOT_SPECIFIED)
        .limit(1000)
        .execute()
        .data
        or []
    )
    nk_missing_state = []
    nk_off = 0
    while True:
        chunk = (
            supabase.table("jobs")
            .select("*")
            .eq("source", "Naukri")
            .eq("state", NOT_SPECIFIED)
            .neq("city", NOT_SPECIFIED)
            .order("collected_at", desc=True)
            .range(nk_off, nk_off + 999)
            .execute()
            .data
            or []
        )
        if not chunk:
            break
        nk_missing_state.extend(chunk)
        if len(chunk) < 1000:
            break
        nk_off += 1000

    seen_ids = set()
    candidates = []
    for row in broken_col + nk_missing_loc + nk_missing_exp + nk_missing_state:
        jid = row.get("job_id")
        if jid and jid not in seen_ids:
            seen_ids.add(jid)
            candidates.append(row)

    naukri_updates = []
    for r in candidates:
        updated = dict(r)
        changed = False
        link = str(r.get("link") or "")
        desc = str(r.get("full_description") or "")

        col = str(r.get("collected_at") or "").strip()
        if not col or col == NOT_SPECIFIED:
            fallback_ts = str(r.get("created_at") or "").strip() or datetime.now(timezone.utc).isoformat()
            updated["collected_at"] = fallback_ts
            changed = True

        if str(r.get("source") or "").lower() == "naukri":
            if str(r.get("city") or "") == NOT_SPECIFIED:
                c, s, ctry = _normalize_naukri_location({"link": link})
                if c != NOT_SPECIFIED:
                    updated["city"] = c
                    if s != NOT_SPECIFIED:
                        updated["state"] = s
                    if ctry != NOT_SPECIFIED:
                        updated["country"] = ctry
                    changed = True
            elif str(r.get("state") or "") == NOT_SPECIFIED:
                inferred = _infer_single_state_from_city(str(r.get("city") or ""))
                if inferred:
                    updated["state"] = inferred
                    changed = True

        if str(r.get("min_experience_years") or "") == NOT_SPECIFIED:
            mn, mx = _extract_experience_range({"link": link}, desc)
            if mn != NOT_SPECIFIED:
                updated["min_experience_years"] = str(mn)
                updated["max_experience_years"] = str(mx)
                changed = True

        if desc and desc != NOT_SPECIFIED:
            if str(r.get("skills") or "") == NOT_SPECIFIED:
                sk = _extract_skills_from_text(desc)
                if sk and sk != NOT_SPECIFIED:
                    updated["skills"] = sk
                    changed = True
            if str(r.get("degree_required") or "") == NOT_SPECIFIED:
                deg = predict_degree(desc)
                if deg and deg != NOT_SPECIFIED:
                    updated["degree_required"] = deg
                    changed = True
            if str(r.get("specialization_required") or "") == NOT_SPECIFIED:
                spec = predict_specialization(desc)
                if spec and spec != NOT_SPECIFIED:
                    updated["specialization_required"] = spec
                    changed = True

        if changed:
            # Strip DB-managed columns before upsert
            updated.pop("created_at", None)
            updated.pop("updated_at", None)
            naukri_updates.append(updated)

    naukri_saved = _upsert_updates(naukri_updates) if naukri_updates else 0
    print(f"[Repair] Updated {naukri_saved} rows for timestamps / Naukri slugs / metadata.")

    # 2. Repair Indeed rows with city == 'Not Specified'
    indeed_updates = []
    offset = 0
    page_limit = 1000
    while True:
        rows = (
            supabase.table("jobs")
            .select("*")
            .eq("source", "Indeed")
            .eq("city", NOT_SPECIFIED)
            .range(offset, offset + page_limit - 1)
            .execute()
            .data
            or []
        )
        if not rows:
            break
        for r in rows:
            desc = str(r.get("full_description") or "")
            if not desc or desc == NOT_SPECIFIED:
                continue
            city, state = _extract_city_from_description(desc, known_state=str(r.get("state") or NOT_SPECIFIED))
            changed = False
            updated = dict(r)
            if city != NOT_SPECIFIED:
                updated["city"] = city
                if state != NOT_SPECIFIED and str(r.get("state") or "") == NOT_SPECIFIED:
                    updated["state"] = state
                if str(r.get("country") or "") == NOT_SPECIFIED:
                    updated["country"] = "India"
                changed = True
            if str(r.get("min_experience_years") or "") == NOT_SPECIFIED:
                mn, mx = _extract_experience_range({"link": r.get("link", "")}, desc)
                if mn != NOT_SPECIFIED:
                    updated["min_experience_years"] = str(mn)
                    updated["max_experience_years"] = str(mx)
                    changed = True
            if changed:
                updated.pop("created_at", None)
                updated.pop("updated_at", None)
                indeed_updates.append(updated)
        if len(rows) < page_limit:
            break
        offset += page_limit

    indeed_saved = _upsert_updates(indeed_updates) if indeed_updates else 0
    print(f"[Repair] Recovered missing city/experience on {indeed_saved} Indeed rows.")

    try:
        supabase.rpc("refresh_dashboard_stats").execute()
        print("[Repair] Refreshed PostgreSQL dashboard_stats materialized view.")
    except Exception:
        pass

    return {"naukri_repaired": naukri_saved, "indeed_repaired": indeed_saved}


def backfill_direct_from_supabase(
    max_items: int = 100,
    source_filter: str = "linkedin",
    delay_sec: float = 0.5,
):
    supabase = get_supabase_client()
    if not supabase:
        print("[Error] Supabase client could not be initialized. Check SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY.")
        return

    print("=" * 70)
    print("DIRECT SUPABASE CLOUD BACKFILL")
    print("=" * 70)

    # Count total 'Not Specified' in Supabase
    count_query = supabase.table("jobs").select("count", count="exact").eq("full_description", "Not Specified")
    if source_filter and source_filter.lower() != "all":
        count_query = count_query.ilike("source", source_filter)
    total_missing = count_query.execute().count or 0

    print(f"Total jobs with 'Not Specified' in Supabase ({source_filter}): {total_missing}")
    if total_missing == 0:
        print("No missing descriptions in Supabase! Everything is up to date.")
        return

    fetch_limit = total_missing if max_items <= 0 else min(max_items, total_missing)
    print(f"Fetching batch of {fetch_limit} jobs from Supabase...")

    # Fetch rows from Supabase
    data_query = (
        supabase.table("jobs")
        .select("job_id, source, title, company, link, degree_required, specialization_required, skills, min_experience_years, max_experience_years")
        .eq("full_description", "Not Specified")
    )
    if source_filter and source_filter.lower() != "all":
        data_query = data_query.ilike("source", source_filter)

    # Supabase default max limit per query is 1000 — prioritize newest jobs first
    rows = data_query.order("collected_at", desc=True).limit(min(fetch_limit, 1000)).execute().data or []
    print(f"Retrieved {len(rows)} records from Supabase. Starting enrichment (Delay: {delay_sec}s)...\n")

    updated_count = 0
    failed_count = 0
    updated_records = []

    for step, r in enumerate(rows, start=1):
        job_id = r.get("job_id")
        link = str(r.get("link", "") or "").strip()
        source = str(r.get("source", "") or "").strip()
        title = str(r.get("title", "") or "").strip()

        if not link or link in {"Not Specified", "nan", "None"}:
            print(f"[{step}/{len(rows)}] ⚠️ Skipping (no URL): {title[:35]} | {source}")
            failed_count += 1
            continue

        job_dict = {
            "job_id": job_id,
            "job_url": link,
            "link": link,
            "job_title": title,
            "title": title,
            "source": source,
        }

        desc_text = ""
        enriched = False

        try:
            if "linkedin" in source.lower() or "linkedin.com" in link.lower():
                job_dict = enrich_linkedin_job(job_dict)
                desc_text = (
                    job_dict.get("full_description")
                    or job_dict.get("job_description")
                    or ""
                ).strip()
                if desc_text and desc_text != "Not Specified":
                    enriched = True

            elif "naukri" in source.lower() or "naukri.com" in link.lower():
                resp = fetch_naukri_page(link, headless=True)
                if resp:
                    job_dict = enrich_naukri_detail(job_dict, resp)
                    desc_text = (
                        job_dict.get("full_description")
                        or job_dict.get("job_description")
                        or ""
                    ).strip()
                    if desc_text and desc_text != "Not Specified":
                        enriched = True
        except Exception as exc:
            print(f"[{step}/{len(rows)}] ⚠️ Fetch error on {title[:35]}: {exc}")

        if enriched and len(desc_text) >= 100:
            payload = {
                "full_description": desc_text,
            }

            # Enrich missing degree if needed
            curr_deg = str(r.get("degree_required", "") or "").strip()
            if not curr_deg or curr_deg == "Not Specified":
                pred_deg = predict_degree(desc_text)
                if pred_deg and pred_deg != "Not Specified":
                    payload["degree_required"] = pred_deg

            # Enrich missing specialization if needed
            curr_spec = str(r.get("specialization_required", "") or "").strip()
            if not curr_spec or curr_spec == "Not Specified":
                pred_spec = predict_specialization(desc_text)
                if pred_spec and pred_spec != "Not Specified":
                    payload["specialization_required"] = pred_spec

            # Enrich missing skills if needed
            curr_skills = str(r.get("skills", "") or "").strip()
            if not curr_skills or curr_skills == "Not Specified":
                found_skills = _extract_skills_from_text(desc_text)
                if found_skills and found_skills != "Not Specified":
                    payload["skills"] = found_skills

            # Enrich missing experience if needed
            curr_min = str(r.get("min_experience_years", "") or "").strip()
            if not curr_min or curr_min in {"Not Specified", "nan", "None"}:
                min_exp, max_exp = _extract_experience_range(job_dict, desc_text)
                if min_exp != "Not Specified":
                    payload["min_experience_years"] = str(min_exp)
                    payload["max_experience_years"] = str(max_exp)

            # Update Supabase directly
            try:
                supabase.table("jobs").update(payload).eq("job_id", job_id).execute()
                updated_count += 1
                updated_records.append((job_id, payload))
                print(
                    f"[{step}/{len(rows)}] ✅ Supabase Updated ({len(desc_text)} chars): {title[:35]} | {source}"
                )
            except Exception as sb_err:
                print(f"[{step}/{len(rows)}] ⚠️ Supabase Update Failed: {sb_err}")
                failed_count += 1
        else:
            failed_count += 1
            print(f"[{step}/{len(rows)}] ℹ️ No detail found: {title[:35]} | {source}")

        if delay_sec > 0:
            time.sleep(delay_sec)

    print("\n" + "=" * 70)
    print(f"SUPABASE BACKFILL COMPLETE: {updated_count} enriched & updated in Supabase Cloud, {failed_count} skipped/failed.")
    print("=" * 70)

    # Sync local CSV and SQLite if updated
    if updated_records:
        csv_path = ROOT_DIR / "Data" / "unified_jobs.csv"
        if csv_path.exists():
            try:
                df = pd.read_csv(csv_path)
                id_map = {uid: p for uid, p in updated_records}
                for i, row in df.iterrows():
                    jid = row.get("job_id")
                    if jid in id_map:
                        p = id_map[jid]
                        if "full_description" in p:
                            df.at[i, "full_description"] = p["full_description"]
                        if "degree_required" in p:
                            df.at[i, "degree_required"] = p["degree_required"]
                        if "skills" in p:
                            df.at[i, "skills"] = p["skills"]
                        if "min_experience_years" in p:
                            df.at[i, "min_experience_years"] = p["min_experience_years"]
                        if "max_experience_years" in p:
                            df.at[i, "max_experience_years"] = p["max_experience_years"]

                df.to_csv(csv_path, index=False, encoding="utf-8-sig")
                import_csv_to_database(csv_path)
                print("✓ Also synchronized matching local CSV & SQLite entries.")
            except Exception as e:
                print(f"Notice: Local CSV update note: {e}")


def main():
    parser = argparse.ArgumentParser(description="Backfill missing job descriptions directly from Supabase Cloud")
    parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Max jobs to process (default: 50. Use 0 for ALL missing)",
    )
    parser.add_argument(
        "--source",
        type=str,
        default="linkedin",
        help="Target source (linkedin, naukri, or all. Default: linkedin)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.5,
        help="Delay between requests in seconds (default: 0.5s)",
    )

    parser.add_argument(
        "--repair-metadata",
        action="store_true",
        help="Repair invalid collected_at timestamps, Naukri URL-derived locations/experience, and Indeed description cities in Supabase.",
    )

    args = parser.parse_args()
    if args.repair_metadata:
        repair_metadata_in_supabase()
        return

    backfill_direct_from_supabase(
        max_items=args.limit,
        source_filter=args.source,
        delay_sec=args.delay,
    )


if __name__ == "__main__":
    main()

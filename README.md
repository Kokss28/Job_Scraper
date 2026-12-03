# TalentPulse — Job Intelligence System & Enterprise Talent Portal

### Multi-Source Indian Tech Job Harvester, ML Enrichment Pipeline & Cloud Analytics Portal

[![Next.js](https://img.shields.io/badge/Next.js-15-black?logo=next.js)](https://nextjs.org/)
[![React](https://img.shields.io/badge/React-19-61DAFB?logo=react)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.7-3178C6?logo=typescript)](https://www.typescriptlang.org/)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python)](https://www.python.org/)
[![Tailwind CSS](https://img.shields.io/badge/TailwindCSS-3.4-38B2AC?logo=tailwind-css)](https://tailwindcss.com/)
[![Supabase](https://img.shields.io/badge/Supabase-Postgres%20%2B%20Auth%20%2B%20Storage-3ECF8E?logo=supabase)](https://supabase.com/)
[![Playwright](https://img.shields.io/badge/Playwright-Chromium-2EAD33?logo=playwright)](https://playwright.dev/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**TalentPulse** is an end-to-end job intelligence and recruitment analytics platform built for **tech job seekers, career advisors, and recruiting teams across India**. It harvests live postings from **LinkedIn**, **Naukri**, and **Indeed**, normalizes locations, experience ranges, and skills into a unified `UnifiedJob` contract, enriches missing degrees and specializations with **scikit-learn TF-IDF + Logistic Regression** models, streams records directly into **Supabase Cloud** (with local **CSV/SQLite** fallbacks), and serves everything through a role-governed **Next.js 15** portal deployed on **Vercel**.

> **Screen Specifications & Docs:** See [`docs/README.md`](docs/README.md) for detailed workspace breakdowns across all analytics and admin screens.

---

## Table of Contents

- [Architecture & Data Flow](#architecture--data-flow)
- [Quick Start Guide](#quick-start-guide)
- [Web Application Workspaces & Routes](#web-application-workspaces--routes)
- [Core Pipeline Features](#core-pipeline-features)
- [Project Structure](#project-structure)
- [Canonical Data Schema](#canonical-data-schema)
- [Persistence, Supabase & Extraction History Sync](#persistence-supabase--extraction-history-sync)
- [24/7 Automated Rolling Harvester](#247-automated-rolling-harvester)
- [Requirements & Installation](#requirements--installation)
- [Configuration & Environment Variables](#configuration--environment-variables)
- [Pipeline CLI Reference](#pipeline-cli-reference)
- [Testing & Data Quality Audit](#testing--data-quality-audit)
- [Machine Learning Enrichment](#machine-learning-enrichment)
- [Troubleshooting](#troubleshooting)
- [Responsible Scraping & License](#responsible-scraping--license)

---

## Architecture & Data Flow

```mermaid
flowchart TD
    subgraph SOURCING ["1. Multi-Source Portal Scrapers"]
        CFG["config.py / automated_domain_extractor.py<br/>Shared Keywords & 4-Slot Rotation"]
        LI["LinkedIn Scraper<br/>(scrapling.Fetcher + Guest Detail API)"]
        NK["Naukri Scraper<br/>(Playwright / StealthyFetcher SPA + JSON-LD)"]
        IN["Indeed Scraper<br/>(python-jobspy India Search)"]
        CFG --> LI
        CFG --> NK
        CFG --> IN
    end

    subgraph PROCESSING ["2. Orchestration, Normalization & ML Engine"]
        ORCH["orchestrator.py :: run_pipeline()<br/>Source Isolation & Field Adapter"]
        NORM["normalizer.py :: normalize()<br/>100+ Indian Cities, Exp Range Preservation"]
        FILT["recency.py & role_matcher.py<br/>Freshness Cutoff & Non-Tech Noise Removal"]
        ML["enrichment.py -> ml_predictor.py<br/>14 Degree + 22 Spec Classes, 64 Skills"]
        DEDUP["storage.py & audit_logger.py<br/>job_id Dedupe & Cloud Run Telemetry"]

        LI --> ORCH
        NK --> ORCH
        IN --> ORCH
        ORCH --> NORM
        NORM --> FILT
        FILT --> ML
        ML --> DEDUP
    end

    subgraph STORAGE ["3. Hybrid Cloud & Local Persistence"]
        PG[("Supabase PostgreSQL<br/>public.jobs (FTS), Auth, RLS Policies")]
        BUCKET[("Supabase Storage Bucket<br/>extraction-history/history.json & runs/")]
        LOCAL[("Local Disk (Data/ - git-ignored)<br/>unified_jobs.csv, jobs.db, portal.db, Date/")]

        DEDUP --> PG
        DEDUP --> BUCKET
        DEDUP --> LOCAL
    end

    subgraph WEBAPP ["4. Next.js 15 Enterprise Web App (Vercel)"]
        PROXY["lib/supabase/proxy.ts :: updateSession()<br/>Edge Role & Cookie Session Guards"]
        APIS["18 Next.js API Route Handlers<br/>/api/jobs, /api/degree-report, /api/extraction-history, /api/portal/*"]
        ADMIN["Admin & Analytics UI<br/>/dashboard, /degree-advisor, /scraper, /market, /experience, /admin, /setup"]
        PORTAL["Candidate Portal (/portal & /saved-jobs)<br/>Hourly Scopes, Daily Apply Quotas & Tracking"]

        PG --> APIS
        BUCKET --> APIS
        LOCAL -.-> APIS
        PROXY --> ADMIN
        PROXY --> PORTAL
        APIS --> ADMIN
        APIS --> PORTAL
    end
```

---

## Quick Start Guide

### 1. Run a Live Extraction & Sync to Supabase

```powershell
# Activate virtual environment
.\.venv\Scripts\Activate.ps1

# Run targeted live extraction across all 3 portals and stream directly to Supabase Cloud
python pipeline/live_scrape_runner.py --sources "LinkedIn,Naukri,Indeed" --keywords "Data Analyst" --location "India" --freshness 24
```

### 2. Run the Classic Unified Pipeline CLI

```powershell
# Harvest all 3 sources into Data/unified_jobs.csv and Data/jobs.db
python main.py --source all

# Quick bounded test run
python main.py --source all --linkedin-max-jobs 5 --naukri-max-jobs 5 --indeed-max-jobs 5
```

### 3. Start the Next.js Web Portal

```powershell
# Option A: Using root npm helper script
npm run dev

# Option B: Inside web/
cd web
npm run dev
```

Open **[http://localhost:3000](http://localhost:3000)** in your browser.

For production build & start:
```powershell
cd web
npm run build
npm run start
```

---

## Web Application Workspaces & Routes

Authentication middleware in [`web/lib/supabase/proxy.ts`](web/lib/supabase/proxy.ts) routes `/` automatically based on active credentials (`/portal` for candidates, `/dashboard` for administrators/recruiters, `/login` for guests).

| Route | Screen | Target Audience | Core Capabilities |
| :--- | :--- | :--- | :--- |
| **`/portal`** | **Candidate Job Portal** | Registered Candidates | Verified job feed scoped to assigned hourly visibility (`24h`/`48h`/`72h`/`all`), direct external apply modal, and persisted daily application quota enforcement. |
| **`/dashboard`** | **Overview Dashboard** | Recruiters & Admins | Server-side paginated catalog (`data-service.ts`), PostgreSQL Full-Text Search, city/state hub filter, skills & experience range filters (`0–15+y`), and live KPI trends. |
| **`/dashboard/degree-advisor`** | **Degree Career Advisor** | Students & Advisors | Qualification matching (`B.Sc.`, `M.Sc.`, `BCA`, `MCA`, `B.E./B.Tech`, `All Degrees`), 6 domain tracks (`DA`, `SE`, `AI`, `Cloud`, `DE`, `QA`), pure technical skill ranking, and 1-click PDF dossier export via `jspdf`. |
| **`/dashboard/experience`** | **Experience Intelligence** | Hiring Managers | Career-tier share, experience distribution curves, and skill evolution across seniority bands. |
| **`/dashboard/market`** | **India Job Map & Insights** | Market Analysts | Interactive state/city SVG choropleth map across 40+ Indian tech hubs, top hiring companies, and degree breakdown. |
| **`/dashboard/scraper`** | **Live Extraction Studio** | Admins | Triggers [`pipeline/live_scrape_runner.py`](pipeline/live_scrape_runner.py) via `POST /api/scraper/live` with real-time SSE terminal logs and filtered CSV download (`/api/scraper/export`). |
| **`/admin`** | **Extraction History & Codes** | Administrators | Polls `/api/extraction-history` every 8s for live Supabase catalog counts, IST calendar runs, LinkedIn/Naukri/Indeed yields, telemetry modal, and candidate invite code generator. |
| **`/setup`** | **System Settings & Governance** | Master / System Admins | Scraper defaults, candidate status (`Active`/`Stopped`) & policy controls, and server cache invalidation (`/api/portal/cache/flush`). |
| **`/saved-jobs`** | **Saved Jobs Pipeline** | Authenticated Users | Track bookmarked, applied, and dismissed roles with notes. |
| **`/login`, `/register`** | **Auth & Onboarding** | All Users | Role-aware login and invitation-code candidate registration backed by Supabase Auth & SQLite fallback. |

Additional detailed screen guides live in [`docs/`](docs/README.md).

---

## Core Pipeline Features

1. **Isolated Multi-Source Scraping** ([`pipeline/orchestrator.py`](pipeline/orchestrator.py))
   - **LinkedIn** ([`scrapers/linkedin/scraper.py`](scrapers/linkedin/scraper.py)): Uses `scrapling.Fetcher` against guest listings plus fast guest detail endpoints for full job descriptions and experience bounds.
   - **Naukri** ([`scrapers/naukri/scraper.py`](scrapers/naukri/scraper.py)): Headless Playwright / `StealthyFetcher` SPA crawling with JSON-LD & qualification extraction.
   - **Indeed** ([`scrapers/indeed/scraper.py`](scrapers/indeed/scraper.py)): Wraps `python-jobspy` (`scrape_jobs` for India) with NaN/`<NA>` cleanup.
   - If one portal fails with `ScraperError`, `run_pipeline()` isolates the error and continues harvesting from the remaining portals.

2. **Normalization, Experience Preservation & Noise Filtering**
   - **Location Cleaning** ([`pipeline/normalizer.py`](pipeline/normalizer.py)): Resolves Indian hub aliases via `INDIAN_CITY_TO_STATE`, prevents company/benefit strings from leaking into city/state fields, and performs description-based city recovery.
   - **Exact Experience Range Preservation**: Preserves true posted ranges (e.g., `0–3y`, `0–5y`) instead of collapsing all `0-*` roles into `Fresher (0y)`; only explicit `0–0` / fresher listings display as `Fresher (0y)`.
   - **Recency & Role Guards** ([`pipeline/recency.py`](pipeline/recency.py), [`pipeline/role_matcher.py`](pipeline/role_matcher.py)): Parses relative timestamps (`"Just now"`, `"4 hours ago"`, `"Today"`, ISO-8601) and filters out non-matching roles (`UNRELATED_ROLES` like telecalling, HR, finance, clinical) while preserving language synonyms (`TECH_LANGUAGE_MAP`).

3. **Machine Learning Enrichment** ([`pipeline/enrichment.py`](pipeline/enrichment.py), [`ml/ml_predictor.py`](ml/ml_predictor.py))
   - Combines rule-first extraction with serialized scikit-learn TF-IDF + Logistic Regression classifiers (`14` degree classes, `22` specialization classes) and a **64-skill / 7-category catalog** plus dynamic skill phrase discovery.

4. **Zero-Stale Cloud Sync**
   - Streams deduplicated batches directly to Supabase PostgreSQL (`public.jobs`) and syncs run telemetry to Supabase Storage (`extraction-history`), ensuring Vercel deployments stay live without needing git-committed CSVs.

---

## Project Structure

```text
Job_Scraper/
├── main.py                              # Master CLI pipeline entrypoint -> Data/unified_jobs.csv & jobs.db
├── config.py                            # Centralized SEARCH_KEYWORDS, location defaults, and scraper caps
├── database.py                          # Bidirectional SQLite (jobs.db) <-> CSV <-> Supabase Cloud sync utility
├── supabase_migration.sql               # PostgreSQL tables, FTS indexes, RPCs, and RLS policies
├── start_scraper_daemon.bat             # Windows continuous daemon launcher
├── package.json                         # Root npm convenience scripts (dev/build/start/lint -> web/)
├── requirements.txt                     # Python & ML dependencies
├── .env.example                         # Root environment variable template
│
├── .github/workflows/
│   └── continuous_job_scraper.yml       # Hourly GitHub Actions 4-slot rolling harvester
│
├── pipeline/
│   ├── orchestrator.py                  # Source isolation, normalization, filtering, enrichment & dedupe
│   ├── normalizer.py                    # UnifiedJob transformation, Indian hub mapping & exp parsing
│   ├── schema.py                        # Canonical UnifiedJob dataclass & CSV_FIELDS contract
│   ├── storage.py                       # JobStore CSV persistence & seen_job_ids.json index
│   ├── enrichment.py                    # Non-destructive ML enrichment wrapper
│   ├── data_quality.py                # 12-point dataset integrity & CSV/SQLite parity auditor
│   ├── recency.py                       # Relative & ISO timestamp recency verification
│   ├── role_matcher.py                  # Tech stack synonym matching & unrelated role filter
│   ├── audit_logger.py                  # IST Date CSV archiving + Supabase Storage extraction-history sync
│   ├── live_scrape_runner.py            # Streamable runner used by CLI, cron, and /api/scraper/live
│   ├── automated_domain_extractor.py    # 4-slot hourly domain rotator & daemon
│   ├── supabase_scrape_worker.py        # Direct Supabase batch upserter & scrape_runs queue worker
│   └── errors.py                        # Domain exceptions (ScraperError, PipelineError, StorageError)
│
├── scrapers/
│   ├── linkedin/scraper.py              # collect_linkedin_jobs()
│   ├── naukri/scraper.py                # collect_naukri_jobs()
│   └── indeed/scraper.py                # collect_indeed_jobs()
│
├── ml/
│   ├── ml_predictor.py                  # Degree, specialization, experience & skill inference engine
│   ├── train_models.py                  # TF-IDF + LogisticRegression model trainer
│   ├── evaluate_production_accuracy.py  # Production classification accuracy checker
│   └── models/                          # degree_*.pkl & specialization_*.pkl artifacts
│
├── web/                                 # Next.js 15 App Router Web Portal (Vercel Root Directory)
│   ├── app/
│   │   ├── page.tsx                     # Root session-based router (/portal vs /dashboard vs /login)
│   │   ├── portal/, admin/, setup/, saved-jobs/, login/, register/
│   │   ├── dashboard/                   # Overview, degree-advisor, experience, market, scraper
│   │   └── api/                         # 18 Route Handlers (jobs, degree-report, extraction-history, scraper/*, portal/*)
│   ├── components/                      # 39+ React UI components (maps, charts, modals, governance)
│   ├── lib/
│   │   ├── data-service.ts              # Supabase/CSV catalog loader, FTS filters, 10-min cache & stats
│   │   ├── portal-db.ts                 # Dual Supabase Auth Admin + local SQLite (portal.db) service
│   │   ├── degree-matching.ts           # Degree eligibility regexes, DA/DE/AI/SE/QA/Cloud classifier & syllabi
│   │   ├── degree-pdf-generator.ts      # Client-side jsPDF career & curriculum PDF generator
│   │   ├── taxonomy.ts                  # Shared career tiers, education clusters, city aliases & formatExpDisplay
│   │   └── supabase/                    # client.ts, server.ts & proxy.ts session guard
│   ├── package.json
│   └── .env.example
│
├── scripts/                             # Operational backfills, workflow checks & verification scripts
├── tests/                               # 112 automated pytest unit & integration tests
├── docs/                                # Workspace specifications & documentation (docs/README.md)
└── Data/                                # Local git-ignored runtime folder (CSVs, Date/, jobs.db, portal.db)
```

---

## Canonical Data Schema

[`pipeline/schema.py`](pipeline/schema.py) defines the `UnifiedJob` contract. `CSV_FIELDS` exports the **15 core columns** for CSV snapshots, while `UnifiedJob` and [`supabase_migration.sql`](supabase_migration.sql) (`public.jobs`) track **17 domain columns** plus search & audit fields:

| Field | CSV | Postgres (`public.jobs`) | Description |
| :--- | :---: | :---: | :--- |
| `job_id` | Yes | `TEXT PRIMARY KEY` | Deterministic canonical ID / URL identifier |
| `source` | Yes | `TEXT` | Origin portal (`LinkedIn`, `Naukri`, `Indeed`) |
| `title` | Yes | `TEXT NOT NULL` | Cleaned job title |
| `company` | Yes | `TEXT` | Hiring employer name |
| `search_keyword` | Extra | `TEXT` | Query keyword that surfaced the posting |
| `city`, `state`, `country` | Yes | `TEXT` | Normalized Indian tech hub, state & country |
| `min_experience_years`, `max_experience_years` | Yes | `TEXT` | Numeric bounds (preserved ranges, e.g., `0`, `3`) |
| `experience_review` | Extra | `TEXT` | Parsed experience diagnostic notes |
| `skills` | Yes | `TEXT` | Extracted comma-delimited skills |
| `degree_required`, `specialization_required` | Yes | `TEXT` | Explicit or ML-inferred qualification & domain |
| `collected_at` | Yes | `TEXT` | ISO-8601 ingestion timestamp |
| `link` | Yes | `TEXT` | Verified canonical posting URL |
| `full_description` | Yes | `TEXT` | Full role requirements & description text |
| `search_vector`, `created_at`, `updated_at` | — | Generated / `TIMESTAMPTZ` | PostgreSQL GIN full-text index & row timestamps |

---

## Persistence, Supabase & Extraction History Sync

1. **Supabase PostgreSQL ([`supabase_migration.sql`](supabase_migration.sql)):**
   - `public.jobs`: Primary cloud job catalog with GIN FTS index (`idx_jobs_search_vector`), public `SELECT` RLS, and `service_role` full write access.
   - `profiles`, `user_roles`, `saved_jobs`, `audit_logs`, `scrape_runs`: RBAC & queue support tables.
   - `public.extraction_history`: Optional relational audit ledger table for extraction runs.

2. **Supabase Storage (`extraction-history` bucket) & Cloud Ledger:**
   - [`pipeline/audit_logger.py`](pipeline/audit_logger.py) records each scrape run into local `Data/extraction_history.csv` + `Data/Date/<YYYY-MM-DD>/Jobs_<Domain>_<HHMMSS>.csv` AND calls `sync_run_to_supabase()` to upload atomic per-run JSON files (`runs/<YYYY-MM-DD>/*.json`) and update `history.json` (`cache-control: 0`) in Supabase Storage.
   - [`web/app/api/extraction-history/route.ts`](web/app/api/extraction-history/route.ts) merges records from Supabase Storage, optional `public.extraction_history`, and local CSVs (if present), and queries live `public.jobs` exact count so Vercel `/admin` always displays real-time totals.

3. **Portal Authentication & Candidate Quotas ([`web/lib/portal-db.ts`](web/lib/portal-db.ts)):**
   - Persists registered candidate profiles, roles (`candidate`, `system_admin`, `master_admin`), `data_scope_hours`, `daily_apply_limit`, and submitted applications via **Supabase Auth (`auth.admin` metadata)** across serverless cold starts, paired with local SQLite (`Data/portal.db`: `users`, `admin_codes`, `job_applications`, `portal_sessions`, `system_settings`).

---

## 24/7 Automated Rolling Harvester

[`.github/workflows/continuous_job_scraper.yml`](.github/workflows/continuous_job_scraper.yml) schedules `cron: '35 * * * *'` (or manual `workflow_dispatch`) to execute [`pipeline/automated_domain_extractor.py`](pipeline/automated_domain_extractor.py) with a gapless **4-hour freshness window** rotating sequentially across 4 domain slots:

| Slot | Domain Name | Scheduled UTC/Clock Hours | Target Keywords |
| :---: | :--- | :--- | :--- |
| **0** | `Data & Analytics` | `0, 4, 8, 12, 16, 20` | `data analyst, data scientist, data engineer, business analyst, power bi` |
| **1** | `Python Development` | `1, 5, 9, 13, 17, 21` | `python developer, python backend, django developer, fastapi developer` |
| **2** | `Java Development` | `2, 6, 10, 14, 18, 22` | `java developer, full stack java, spring boot developer, core java` |
| **3** | `Cloud & DevOps` | `3, 7, 11, 15, 19, 23` | `cloud engineer, aws devops, azure engineer, kubernetes developer` |

To run automated harvests on GitHub Actions, set these 3 repository secrets under **Settings → Secrets and variables → Actions**:
- `SUPABASE_URL`
- `SUPABASE_SERVICE_ROLE_KEY`
- `NEXT_PUBLIC_SUPABASE_ANON_KEY`

---

## Requirements & Installation

- **Python 3.10+**
- **Node.js 18+ & npm** (for Next.js 15 in `web/`)
- **Git**

```powershell
# 1. Clone repository (or switch to Production branch)
git clone https://github.com/Thoorigai-Infotech-Academy/job_consolidation_portal.git
cd job_consolidation_portal

# 2. Setup Python Virtual Environment & Dependencies
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt

# 3. Install Playwright Chromium Browser
playwright install chromium

# 4. Install Next.js Web Portal Dependencies
cd web
npm install
cd ..
```

---

## Configuration & Environment Variables

### 1. Root `.env` (Python Pipeline & Scrapers — see [`.env.example`](.env.example))
```env
PIPELINE_OUTPUT_DIR=Data
LINKEDIN_LOCATION=India
LINKEDIN_MAX_JOBS_PER_KEYWORD=100
LINKEDIN_JOBS_PER_PAGE=25
LINKEDIN_MAX_AGE_HOURS=4
NAUKRI_MAX_PAGES=5
NAUKRI_MAX_JOBS=100
NAUKRI_HEADLESS=true
INDEED_LOCATION=India
INDEED_MAX_JOBS_PER_KEYWORD=50
INDEED_MAX_AGE_HOURS=168
SUPABASE_URL=https://your-project-ref.supabase.co
SUPABASE_SERVICE_ROLE_KEY=your-supabase-service-role-secret-key
```

### 2. Web `web/.env.local` (Next.js App & Vercel — see [`web/.env.example`](web/.env.example))
```env
NEXT_PUBLIC_SUPABASE_URL=https://your-project-ref.supabase.co
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=your-supabase-publishable-or-anon-key
NEXT_PUBLIC_SUPABASE_ANON_KEY=your-supabase-anon-key
SUPABASE_URL=https://your-project-ref.supabase.co
SUPABASE_SERVICE_ROLE_KEY=your-supabase-service-role-secret-key
```

### 3. Search Keywords ([`config.py`](config.py))
Override keywords in `.env` (`SEARCH_KEYWORDS=data analyst,python developer`) or edit `DEFAULT_SEARCH_KEYWORDS` in [`config.py`](config.py) to update shared search terms across LinkedIn, Naukri, and Indeed.

---

## Pipeline CLI Reference

```powershell
# Live runner (streams to Supabase Cloud + Extraction History + local CSV)
python pipeline/live_scrape_runner.py --sources "LinkedIn,Naukri,Indeed" --keywords "Python developer" --freshness 24 --location "Bengaluru" --enable-details

# Rolling 4-slot domain extractor (single auto slot, explicit slot, or continuous loop)
python pipeline/automated_domain_extractor.py --enable-details
python pipeline/automated_domain_extractor.py --slot 0 --enable-details
python pipeline/automated_domain_extractor.py --daemon --enable-details

# Database sync utilities (database.py)
python database.py --target all        # unified_jobs.csv -> SQLite & Supabase
python database.py --pull              # Supabase Cloud -> local SQLite & unified_jobs.csv

# Backfill local Data/extraction_history.csv into Supabase Storage
python pipeline/audit_logger.py --backfill-supabase
```

Key flags for `main.py`: `--source {linkedin,naukri,indeed,both,all}`, `--output-dir`, `--rebuild-output`, `--no-enrichment`, `--linkedin-keywords`, `--linkedin-max-jobs`, `--linkedin-max-age-hours`, `--naukri-titles`, `--naukri-max-pages`, `--naukri-max-jobs`, `--naukri-headless`, `--naukri-detail-pages`, `--indeed-keywords`, `--indeed-max-jobs`, `--indeed-max-age-hours`.

---

## Testing & Data Quality Audit

```powershell
# Run all 112 Python unit tests (uses mocks; isolated from production Supabase)
.\.venv\Scripts\python.exe -m pytest -q tests/

# Run 12-point CSV & SQLite dataset integrity audit
.\.venv\Scripts\python.exe -m pipeline.data_quality

# Run Playwright UI flow tests (against running local Next.js server)
.\.venv\Scripts\python.exe tests/test_ui_flows.py

# Type-check & build Next.js production bundle
cd web
npx tsc --noEmit
npm run build
```

---

## Machine Learning Enrichment

Pre-trained scikit-learn pipelines (`TfidfVectorizer` + `LogisticRegression`) in [`ml/models/`](ml/models/) and [`ml/ml_predictor.py`](ml/ml_predictor.py):
- **Degree Classifier (`degree_model.pkl`)**: **14 classes** (`Any Bachelor's Degree`, `Any Master's Degree`, `B.Com`, `B.E/B.Tech`, `B.Sc`, `BBA`, `BCA`, `Diploma`, `M.E/M.Tech`, `M.Sc`, `MBA`, `MCA`, `Not Specified`, `PhD`) with explicit regex extraction before calibrated ML fallback (`confidence >= 28%`).
- **Specialization Classifier (`specialization_model.pkl`)**: **22 classes** (`Artificial Intelligence`, `Business Analytics`, `Cloud Computing`, `Cyber Security`, `Data Analyst`, `Data Engineering`, `Data Science`, `Software Engineering`, `Software Testing`, `Web Development`, and core engineering/business disciplines) using title-first rules -> description regex -> ML fallback (`confidence >= 25%`).
- **Skill Extraction**: Scans **64 canonical skills across 7 categories** plus dynamic technical phrase discovery without altering explicit parsed values.

Retrain or evaluate accuracy with:
```powershell
python ml/train_models.py
python ml/evaluate_production_accuracy.py
```

---

## Troubleshooting

| Issue | Resolution |
| :--- | :--- |
| `Extraction History` shows `0` runs on Vercel | Ensure GitHub Actions Secrets (`SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`) match your active Supabase project and run `python pipeline/audit_logger.py --backfill-supabase`. |
| `Cannot find module 'package.json'` | Run `npm install` inside `web/` (`cd web; npm install`). |
| `Executable doesn't exist` (Playwright) | Run `playwright install chromium` inside `.venv`. |
| LinkedIn returns 0 postings | Broaden recency via `--linkedin-max-age-hours 24` or `--freshness 24`. |
| Candidate portal shows quota lock | Daily application quota (`daily_apply_limit`) reached for today; adjust limits in `/setup` or `/admin`. |

---

## Responsible Scraping & License

This software is intended for **career analytics, portfolio tracking, and educational research**. Respect target websites' Terms of Service and `robots.txt`, keep delays polite, and never bypass CAPTCHAs or paywalls.

Licensed under the **MIT License** — see [LICENSE](LICENSE).

---

## Author

**Kokila M.**  
- GitHub: [@Kokss28](https://github.com/Kokss28)  
- Repositories: [Kokss28/Job_Scraper](https://github.com/Kokss28/Job_Scraper) • [Thoorigai-Infotech-Academy/job_consolidation_portal](https://github.com/Thoorigai-Infotech-Academy/job_consolidation_portal)

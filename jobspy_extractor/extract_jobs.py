"""Standalone JobSpy multi-source extractor for Naukri, LinkedIn, and Indeed.

Extracts all available JobSpy columns (full descriptions, compensation, skills,
experience range, company metadata, and links) and exports clean UTF-8 CSV files
without touching or depending on any other modules in the repository.
"""

from __future__ import annotations

import argparse
import csv
import html
import logging
import math
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

import pandas as pd
from jobspy import scrape_jobs

try:
    from jobspy.util import desired_order as _JOBSPY_DESIRED_ORDER
except ImportError:
    _JOBSPY_DESIRED_ORDER = [
        "id",
        "site",
        "job_url",
        "job_url_direct",
        "title",
        "company",
        "location",
        "date_posted",
        "job_type",
        "salary_source",
        "interval",
        "min_amount",
        "max_amount",
        "currency",
        "is_remote",
        "job_level",
        "job_function",
        "listing_type",
        "emails",
        "description",
        "company_industry",
        "company_url",
        "company_logo",
        "company_url_direct",
        "company_addresses",
        "company_num_employees",
        "company_revenue",
        "company_description",
        "skills",
        "experience_range",
        "company_rating",
        "company_reviews_count",
        "vacancy_count",
        "work_from_home_type",
    ]

SUPPORTED_SOURCES: tuple[str, ...] = ("naukri", "linkedin", "indeed")
JOBSPY_COLUMNS: list[str] = list(_JOBSPY_DESIRED_ORDER)
META_COLUMNS: list[str] = ["search_term", "search_location", "extracted_at"]
MARKUP_TEXT_COLUMNS: frozenset[str] = frozenset({"description", "company_description"})
INTEGER_FORMAT_COLUMNS: frozenset[str] = frozenset(
    {"min_amount", "max_amount", "company_reviews_count", "vacancy_count"}
)

_INVISIBLE_CHAR_RE = re.compile(r"[\x00\ufeff\u200b-\u200d\u034f]")
_STYLE_SCRIPT_RE = re.compile(r"<(?:style|script)\b[^>]*>.*?</(?:style|script)>", re.I | re.S)
_CSS_PREFIX_RE = re.compile(
    r"^(?:\s*[a-zA-Z0-9_.,#\s*>+~:\[\]=-]+\{[^}]*:[^}]*\}\s*)+"
)
_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][a-zA-Z0-9:-]*(?:\s+[^<>]*?)?/?>")
_MD_HEADING_RE = re.compile(r"(?m)^#{1,6}\s+")
_MD_RULE_RE = re.compile(r"(?m)^[=\-*_]{3,}\s*$")
_MD_BLOCKQUOTE_RE = re.compile(r"(?m)^>\s*")
_MD_BULLET_RE = re.compile(r"(?m)^[ \t]*(?:[*+•·▪➢➤]|-(?!\d))\s+")
_MD_BOLD_RE = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1")
_MD_ESCAPE_RE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!])")

DEFAULT_ROLE: str = "Data Analyst"
DEFAULT_DAYS: int = 7
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parent / "output"

USER_AGENTS: tuple[str, ...] = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("jobspy_extractor")


@dataclass(frozen=True)
class ExtractConfig:
    """Immutable configuration controlling a JobSpy extraction batch."""

    sources: tuple[str, ...]
    roles: tuple[str, ...]
    locations: tuple[str, ...]
    results_wanted: int
    country: str
    hours_old: int | None
    distance: int
    is_remote: bool
    job_type: str | None
    description_format: str
    fetch_description: bool
    enforce_annual_salary: bool
    deduplicate: bool
    include_meta_columns: bool
    split_by_source: bool
    retries: int
    retry_delay: float
    query_delay: float
    proxies: tuple[str, ...] | None
    verbose: int
    output_path: Path | None
    output_dir: Path


@dataclass
class ScrapeTaskResult:
    """Result returned by scraping a single (role, location, source) unit."""

    source: str
    role: str
    location: str
    df: pd.DataFrame
    error: str | None = None


def _ensure_utf8_console() -> None:
    """Prevent UnicodeEncodeError on Windows terminals when logging job titles."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except OSError:
                pass


def _target_columns(include_meta: bool) -> list[str]:
    """Return ordered column schema for exported CSV files."""
    if include_meta:
        return [*JOBSPY_COLUMNS, *META_COLUMNS]
    return list(JOBSPY_COLUMNS)


def _sanitize_text_cell(
    value: Any,
    *,
    clean_markup: bool = False,
    join_lines_with: str = " ",
) -> Any:
    """Collapse multi-line text, invisible characters, and markup into a clean single-line cell."""
    if value is None:
        return pd.NA
    try:
        if pd.isna(value):
            return pd.NA
    except (TypeError, ValueError):
        pass

    if isinstance(value, (list, tuple, set)):
        items = [
            str(_sanitize_text_cell(item, clean_markup=clean_markup))
            for item in value
        ]
        cleaned_items = [item for item in items if item and item != "<NA>"]
        return ", ".join(cleaned_items) if cleaned_items else pd.NA

    if not isinstance(value, str):
        return value

    text = _INVISIBLE_CHAR_RE.sub("", value).replace("\xa0", " ")
    if clean_markup:
        text = _STYLE_SCRIPT_RE.sub(" ", text)
        text = _HTML_TAG_RE.sub(" ", text)
        text = html.unescape(text)
        text = _CSS_PREFIX_RE.sub("", text)
        text = _MD_ESCAPE_RE.sub(r"\1", text)
        text = _MD_HEADING_RE.sub("", text)
        text = _MD_RULE_RE.sub(" ", text)
        text = _MD_BLOCKQUOTE_RE.sub("", text)
        text = _MD_BULLET_RE.sub("", text)
        text = _MD_BOLD_RE.sub(r"\2", text)
        text = text.replace("**", "").replace("__", "")

    lines = [
        re.sub(r"\s+", " ", line).strip()
        for line in re.split(r"[\r\n\x0b\x0c\u0085\u2028\u2029]+", text)
    ]
    lines = [line for line in lines if line]
    if not lines:
        return pd.NA

    if join_lines_with == ", ":
        joined = ", ".join(line.rstrip(",") for line in lines)
    else:
        joined = join_lines_with.join(lines)

    cleaned = re.sub(r"\s+", " ", joined).strip()
    return cleaned or pd.NA


def _format_whole_number(value: Any) -> Any:
    """Render whole-number floats (e.g. 20000.0, 1.0) without trailing .0 in CSV output."""
    if value is None:
        return pd.NA
    try:
        if pd.isna(value):
            return pd.NA
    except (TypeError, ValueError):
        pass

    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            return int(value)
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return pd.NA
        try:
            num = float(stripped)
            if math.isfinite(num) and num.is_integer():
                return int(num)
        except ValueError:
            return stripped
        return stripped
    return value


def sanitize_dataframe_for_csv(df: pd.DataFrame) -> pd.DataFrame:
    """Guarantee single-line cells, plain readable text, and clean whole numbers."""
    if df is None or df.empty:
        return df

    cleaned = df.copy()
    for col in cleaned.columns:
        if col in INTEGER_FORMAT_COLUMNS:
            cleaned[col] = cleaned[col].map(_format_whole_number).astype(object)
            continue

        if pd.api.types.is_object_dtype(cleaned[col]) or pd.api.types.is_string_dtype(cleaned[col]):
            joiner = ", " if col == "company_addresses" else " "
            cleaned[col] = cleaned[col].map(
                lambda val, cm=(col in MARKUP_TEXT_COLUMNS), jw=joiner: _sanitize_text_cell(
                    val,
                    clean_markup=cm,
                    join_lines_with=jw,
                )
            )

    return cleaned


def _normalize_dataframe(
    df: pd.DataFrame,
    role: str,
    location: str,
    extracted_at: str,
    include_meta: bool,
) -> pd.DataFrame:
    """Align DataFrame to full JobSpy schema and sanitize cell values for CSV."""
    target_cols = _target_columns(include_meta)
    if df is None or df.empty:
        return pd.DataFrame(columns=target_cols)

    normalized = df.copy()
    if include_meta:
        normalized["search_term"] = role
        normalized["search_location"] = location
        normalized["extracted_at"] = extracted_at

    # Guarantee every expected column exists in the canonical order
    for col in target_cols:
        if col not in normalized.columns:
            normalized[col] = pd.NA

    extra_cols = [col for col in normalized.columns if col not in target_cols]
    ordered_cols = [*target_cols, *extra_cols]
    normalized = normalized[ordered_cols]

    return sanitize_dataframe_for_csv(normalized)


def _scrape_single_task(
    source: str,
    role: str,
    location: str,
    config: ExtractConfig,
) -> ScrapeTaskResult:
    """Scrape a single source/role/location pair with retry backoff on throttling."""
    last_error: str | None = None
    attempts = 1 + max(0, config.retries)

    for attempt in range(1, attempts + 1):
        extracted_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        # Keep JobSpy's tuned per-site headers on attempt 1 (critical for Indeed GraphQL);
        # only rotate User-Agent on retry for non-Indeed sources if throttled.
        user_agent = (
            random.choice(USER_AGENTS)
            if attempt > 1 and source != "indeed"
            else None
        )
        proxies_arg = list(config.proxies) if config.proxies else None

        try:
            raw_df = scrape_jobs(
                site_name=source,
                search_term=role,
                location=location,
                distance=config.distance,
                is_remote=config.is_remote,
                job_type=config.job_type,
                results_wanted=config.results_wanted,
                country_indeed=config.country,
                proxies=proxies_arg,
                description_format=config.description_format,
                hours_old=config.hours_old,
                enforce_annual_salary=config.enforce_annual_salary,
                user_agent=user_agent,
                fetch_description=config.fetch_description,
                verbose=config.verbose,
            )
            clean_df = _normalize_dataframe(
                raw_df,
                role=role,
                location=location,
                extracted_at=extracted_at,
                include_meta=config.include_meta_columns,
            )
            if not clean_df.empty:
                return ScrapeTaskResult(source=source, role=role, location=location, df=clean_df)
            last_error = "0 rows returned (empty or rate-limited)"
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)

        if attempt < attempts:
            wait_secs = config.retry_delay * attempt
            logger.info(
                "[%s] attempt %d/%d yielded no rows (%s); retrying in %.1fs...",
                source.upper(),
                attempt,
                attempts,
                last_error,
                wait_secs,
            )
            time.sleep(wait_secs)

    empty_df = pd.DataFrame(columns=_target_columns(config.include_meta_columns))
    return ScrapeTaskResult(
        source=source,
        role=role,
        location=location,
        df=empty_df,
        error=last_error,
    )


def _run_source_queue(source: str, config: ExtractConfig) -> list[ScrapeTaskResult]:
    """Process all (role, location) queries for one job board sequentially.

    Running different sources in parallel while keeping queries within the same
    source sequential avoids hammering a single portal and triggering HTTP 429s.
    """
    source_results: list[ScrapeTaskResult] = []
    queries = [(role, loc) for role in config.roles for loc in config.locations]

    for idx, (role, location) in enumerate(queries):
        if idx > 0 and config.query_delay > 0:
            time.sleep(config.query_delay)

        res = _scrape_single_task(source, role, location, config)
        source_results.append(res)
        status = f"0 rows ({res.error})" if res.df.empty else f"{len(res.df)} row(s)"
        logger.info("[%s] role='%s' | location='%s' -> %s", source.upper(), role, location, status)

    return source_results


def run_extraction(config: ExtractConfig) -> tuple[pd.DataFrame, list[ScrapeTaskResult]]:
    """Run extraction concurrently per source across all requested roles and locations."""
    logger.info(
        "Starting JobSpy extraction | sources=%s | roles=%s | locations=%s | results=%d/query",
        list(config.sources),
        list(config.roles),
        list(config.locations),
        config.results_wanted,
    )

    results: list[ScrapeTaskResult] = []
    with ThreadPoolExecutor(max_workers=len(config.sources)) as executor:
        futures = [executor.submit(_run_source_queue, src, config) for src in config.sources]
        for future in as_completed(futures):
            results.extend(future.result())

    non_empty = [r.df for r in results if not r.df.empty]
    if not non_empty:
        combined = pd.DataFrame(columns=_target_columns(config.include_meta_columns))
        return combined, results

    combined = pd.concat(non_empty, ignore_index=True)

    # Enforce date window strictly when a posted date is available
    if config.hours_old and "date_posted" in combined.columns:
        cutoff_days = math.ceil(config.hours_old / 24)
        cutoff_date = datetime.now(timezone.utc).date() - timedelta(days=cutoff_days)
        parsed_dates = pd.to_datetime(combined["date_posted"], errors="coerce").dt.date
        within_window = parsed_dates.isna() | (parsed_dates >= cutoff_date)
        dropped_old = int((~within_window).sum())
        if dropped_old > 0:
            combined = combined[within_window].copy()
            logger.info("Filtered out %d job(s) posted before %s.", dropped_old, cutoff_date)

    if config.deduplicate and "job_url" in combined.columns:
        before_count = len(combined)
        has_url = combined["job_url"].notna() & (combined["job_url"].astype(str).str.strip() != "")
        with_url = combined[has_url].drop_duplicates(subset=["job_url"], keep="first")
        without_url = combined[~has_url]
        combined = pd.concat([with_url, without_url], ignore_index=True)
        removed = before_count - len(combined)
        if removed > 0:
            logger.info("Removed %d duplicate job URL(s).", removed)

    if "site" in combined.columns and "date_posted" in combined.columns:
        combined = combined.sort_values(
            by=["site", "date_posted"],
            ascending=[True, False],
            na_position="last",
        ).reset_index(drop=True)

    return combined, results


def _resolve_output_path(config: ExtractConfig) -> Path:
    """Determine final CSV path, generating a descriptive timestamped filename."""
    if config.output_path is not None:
        return config.output_path.resolve()

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    role_slug = re.sub(r"[^a-z0-9]+", "_", config.roles[0].lower()).strip("_") or "jobs"
    window_slug = f"last{math.ceil(config.hours_old / 24)}d_" if config.hours_old else ""
    sources_slug = "_".join(config.sources)
    filename = f"{role_slug}_{window_slug}{sources_slug}_{timestamp}.csv"
    return (config.output_dir / filename).resolve()


def _write_csv(df: pd.DataFrame, path: Path) -> None:
    """Write a sanitized DataFrame to a UTF-8-SIG CRLF CSV file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(
        path,
        index=False,
        encoding="utf-8-sig",
        quoting=csv.QUOTE_MINIMAL,
        lineterminator="\r\n",
    )


def export_csv(df: pd.DataFrame, config: ExtractConfig) -> list[Path]:
    """Write combined CSV (and optional per-source CSVs) cleanly in UTF-8."""
    written_files: list[Path] = []
    main_csv = _resolve_output_path(config)
    clean_df = sanitize_dataframe_for_csv(df)

    _write_csv(clean_df, main_csv)
    written_files.append(main_csv)

    if config.split_by_source and not clean_df.empty and "site" in clean_df.columns:
        stem = main_csv.stem
        for src in config.sources:
            sub_df = clean_df[clean_df["site"].astype(str).str.lower() == src.lower()]
            sub_path = main_csv.parent / f"{stem}_{src}.csv"
            _write_csv(sub_df, sub_path)
            written_files.append(sub_path)

    return written_files


def clean_existing_csv(csv_path: Path, output_path: Path | None = None) -> tuple[Path, int]:
    """Re-align and sanitize an existing JobSpy CSV file so each record stays on a single line."""
    source = csv_path.resolve()
    target = output_path.resolve() if output_path is not None else source
    df = pd.read_csv(source, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    clean_df = sanitize_dataframe_for_csv(df)
    try:
        _write_csv(clean_df, target)
    except PermissionError:
        if output_path is not None:
            raise
        target = source.with_name(f"{source.stem}_aligned{source.suffix}")
        logger.warning(
            "Target file is locked (likely open in Excel); writing aligned copy to %s",
            target,
        )
        _write_csv(clean_df, target)
    return target, len(clean_df)


def verify_csv_alignment(path: Path) -> tuple[bool, int, int, int]:
    """Verify 1-line-per-row alignment and uniform column counts on a written CSV."""
    text = path.read_text(encoding="utf-8-sig")
    physical_lines = len(text.splitlines())
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    if not rows:
        return False, physical_lines, 0, 0
    header_cols = len(rows[0])
    data_rows = len(rows) - 1
    uniform_cols = all(len(row) == header_cols for row in rows)
    single_line_per_row = physical_lines == len(rows)
    return (uniform_cols and single_line_per_row), physical_lines, data_rows, header_cols


def print_summary(
    df: pd.DataFrame,
    task_results: Sequence[ScrapeTaskResult],
    written_files: Sequence[Path],
) -> None:
    """Print clear breakdown of extracted records, column coverage, and output paths."""
    print("\n" + "=" * 72)
    print("JOBSPY EXTRACTION SUMMARY (NAUKRI + LINKEDIN + INDEED)")
    print("=" * 72)

    total_rows = len(df)
    print(f"Total Exported Jobs : {total_rows}")
    print(f"Total Columns       : {len(df.columns)}")

    if not df.empty and "site" in df.columns:
        counts = df["site"].value_counts().to_dict()
        print("Rows by Source      :", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))

    empty_tasks = [r for r in task_results if r.df.empty and r.error]
    if empty_tasks:
        print(f"Empty / Throttled   : {len(empty_tasks)} task(s):")
        for err in empty_tasks:
            print(f"  - [{err.source}] {err.role} @ {err.location}: {err.error}")

    print("\nExported CSV File(s):")
    for path in written_files:
        ok, lines_cnt, rows_cnt, cols_cnt = verify_csv_alignment(path)
        align_badge = "ALIGNED" if ok else "CHECK"
        print(f"  -> {path} [{align_badge}: {lines_cnt} lines = 1 header + {rows_cnt} rows, {cols_cnt} cols]")

    if total_rows > 0:
        print("\nColumn Coverage (Non-Empty Rows):")
        for col in df.columns:
            non_empty = int(
                df[col].notna().sum()
                if df[col].dtype != object
                else (df[col].notna() & (df[col].astype(str).str.strip() != "")).sum()
            )
            print(f"  - {col:<24}: {non_empty}/{total_rows}")

    print("=" * 72 + "\n")


def parse_args(argv: Sequence[str] | None = None) -> ExtractConfig:
    """Parse CLI arguments into ExtractConfig."""
    parser = argparse.ArgumentParser(
        description="Extract all JobSpy columns from Naukri, LinkedIn, and Indeed to CSV."
    )
    parser.add_argument(
        "--sources",
        nargs="+",
        choices=SUPPORTED_SOURCES,
        default=list(SUPPORTED_SOURCES),
        help="Job boards to scrape (default: naukri linkedin indeed).",
    )
    parser.add_argument(
        "--role",
        "--search",
        dest="role",
        default=DEFAULT_ROLE,
        help="Single job role to search (default: 'Data Analyst').",
    )
    parser.add_argument(
        "--locations",
        nargs="+",
        default=["India"],
        help="One or more target locations (default: 'India').",
    )
    parser.add_argument(
        "--results",
        type=int,
        default=25,
        help="Results wanted per source per query (default: 25).",
    )
    parser.add_argument(
        "--country",
        default="India",
        help="Country parameter passed to Indeed/JobSpy (default: India).",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=DEFAULT_DAYS,
        help="Extract jobs from the last N days; pass 0 for all dates (default: 7).",
    )
    parser.add_argument(
        "--hours",
        type=int,
        default=None,
        help="Optional exact hour window override (overrides --days).",
    )
    parser.add_argument(
        "--distance",
        type=int,
        default=50,
        help="Search radius in miles/km passed to JobSpy (default: 50).",
    )
    parser.add_argument(
        "--remote",
        action="store_true",
        help="Filter for remote jobs only.",
    )
    parser.add_argument(
        "--job-type",
        choices=["fulltime", "parttime", "internship", "contract"],
        default=None,
        help="Filter by job type (optional).",
    )
    parser.add_argument(
        "--format",
        dest="description_format",
        choices=["plain", "markdown", "html"],
        default="plain",
        help="Description text format requested from JobSpy (default: plain).",
    )
    parser.add_argument(
        "--no-fetch-description",
        action="store_true",
        help="Skip full job page fetch (faster, fewer populated fields).",
    )
    parser.add_argument(
        "--enforce-annual-salary",
        action="store_true",
        help="Normalize wages/monthly salaries into annual amounts.",
    )
    parser.add_argument(
        "--no-dedupe",
        action="store_true",
        help="Keep duplicate job_url rows across multiple searches.",
    )
    parser.add_argument(
        "--raw-columns-only",
        action="store_true",
        help="Export only JobSpy's 34 native columns without search metadata columns.",
    )
    parser.add_argument(
        "--split-by-source",
        action="store_true",
        help="Also generate separate CSV files per source alongside the combined CSV.",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=1,
        help="Retry attempts per source when 0 rows/errors occur (default: 1).",
    )
    parser.add_argument(
        "--retry-delay",
        type=float,
        default=6.0,
        help="Base seconds to wait before retrying a throttled source (default: 6.0).",
    )
    parser.add_argument(
        "--query-delay",
        type=float,
        default=2.5,
        help="Delay in seconds between sequential queries to the same source (default: 2.5).",
    )
    parser.add_argument(
        "--proxies",
        nargs="+",
        default=None,
        help="Optional proxy URLs passed to JobSpy (e.g. http://user:pass@host:port).",
    )
    parser.add_argument(
        "--verbose",
        type=int,
        choices=[0, 1, 2],
        default=1,
        help="JobSpy internal verbosity: 0=errors, 1=warnings, 2=all logs (default: 1).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Exact CSV file path to write (default: timestamped file in jobspy_extractor/output/).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory for timestamped CSV exports when --output is omitted.",
    )
    parser.add_argument(
        "--clean-csv",
        nargs="+",
        type=Path,
        default=None,
        help="Clean and re-align one or more existing CSV files in-place without scraping.",
    )

    args = parser.parse_args(argv)
    resolved_hours = (
        args.hours
        if args.hours is not None
        else (args.days * 24 if args.days and args.days > 0 else None)
    )
    return ExtractConfig(
        sources=tuple(dict.fromkeys(args.sources)),
        roles=(args.role.strip() or DEFAULT_ROLE,),
        locations=tuple(args.locations),
        results_wanted=max(1, args.results),
        country=args.country,
        hours_old=resolved_hours,
        distance=args.distance,
        is_remote=args.remote,
        job_type=args.job_type,
        description_format=args.description_format,
        fetch_description=not args.no_fetch_description,
        enforce_annual_salary=args.enforce_annual_salary,
        deduplicate=not args.no_dedupe,
        include_meta_columns=not args.raw_columns_only,
        split_by_source=args.split_by_source,
        retries=max(0, args.retries),
        retry_delay=max(0.0, args.retry_delay),
        query_delay=max(0.0, args.query_delay),
        proxies=tuple(args.proxies) if args.proxies else None,
        verbose=args.verbose,
        output_path=args.output,
        output_dir=args.output_dir,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for CLI execution."""
    _ensure_utf8_console()
    if argv is None:
        argv = sys.argv[1:]
    if "--clean-csv" in argv:
        clean_parser = argparse.ArgumentParser(add_help=False)
        clean_parser.add_argument("--clean-csv", nargs="+", type=Path, required=True)
        clean_args, _ = clean_parser.parse_known_args(argv)
        for path in clean_args.clean_csv:
            written, row_count = clean_existing_csv(path)
            logger.info("Cleaned %d row(s) -> %s", row_count, written)
        return 0
    config = parse_args(argv)
    df, task_results = run_extraction(config)
    written_files = export_csv(df, config)
    print_summary(df, task_results, written_files)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

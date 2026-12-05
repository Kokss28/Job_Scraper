# Standalone JobSpy Multi-Source CSV Extractor (`Data Analyst` • Last 7 Days)

Isolated Python module for extracting **`Data Analyst`** jobs posted in the **last 7 days** across **Naukri**, **LinkedIn**, and **Indeed** using `python-jobspy`, with **all 34 native JobSpy columns** exported directly to clean UTF-8 CSV files.

This folder is completely self-contained and does not touch or modify any other code in the repository.

---

## Quick Start

Run with your project virtual environment (extracts **`Data Analyst`** across **Naukri, LinkedIn, Indeed** for the **last 7 days**):

```powershell
.venv\Scripts\python.exe jobspy_extractor\extract_jobs.py
```

CSV files are saved automatically to `jobspy_extractor/output/data_analyst_last7d_naukri_linkedin_indeed_YYYYMMDD_HHMMSS.csv`.

---

## Common Usage Examples

```powershell
# 1. Default run: Data Analyst in India, last 7 days, 25 jobs per source
.venv\Scripts\python.exe jobspy_extractor\extract_jobs.py

# 2. Extract more results per source (e.g. 50 per site) for Chennai or Bengaluru
.venv\Scripts\python.exe jobspy_extractor\extract_jobs.py `
  --locations "Bengaluru" "Chennai" `
  --results 50

# 3. Also save individual per-source CSV files alongside the combined CSV
.venv\Scripts\python.exe jobspy_extractor\extract_jobs.py `
  --split-by-source `
  --output jobspy_extractor\output\data_analyst_7d.csv

# 4. Export ONLY JobSpy's 34 native columns (exclude search_term/search_location/extracted_at)
.venv\Scripts\python.exe jobspy_extractor\extract_jobs.py --raw-columns-only

# 5. Clean & align an existing CSV file so each job sits cleanly on a single line
.venv\Scripts\python.exe jobspy_extractor\extract_jobs.py --clean-csv jobspy_extractor\output\data_analyst_jobs.csv
```

---

## Exported Columns (All 34 JobSpy Columns + 3 Query Metadata Columns)

1. `id`
2. `site` (`naukri`, `linkedin`, `indeed`)
3. `job_url`
4. `job_url_direct`
5. `title`
6. `company`
7. `location`
8. `date_posted`
9. `job_type`
10. `salary_source`
11. `interval`
12. `min_amount`
13. `max_amount`
14. `currency`
15. `is_remote`
16. `job_level`
17. `job_function`
18. `listing_type`
19. `emails`
20. `description` (full description fetched via `fetch_description=True`)
21. `company_industry`
22. `company_url`
23. `company_logo`
24. `company_url_direct`
25. `company_addresses`
26. `company_num_employees`
27. `company_revenue`
28. `company_description`
29. `skills`
30. `experience_range`
31. `company_rating`
32. `company_reviews_count`
33. `vacancy_count`
34. `work_from_home_type`
35. `search_term` *(optional, omitted with `--raw-columns-only`)*
36. `search_location` *(optional, omitted with `--raw-columns-only`)*
37. `extracted_at` *(optional, omitted with `--raw-columns-only`)*

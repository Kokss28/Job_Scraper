import { NextResponse } from "next/server";
import fs from "fs";
import path from "path";
import { createClient } from "@/lib/supabase/server";
import { applyValidCollectedAtFilter } from "@/lib/data-service";
import { hasEnvVars } from "@/lib/utils";
import { CITY_SEARCH_ALIASES, EXPERIENCE_FILTER_OPTIONS, parseExpNumber } from "@/lib/taxonomy";

const UTF8_BOM = "\uFEFF";
const SUPABASE_PAGE_SIZE = 1000;
const MAX_EXPORT_ROWS = 20000;

const EXPORT_COLUMNS = [
  "job_id",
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
  "collected_at",
  "link",
  "full_description",
] as const;

type ExportFilters = {
  sourcesParam: string | null;
  hours: number;
  cityParam: string | null;
  stateParam: string | null;
  expParam: string | null;
  queryParam: string | null;
  skillParam: string | null;
  recentOnly: string | null;
};

// RFC 4180 compliant CSV parser supporting quoted newlines and escaped double quotes
function parseCsvRecords(text: string): string[][] {
  const cleanText = text.charCodeAt(0) === 0xfeff ? text.slice(1) : text;
  const records: string[][] = [];
  let row: string[] = [];
  let field = "";
  let inQuotes = false;

  for (let i = 0; i < cleanText.length; i++) {
    const char = cleanText[i];
    const nextChar = cleanText[i + 1];

    if (inQuotes) {
      if (char === '"') {
        if (nextChar === '"') {
          field += '"';
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        field += char;
      }
    } else {
      if (char === '"') {
        inQuotes = true;
      } else if (char === ",") {
        row.push(field);
        field = "";
      } else if (char === "\r") {
        if (nextChar === "\n") i++;
        row.push(field);
        field = "";
        if (row.some((f) => f.trim().length > 0)) {
          records.push(row);
        }
        row = [];
      } else if (char === "\n") {
        row.push(field);
        field = "";
        if (row.some((f) => f.trim().length > 0)) {
          records.push(row);
        }
        row = [];
      } else {
        field += char;
      }
    }
  }

  if (field.length > 0 || row.length > 0) {
    row.push(field);
    if (row.some((f) => f.trim().length > 0)) {
      records.push(row);
    }
  }

  return records;
}

/** Escape a single cell per RFC 4180 while normalizing CRLF inside fields to LF. */
function escapeCsvCell(value: unknown): string {
  const normalized = String(value ?? "").replace(/\r\n?/g, "\n");
  if (
    normalized.includes(",") ||
    normalized.includes('"') ||
    normalized.includes("\n")
  ) {
    return `"${normalized.replace(/"/g, '""')}"`;
  }
  return normalized;
}

function formatCsvRecords(records: string[][]): string {
  return records
    .map((row) => row.map((val) => escapeCsvCell(val)).join(","))
    .join("\r\n");
}

function formatJobRowsCsv(rows: Record<string, unknown>[]): string {
  return rows
    .map((row) => EXPORT_COLUMNS.map((col) => escapeCsvCell(row[col])).join(","))
    .join("\r\n");
}

function buildExportFilename(cityParam: string | null, hours: number): string {
  const timestamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
  const hoursTag = hours > 0 ? `last_${hours}h_` : "";
  const cityTag =
    cityParam && cityParam !== "All India"
      ? `${cityParam.toLowerCase().replace(/[^a-z0-9]/g, "_")}_`
      : "";
  return `extracted_jobs_${cityTag}${hoursTag}${timestamp}.csv`;
}

function csvDownloadHeaders(filename: string): HeadersInit {
  return {
    "Content-Type": "text/csv; charset=utf-8",
    "Content-Disposition": `attachment; filename="${filename}"`,
    "Cache-Control": "no-store, no-cache, must-revalidate",
  };
}

function applySupabaseExportFilters(query: any, filters: ExportFilters) {
  let q = query;

  if (filters.queryParam?.trim()) {
    const term = filters.queryParam.trim();
    q = q.or(`title.ilike.%${term}%,company.ilike.%${term}%,skills.ilike.%${term}%,city.ilike.%${term}%`);
  }

  if (filters.skillParam?.trim()) {
    q = q.ilike("skills", `%${filters.skillParam.trim()}%`);
  }

  const cutoff =
    filters.hours > 0
      ? new Date(Date.now() - filters.hours * 60 * 60 * 1000).toISOString()
      : null;
  q = applyValidCollectedAtFilter(q, cutoff);

  if (filters.cityParam && filters.cityParam !== "All India") {
    const cLower = filters.cityParam.trim().toLowerCase();
    const aliases = CITY_SEARCH_ALIASES[cLower] || [cLower];
    const orConditions = aliases.map((a) => `city.ilike.%${a}%`).join(",");
    q = q.or(orConditions);
  }

  if (filters.stateParam) {
    q = q.ilike("state", `%${filters.stateParam.trim()}%`);
  }

  if (filters.sourcesParam && filters.sourcesParam.toLowerCase() !== "all") {
    const allowed = filters.sourcesParam
      .split(",")
      .map((s) => s.trim().toLowerCase())
      .filter(Boolean);
    if (allowed.length === 1) {
      q = q.ilike("source", `%${allowed[0]}%`);
    }
  }

  if (filters.expParam && filters.expParam.toLowerCase() !== "all") {
    const expOpt = EXPERIENCE_FILTER_OPTIONS.find((o) => o.key === filters.expParam!.trim());
    if (expOpt && expOpt.dbValues && expOpt.dbValues.length > 0) {
      q = q.in("min_experience_years", [...expOpt.dbValues]);
    }
  }

  return q;
}

async function streamSupabaseExport(filters: ExportFilters): Promise<NextResponse> {
  const supabase = await createClient();
  const selectColumns = EXPORT_COLUMNS.join(",");

  const buildPageQuery = (from: number, to: number) =>
    applySupabaseExportFilters(
      supabase
        .from("jobs")
        .select(selectColumns)
        .order("collected_at", { ascending: false, nullsFirst: false })
        .range(from, to),
      filters
    );

  const { data: firstChunk, error } = await buildPageQuery(0, SUPABASE_PAGE_SIZE - 1);
  if (error) {
    throw error;
  }

  if (!firstChunk || firstChunk.length === 0) {
    return NextResponse.json(
      { error: "No jobs matching your filter criteria were found to export." },
      { status: 404 }
    );
  }

  const filename = buildExportFilename(filters.cityParam, filters.hours);
  const encoder = new TextEncoder();

  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      try {
        controller.enqueue(encoder.encode(`${UTF8_BOM}${EXPORT_COLUMNS.join(",")}\r\n`));
        controller.enqueue(encoder.encode(`${formatJobRowsCsv(firstChunk)}\r\n`));

        let offset = firstChunk.length;
        let hasMore = firstChunk.length === SUPABASE_PAGE_SIZE;

        while (hasMore && offset < MAX_EXPORT_ROWS) {
          const to = Math.min(offset + SUPABASE_PAGE_SIZE - 1, MAX_EXPORT_ROWS - 1);
          const { data: chunk, error: chunkError } = await buildPageQuery(offset, to);
          if (chunkError || !chunk || chunk.length === 0) {
            break;
          }
          controller.enqueue(encoder.encode(`${formatJobRowsCsv(chunk)}\r\n`));
          offset += chunk.length;
          hasMore = chunk.length === SUPABASE_PAGE_SIZE;
        }
        controller.close();
      } catch (streamErr) {
        controller.error(streamErr);
      }
    },
  });

  return new NextResponse(stream, {
    status: 200,
    headers: csvDownloadHeaders(filename),
  });
}

export async function GET(request: Request) {
  try {
    const { searchParams } = new URL(request.url);
    const batch = searchParams.get("batch"); // 'latest' or 'all'
    const hoursParam = searchParams.get("hours") || searchParams.get("freshness");
    const filters: ExportFilters = {
      sourcesParam: searchParams.get("sources") || searchParams.get("source"),
      hours: hoursParam ? parseFloat(hoursParam) : 0,
      cityParam: searchParams.get("city"),
      stateParam: searchParams.get("state"),
      expParam: searchParams.get("experience"),
      queryParam: searchParams.get("q") || searchParams.get("query"),
      skillParam: searchParams.get("skill"),
      recentOnly: searchParams.get("recent"),
    };

    let rootDir = process.cwd();
    if (!fs.existsSync(path.join(rootDir, "Data"))) {
      rootDir = path.resolve(rootDir, "..");
    }
    const latestBatchPath = path.join(rootDir, "Data", "latest_extracted_jobs.csv");
    const unifiedCatalogPath = path.join(rootDir, "Data", "unified_jobs.csv");
    const historyCsvPath = path.join(rootDir, "Data", "extraction_history.csv");

    // Case 0: master extraction history audit log
    if (batch === "history") {
      if (fs.existsSync(historyCsvPath)) {
        const rawHistory = fs.readFileSync(historyCsvPath, "utf-8");
        return new NextResponse(rawHistory, {
          status: 200,
          headers: csvDownloadHeaders("extraction_history.csv"),
        });
      }
      return NextResponse.json({ error: "No extraction history recorded yet." }, { status: 404 });
    }

    // Case 1: latest extraction batch file when explicitly requested
    if (batch !== "all" && fs.existsSync(latestBatchPath)) {
      const rawLatest = fs.readFileSync(latestBatchPath, "utf-8");
      const records = parseCsvRecords(rawLatest);

      if (records.length > 1) {
        return new NextResponse(rawLatest, {
          status: 200,
          headers: csvDownloadHeaders(buildExportFilename(null, 0)),
        });
      }
    }

    // Case 2: Supabase Cloud primary export (includes full_description & streams chunks)
    if (hasEnvVars) {
      try {
        return await streamSupabaseExport(filters);
      } catch (dbErr: any) {
        if (!fs.existsSync(unifiedCatalogPath) && !fs.existsSync(latestBatchPath)) {
          return NextResponse.json(
            { error: `Database export error: ${dbErr?.message || dbErr}` },
            { status: 500 }
          );
        }
        console.warn("Supabase CSV export failed, falling back to local CSV:", dbErr);
      }
    }

    // Case 3: Local CSV fallback
    const targetPath = fs.existsSync(unifiedCatalogPath) ? unifiedCatalogPath : latestBatchPath;
    if (!fs.existsSync(targetPath)) {
      return NextResponse.json({ error: "No jobs dataset found to export." }, { status: 404 });
    }

    const fileContent = fs.readFileSync(targetPath, "utf-8");
    const records = parseCsvRecords(fileContent);

    if (records.length <= 1) {
      return new NextResponse(`${UTF8_BOM}${fileContent.replace(/^\uFEFF/, "")}`, {
        status: 200,
        headers: csvDownloadHeaders(buildExportFilename(filters.cityParam, filters.hours)),
      });
    }

    const headers = records[0];
    const colIndex = (name: string) => headers.findIndex((h) => h.toLowerCase() === name);
    const sourceIdx = colIndex("source");
    const collectedAtIdx = colIndex("collected_at");
    const cityIdx = colIndex("city");
    const stateIdx = colIndex("state");
    const minExpIdx = colIndex("min_experience_years");
    const titleIdx = colIndex("title");
    const companyIdx = colIndex("company");
    const skillsIdx = colIndex("skills");

    let dataRows = records.slice(1);

    if (filters.queryParam?.trim()) {
      const term = filters.queryParam.trim().toLowerCase();
      dataRows = dataRows.filter((cols) =>
        [titleIdx, companyIdx, skillsIdx, cityIdx]
          .filter((idx) => idx !== -1)
          .some((idx) => (cols[idx] || "").toLowerCase().includes(term))
      );
    }

    if (filters.skillParam?.trim() && skillsIdx !== -1) {
      const skill = filters.skillParam.trim().toLowerCase();
      dataRows = dataRows.filter((cols) => (cols[skillsIdx] || "").toLowerCase().includes(skill));
    }

    if (filters.cityParam && filters.cityParam !== "All India" && cityIdx !== -1) {
      const cLower = filters.cityParam.trim().toLowerCase();
      const aliases = CITY_SEARCH_ALIASES[cLower] || [cLower];
      dataRows = dataRows.filter((cols) => {
        const jc = (cols[cityIdx] || "").toLowerCase();
        return aliases.some((a) => jc.includes(a));
      });
    }

    if (filters.stateParam && stateIdx !== -1) {
      const sLower = filters.stateParam.trim().toLowerCase();
      dataRows = dataRows.filter((cols) => (cols[stateIdx] || "").toLowerCase().includes(sLower));
    }

    if (filters.sourcesParam && filters.sourcesParam.toLowerCase() !== "all" && sourceIdx !== -1) {
      const allowedSources = filters.sourcesParam
        .split(",")
        .map((s) => s.trim().toLowerCase())
        .filter(Boolean);

      if (allowedSources.length > 0) {
        dataRows = dataRows.filter((cols) => {
          const src = (cols[sourceIdx] || "").toLowerCase().trim();
          return allowedSources.some((allowed) => src.includes(allowed) || allowed.includes(src));
        });
      }
    }

    if (filters.expParam && filters.expParam.toLowerCase() !== "all" && minExpIdx !== -1) {
      const tier = filters.expParam.trim();
      dataRows = dataRows.filter((cols) => {
        const minExp = parseExpNumber(cols[minExpIdx]);
        if (minExp === null) return false;
        if (tier === "0-2") return minExp <= 2.0;
        if (tier === "3-5") return minExp >= 3.0 && minExp <= 5.0;
        if (tier === "6-8") return minExp >= 6.0 && minExp <= 8.0;
        if (tier === "8+") return minExp >= 8.0;
        return true;
      });
    }

    if (filters.hours > 0 && collectedAtIdx !== -1) {
      const cutoffMs = Date.now() - filters.hours * 3600 * 1000;
      dataRows = dataRows.filter((cols) => {
        const dateStr = (cols[collectedAtIdx] || "").trim();
        if (!dateStr || dateStr.toLowerCase() === "not specified") {
          return false;
        }
        const parsed = Date.parse(dateStr);
        return !isNaN(parsed) && parsed >= cutoffMs;
      });
    }

    if (filters.recentOnly && !isNaN(Number(filters.recentOnly))) {
      const limit = Math.max(1, Number(filters.recentOnly));
      dataRows = dataRows.slice(-limit);
    }

    if (dataRows.length === 0) {
      return NextResponse.json(
        { error: "No jobs matching your filter criteria were found to export." },
        { status: 404 }
      );
    }

    const outputCsv = `${UTF8_BOM}${formatCsvRecords([headers, ...dataRows])}`;
    return new NextResponse(outputCsv, {
      status: 200,
      headers: csvDownloadHeaders(buildExportFilename(filters.cityParam, filters.hours)),
    });
  } catch (error: any) {
    return NextResponse.json(
      { error: error?.message || "Failed to download extracted jobs CSV" },
      { status: 500 }
    );
  }
}

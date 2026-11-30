import { NextResponse } from "next/server";
import fs from "fs";
import path from "path";
import { getSupabaseAdmin } from "@/lib/portal-db";
import { createClient } from "@/lib/supabase/server";
import { hasEnvVars } from "@/lib/utils";

export const dynamic = "force-dynamic";

const HISTORY_BUCKET = "extraction-history";
const HISTORY_INDEX_FILE = "history.json";

type RawHistoryRecord = Record<string, any>;

function getTodayIstDate(): string {
  try {
    return new Intl.DateTimeFormat("en-CA", {
      timeZone: "Asia/Kolkata",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(new Date());
  } catch {
    return new Date().toISOString().slice(0, 10);
  }
}

function getSupabasePublicUrl(): string {
  return (
    process.env.SUPABASE_URL ||
    process.env.NEXT_PUBLIC_SUPABASE_URL ||
    ""
  ).replace(/\/+$/, "");
}

function parseCsv(text: string): Record<string, string>[] {
  const lines = text.split(/\r?\n/).filter((l) => l.trim().length > 0);
  if (lines.length < 2) return [];

  // Parse header and strip BOM
  const headers = lines[0]
    .split(",")
    .map((h) => h.replace(/^\uFEFF/, "").trim());

  const records: Record<string, string>[] = [];

  for (let i = 1; i < lines.length; i++) {
    const line = lines[i];
    // Regex to split by comma ignoring commas inside quotes
    const regex = /(?:,|\n|^)("(?:(?:"")*[^"]*)*"|[^",\n]*|(?:\n|$))/g;
    const values: string[] = [];
    let match;
    while ((match = regex.exec(line)) !== null) {
      let val = match[1] ?? "";
      if (val.startsWith('"') && val.endsWith('"')) {
        val = val.slice(1, -1).replace(/""/g, '"');
      }
      values.push(val.trim());
      if (match.index === regex.lastIndex) {
        regex.lastIndex++;
      }
    }

    if (values.length >= headers.length) {
      const rec: Record<string, string> = {};
      headers.forEach((h, idx) => {
        rec[h] = values[idx] ?? "";
      });
      records.push(rec);
    }
  }

  return records;
}

function calculateStartTime(dateStr: string, timeStr: string, durationSeconds: number): string {
  try {
    // timeStr e.g. "11:25:37 AM"
    const match = timeStr.match(/(\d+):(\d+):(\d+)\s*(AM|PM)/i);
    if (!match) return timeStr;

    let [_, hoursStr, minsStr, secsStr, ampm] = match;
    let hours = parseInt(hoursStr, 10);
    const mins = parseInt(minsStr, 10);
    const secs = parseInt(secsStr, 10);

    if (ampm.toUpperCase() === "PM" && hours < 12) hours += 12;
    if (ampm.toUpperCase() === "AM" && hours === 12) hours = 0;

    const [year, month, day] = dateStr.split("-").map((n) => parseInt(n, 10));
    const compDate = new Date(Date.UTC(year, month - 1, day, hours, mins, secs));

    const startDate = new Date(compDate.getTime() - Math.round(durationSeconds * 1000));
    let sHours = startDate.getUTCHours();
    const sMins = startDate.getUTCMinutes();
    const sSecs = startDate.getUTCSeconds();
    const sAmpm = sHours >= 12 ? "PM" : "AM";
    sHours = sHours % 12 || 12;

    const pad = (n: number) => (n < 10 ? `0${n}` : `${n}`);
    return `${pad(sHours)}:${pad(sMins)}:${pad(sSecs)} ${sAmpm}`;
  } catch {
    return timeStr;
  }
}

function toCanonicalRecord(raw: RawHistoryRecord): Record<string, string> {
  // Support both CSV/Storage Pascal_Snake keys and SQL snake_case columns
  const str = (pascalKey: string, snakeKey?: string, fallback = ""): string => {
    const val = raw[pascalKey] ?? (snakeKey ? raw[snakeKey] : undefined) ?? fallback;
    return val === null || val === undefined ? fallback : String(val).trim();
  };

  return {
    Run_Key: str("Run_Key", "run_key"),
    Extraction_Time_IST: str("Extraction_Time_IST", "extraction_time_ist"),
    Extraction_Time_UTC: str("Extraction_Time_UTC", "extraction_time_utc"),
    Domain: str("Domain", "domain", "General Tech Sourcing"),
    Slot: str("Slot", "slot", "Standard"),
    Keywords: str("Keywords", "keywords", "Python developer"),
    Location: str("Location", "location", "India"),
    Sources: str("Sources", "sources", "LinkedIn, Naukri, Indeed"),
    Jobs_Extracted_Now: str("Jobs_Extracted_Now", "jobs_extracted_now", "0"),
    New_Jobs_Added: str("New_Jobs_Added", "new_jobs_added", "0"),
    Total_Database_Jobs: str("Total_Database_Jobs", "total_database_jobs", "0"),
    Yield_LinkedIn: str("Yield_LinkedIn", "yield_linkedin", "0"),
    Yield_Naukri: str("Yield_Naukri", "yield_naukri", "0"),
    Yield_Indeed: str("Yield_Indeed", "yield_indeed", "0"),
    Duration_Seconds: str("Duration_Seconds", "duration_seconds", "0"),
    Status: str("Status", "status", "SUCCESS"),
    Batch_CSV_File: str("Batch_CSV_File", "batch_csv_file"),
    Batch_CSV_Path: str("Batch_CSV_Path", "batch_csv_path"),
    Error_Notes: str("Error_Notes", "error_notes"),
  };
}

function getRecordSignature(rec: Record<string, string>): string {
  const timeKey = rec.Extraction_Time_UTC || rec.Extraction_Time_IST;
  return `${timeKey}|${rec.Domain}|${rec.Keywords}`;
}

function getSortableEpochMs(rec: Record<string, string>): number {
  const utc = rec.Extraction_Time_UTC;
  if (utc) {
    const parsed = Date.parse(utc.replace(" UTC", "Z").replace(" ", "T"));
    if (!Number.isNaN(parsed)) return parsed;
  }
  const ist = rec.Extraction_Time_IST;
  if (ist) {
    const m = ist.match(/^(\d{4}-\d{2}-\d{2})\s+(\d{1,2}):(\d{2}):(\d{2})\s*(AM|PM)/i);
    if (m) {
      let hr = parseInt(m[2], 10);
      const ampm = m[5].toUpperCase();
      if (ampm === "PM" && hr < 12) hr += 12;
      if (ampm === "AM" && hr === 12) hr = 0;
      const iso = `${m[1]}T${String(hr).padStart(2, "0")}:${m[3]}:${m[4]}+05:30`;
      const parsed = Date.parse(iso);
      if (!Number.isNaN(parsed)) return parsed;
    }
  }
  return 0;
}

function loadLocalCsvRecords(): Record<string, string>[] {
  try {
    let rootDir = process.cwd();
    if (!fs.existsSync(path.join(rootDir, "Data"))) {
      rootDir = path.resolve(rootDir, "..");
    }
    const candidates = [
      path.join(rootDir, "Data", "extraction_history.csv"),
      path.join(rootDir, "Data", "extraction_history_overflow.csv"),
    ];
    const records: Record<string, string>[] = [];
    for (const csvPath of candidates) {
      if (!fs.existsSync(csvPath)) continue;
      const rawCsv = fs.readFileSync(csvPath, "utf-8");
      records.push(...parseCsv(rawCsv).map((r) => toCanonicalRecord(r)));
    }
    return records;
  } catch {
    return [];
  }
}

async function loadCloudSqlHistory(supabaseAdmin: ReturnType<typeof getSupabaseAdmin>): Promise<Record<string, string>[]> {
  try {
    const client = supabaseAdmin || (hasEnvVars ? await createClient() : null);
    if (!client) return [];
    const { data, error } = await client
      .from("extraction_history")
      .select("*")
      .order("id", { ascending: true })
      .limit(2000);
    if (error || !Array.isArray(data)) return [];
    return data.map((row) => toCanonicalRecord(row));
  } catch {
    return [];
  }
}

async function loadCloudStorageHistory(
  supabaseAdmin: ReturnType<typeof getSupabaseAdmin>,
  targetDate?: string
): Promise<Record<string, string>[]> {
  const results: Record<string, string>[] = [];

  try {
    let indexPayload: any = null;
    if (supabaseAdmin) {
      const { data, error } = await supabaseAdmin.storage
        .from(HISTORY_BUCKET)
        .download(HISTORY_INDEX_FILE);
      if (!error && data) {
        indexPayload = JSON.parse(await data.text());
      }
    }

    if (!indexPayload) {
      const sbUrl = getSupabasePublicUrl();
      if (sbUrl) {
        const res = await fetch(
          `${sbUrl}/storage/v1/object/public/${HISTORY_BUCKET}/${HISTORY_INDEX_FILE}?t=${Date.now()}`,
          { cache: "no-store" }
        );
        if (res.ok) {
          indexPayload = await res.json();
        }
      }
    }

    const indexRuns: RawHistoryRecord[] = Array.isArray(indexPayload)
      ? indexPayload
      : Array.isArray(indexPayload?.runs)
      ? indexPayload.runs
      : [];

    for (const item of indexRuns) {
      results.push(toCanonicalRecord(item));
    }

    // Check per-run objects for the active date in case concurrent runs updated files without re-merging history.json yet
    if (supabaseAdmin && targetDate && /^\d{4}-\d{2}-\d{2}$/.test(targetDate)) {
      const seenKeys = new Set(results.map((r) => r.Run_Key).filter(Boolean));
      const { data: listed, error: listErr } = await supabaseAdmin.storage
        .from(HISTORY_BUCKET)
        .list(`runs/${targetDate}`, { limit: 200 });
      if (!listErr && Array.isArray(listed)) {
        const missingFiles = listed.filter((obj) => {
          if (!obj?.name?.endsWith(".json")) return false;
          const m = obj.name.match(/_([0-9a-f]{8})\.json$/i);
          if (!m) return true;
          const prefix = m[1].toLowerCase();
          return !Array.from(seenKeys).some((k) => k.toLowerCase().startsWith(prefix));
        });

        await Promise.all(
          missingFiles.map(async (obj) => {
            try {
              const { data: blob, error: dlErr } = await supabaseAdmin.storage
                .from(HISTORY_BUCKET)
                .download(`runs/${targetDate}/${obj.name}`);
              if (!dlErr && blob) {
                results.push(toCanonicalRecord(JSON.parse(await blob.text())));
              }
            } catch {}
          })
        );
      }
    }
  } catch (err) {
    console.warn("[ExtractionHistory] Cloud Storage read note:", err);
  }

  return results;
}

async function getLiveCatalogPostingsCount(
  supabaseAdmin: ReturnType<typeof getSupabaseAdmin>,
  fallbackTotal: number
): Promise<number> {
  try {
    const client = supabaseAdmin || (hasEnvVars ? await createClient() : null);
    if (client) {
      const { count, error } = await client
        .from("jobs")
        .select("job_id", { count: "exact", head: true });
      if (!error && typeof count === "number" && count >= 0) {
        return count;
      }
    }
  } catch {}
  return fallbackTotal > 0 ? fallbackTotal : 0;
}

export async function GET(request: Request) {
  try {
    const { searchParams } = new URL(request.url);
    const requestedDate = searchParams.get("date"); // e.g. "2026-11-30"
    const todayIst = getTodayIstDate();
    const targetDateForIndex = requestedDate || todayIst;

    const supabaseAdmin = getSupabaseAdmin();

    const [sqlRecords, storageRecords, localRecords] = await Promise.all([
      loadCloudSqlHistory(supabaseAdmin),
      loadCloudStorageHistory(supabaseAdmin, targetDateForIndex),
      Promise.resolve(loadLocalCsvRecords()),
    ]);

    // Merge and deduplicate across Supabase SQL, Supabase Storage, and local CSV
    const dedupedMap = new Map<string, Record<string, string>>();
    for (const rec of [...storageRecords, ...sqlRecords, ...localRecords]) {
      if (!rec.Extraction_Time_IST && !rec.Extraction_Time_UTC) continue;
      dedupedMap.set(getRecordSignature(rec), rec);
    }

    const records = Array.from(dedupedMap.values()).sort((a, b) => {
      const diff = getSortableEpochMs(a) - getSortableEpochMs(b);
      if (diff !== 0) return diff;
      return getRecordSignature(a).localeCompare(getRecordSignature(b));
    });

    const latestDbTotal = records.reduce((maxVal, rec) => {
      const n = parseInt(rec["Total_Database_Jobs"] || "0", 10) || 0;
      return n > maxVal ? n : maxVal;
    }, 0);

    const catalogPostings = await getLiveCatalogPostingsCount(supabaseAdmin, latestDbTotal);

    if (records.length === 0) {
      return NextResponse.json(
        {
          success: true,
          dates: [],
          selectedDate: requestedDate || todayIst,
          summary: {
            totalRuns: 0,
            totalExtracted: 0,
            completedCount: 0,
            failedCount: 0,
            sourceYields: { LinkedIn: 0, Naukri: 0, Indeed: 0 },
          },
          runs: [],
          catalogPostings,
          activeSourcingApis: 3,
          lastUpdated: new Date().toISOString(),
        },
        {
          headers: {
            "Cache-Control": "no-store, no-cache, must-revalidate",
          },
        }
      );
    }

    const parsedRuns = records.map((rec, index) => {
      const timeIst = rec["Extraction_Time_IST"] || "";
      // Expected format: "2026-11-14 11:25:37 AM IST"
      const datePart = timeIst.slice(0, 10);
      const timeMatch = timeIst.match(/(\d{2}:\d{2}:\d{2}\s*(?:AM|PM))/i);
      const completionTime = timeMatch ? timeMatch[1] : timeIst.slice(11).replace("IST", "").trim();

      const durationSec = parseFloat(rec["Duration_Seconds"] || "0") || 0;
      const startTime = calculateStartTime(datePart, completionTime, durationSec);

      let durationFormatted = `${durationSec.toFixed(1)}s`;
      if (durationSec >= 60) {
        const m = Math.floor(durationSec / 60);
        const s = Math.round(durationSec % 60);
        durationFormatted = `${m}m ${s}s`;
      }

      const rawStatus = (rec["Status"] || "SUCCESS").trim().toUpperCase();
      let status: "Completed" | "Failed" | "Running" = "Completed";
      if (rawStatus === "FAILED" || rec["Error_Notes"]) {
        status = "Failed";
      } else if (rawStatus === "RUNNING") {
        status = "Running";
      }

      const totalExtracted = parseInt(rec["Jobs_Extracted_Now"] || "0", 10) || 0;
      const newJobs = parseInt(rec["New_Jobs_Added"] || "0", 10) || 0;
      const yieldLinkedIn = parseInt(rec["Yield_LinkedIn"] || "0", 10) || 0;
      const yieldNaukri = parseInt(rec["Yield_Naukri"] || "0", 10) || 0;
      const yieldIndeed = parseInt(rec["Yield_Indeed"] || "0", 10) || 0;

      return {
        id: `run_${datePart.replace(/-/g, "")}_${index}_${completionTime.replace(/[^0-9]/g, "")}`,
        date: datePart,
        startTime: `${startTime} IST`,
        completionTime: `${completionTime} IST`,
        durationSeconds: durationSec,
        durationFormatted,
        totalJobs: totalExtracted,
        newJobs,
        totalDatabase: parseInt(rec["Total_Database_Jobs"] || "0", 10) || catalogPostings,
        sources: rec["Sources"] || "LinkedIn, Naukri, Indeed",
        domain: rec["Domain"] || "General Tech Sourcing",
        slot: rec["Slot"] || "Standard",
        keywords: rec["Keywords"] || "Python developer",
        location: rec["Location"] || "India",
        status,
        yieldLinkedIn,
        yieldNaukri,
        yieldIndeed,
        batchCsvFile: rec["Batch_CSV_File"] || "",
        batchCsvPath: rec["Batch_CSV_Path"] || "",
        errorNotes: rec["Error_Notes"] || null,
        fullTimestampIst: timeIst,
      };
    });

    // Extract all unique dates present
    const uniqueDates = Array.from(new Set(parsedRuns.map((r) => r.date).filter(Boolean)))
      .sort((a, b) => b.localeCompare(a));

    // Always honor requestedDate if provided; otherwise fallback to latest date available or today
    const selectedDate = requestedDate
      ? requestedDate
      : (uniqueDates[0] || todayIst);

    // Filter to selected date only (reverse so most recent extraction is top)
    const dateRuns = parsedRuns
      .filter((r) => r.date === selectedDate)
      .reverse();

    const summary = {
      totalRuns: dateRuns.length,
      totalExtracted: dateRuns.reduce((acc, r) => acc + (r.status === "Completed" ? r.totalJobs : 0), 0),
      completedCount: dateRuns.filter((r) => r.status === "Completed").length,
      failedCount: dateRuns.filter((r) => r.status === "Failed").length,
      sourceYields: {
        LinkedIn: dateRuns.reduce((acc, r) => acc + r.yieldLinkedIn, 0),
        Naukri: dateRuns.reduce((acc, r) => acc + r.yieldNaukri, 0),
        Indeed: dateRuns.reduce((acc, r) => acc + r.yieldIndeed, 0),
      },
    };

    return NextResponse.json(
      {
        success: true,
        dates: uniqueDates,
        selectedDate,
        summary,
        runs: dateRuns,
        catalogPostings,
        activeSourcingApis: 3,
        lastUpdated: new Date().toISOString(),
      },
      {
        headers: {
          "Cache-Control": "no-store, no-cache, must-revalidate",
        },
      }
    );
  } catch (err: any) {
    return NextResponse.json(
      { success: false, error: err?.message || "Failed to fetch extraction history" },
      { status: 500 }
    );
  }
}


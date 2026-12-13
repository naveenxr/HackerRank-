"use client";

import React, { useEffect, useMemo, useState } from "react";
import { api, ReportsSummaryResponse } from "@/lib/api";
import { ErrorBanner, LoadingPanel, PageHeader, StatCard } from "@/components/UiStates";

const REQUIRED_COLUMNS = [
  "case_id",
  "allocations_json",
  "unallocated_budget_usd",
  "decision_metrics_json",
  "creative_recommendations_json",
  "comparisons_json",
  "evidence_refs_json",
  "rationale",
];

export default function ReportsPage() {
  const [data, setData] = useState<ReportsSummaryResponse | null>(null);
  const [verdictSearch, setVerdictSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .reportsSummary()
      .then((res) => {
        if (!cancelled) setData(res);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load evaluation reports");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const filteredVerdicts = useMemo(() => {
    if (!data) return [];
    const q = verdictSearch.trim().toLowerCase();
    if (!q) return data.verdict_preview;
    return data.verdict_preview.filter(
      (v) =>
        v.case_id.toLowerCase().includes(q) ||
        v.verdict.toLowerCase().includes(q) ||
        v.notes.toLowerCase().includes(q)
    );
  }, [data, verdictSearch]);

  if (loading) {
    return <LoadingPanel message="Loading evaluation verdicts and token usage reports..." />;
  }

  if (error || !data) {
    return <ErrorBanner message={error || "Reports summary unavailable"} />;
  }

  const evalSummary = data.evaluation_summary || {};
  const evalEntries = Object.entries(evalSummary);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Reports & Submission CSVs"
        subtitle="Inspect full-run evaluation verdicts, Gemini API token/cost telemetry, and download validated 8-column CSV outputs."
      />

      {/* Top KPIs & Downloads */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Scored Output Rows"
          value={String(data.output_csv_rows)}
          hint={data.output_csv_exists ? "Root output.csv verified" : "output.csv not generated yet"}
          accent="blue"
        />
        <StatCard
          label="Verdicts Recorded"
          value={String(data.verdict_preview.length)}
          hint="From code/evaluation/evaluation.md"
          accent="emerald"
        />
        <StatCard
          label="LLM Models Tracked"
          value={String(data.usage_summary?.models?.length ?? 0)}
          hint="From code/evaluation/usage_report.md"
          accent="slate"
        />
        <StatCard
          label="CSV Output Columns"
          value="8 Required"
          hint="Strict HackerRank Orchestrate contract"
          accent="amber"
        />
      </div>

      {/* Downloads & Schema Box */}
      <section className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs lg:col-span-6">
          <h2 className="text-base font-semibold text-slate-900">Download Validated CSV Files</h2>
          <p className="mt-1 text-xs text-slate-600">
            Both downloads preserve the exact required eight-column JSON+CSV submission contract.
          </p>
          <div className="mt-4 flex flex-wrap gap-3">
            <a
              href="/api/reports/download/output"
              download="output.csv"
              className={`inline-flex items-center rounded-md px-4 py-2 text-xs font-medium text-white ${
                data.output_csv_exists
                  ? "bg-blue-600 hover:bg-blue-700"
                  : "pointer-events-none bg-slate-300"
              }`}
            >
              Download Root output.csv ({data.output_csv_rows} rows)
            </a>
            <a
              href="/api/reports/download/sample"
              download="sample_output.csv"
              className="inline-flex items-center rounded-md border border-slate-300 bg-white px-4 py-2 text-xs font-medium text-slate-800 hover:bg-slate-50"
            >
              Download sample_output.csv (37 benchmark cases)
            </a>
          </div>
          <div className="mt-4">
            <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              Exact Required Column Order
            </p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {REQUIRED_COLUMNS.map((col, idx) => (
                <span
                  key={col}
                  className="rounded border border-slate-200 bg-slate-50 px-2 py-1 font-mono text-[11px] text-slate-700"
                >
                  {idx + 1}. {col}
                </span>
              ))}
            </div>
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs lg:col-span-6">
          <h2 className="text-base font-semibold text-slate-900">Mechanical Evaluation Summary</h2>
          {evalEntries.length === 0 ? (
            <p className="mt-3 text-xs text-slate-500">No aggregate evaluation metrics loaded.</p>
          ) : (
            <dl className="mt-3 grid grid-cols-2 gap-3 text-xs">
              {evalEntries.map(([k, v]) => (
                <div key={k} className="rounded border border-slate-200 bg-slate-50 p-2.5">
                  <dt className="font-medium text-slate-500">{k.replace(/_/g, " ")}</dt>
                  <dd className="mt-0.5 font-mono text-sm font-semibold text-slate-900">{String(v)}</dd>
                </div>
              ))}
            </dl>
          )}
        </div>
      </section>

      {/* Usage Report Table */}
      <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
        <h2 className="text-base font-semibold text-slate-900">Full-Run LLM Token & Cost Report</h2>
        <p className="mt-0.5 text-xs text-slate-500">
          Parsed directly from code/evaluation/usage_report.md using actual Gemini response metadata.
        </p>
        {!data.usage_summary?.exists || !data.usage_summary.models?.length ? (
          <p className="mt-3 text-xs text-slate-500">Usage report unavailable.</p>
        ) : (
          <div className="mt-4 overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
              <thead>
                <tr className="bg-slate-50 font-semibold uppercase text-slate-500">
                  <th className="px-3 py-2">Provider</th>
                  <th className="px-3 py-2">Model</th>
                  <th className="px-3 py-2 text-right">Calls</th>
                  <th className="px-3 py-2 text-right">Failed</th>
                  <th className="px-3 py-2 text-right">Retries</th>
                  <th className="px-3 py-2 text-right">429</th>
                  <th className="px-3 py-2 text-right">503</th>
                  <th className="px-3 py-2 text-right">Input Tokens</th>
                  <th className="px-3 py-2 text-right">Output Tokens</th>
                  <th className="px-3 py-2 text-right">Total Tokens</th>
                  <th className="px-3 py-2 text-right">Est. Cost</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.usage_summary.models.map((m, idx) => (
                  <tr key={`${m.model}-${idx}`}>
                    <td className="px-3 py-2 text-slate-700">{m.provider}</td>
                    <td className="px-3 py-2 font-mono font-medium text-slate-900">{m.model}</td>
                    <td className="px-3 py-2 text-right font-mono">{m.calls}</td>
                    <td className="px-3 py-2 text-right font-mono">{m.failed}</td>
                    <td className="px-3 py-2 text-right font-mono">{m.retries}</td>
                    <td className="px-3 py-2 text-right font-mono">{m.http_429}</td>
                    <td className="px-3 py-2 text-right font-mono">{m.http_503}</td>
                    <td className="px-3 py-2 text-right font-mono">{m.input_tokens}</td>
                    <td className="px-3 py-2 text-right font-mono">{m.output_tokens}</td>
                    <td className="px-3 py-2 text-right font-mono font-semibold">{m.total_tokens}</td>
                    <td className="px-3 py-2 text-right font-mono font-semibold text-slate-900">
                      {m.estimated_cost}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Per-case Verdicts Table */}
      <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="text-base font-semibold text-slate-900">Per-Case Evaluation Verdicts</h2>
            <p className="text-xs text-slate-500">Showing {filteredVerdicts.length} of {data.verdict_preview.length} verdicts.</p>
          </div>
          <input
            type="text"
            value={verdictSearch}
            onChange={(e) => setVerdictSearch(e.target.value)}
            placeholder="Filter by case_id or verdict..."
            className="w-full max-w-xs rounded-md border border-slate-300 px-3 py-1.5 text-xs text-slate-900 focus:border-blue-600 focus:outline-none"
          />
        </div>
        <div className="mt-4 max-h-96 overflow-auto">
          <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
            <thead className="sticky top-0 bg-slate-50 font-semibold uppercase text-slate-500">
              <tr>
                <th className="px-3 py-2">Case ID</th>
                <th className="px-3 py-2">Verdict</th>
                <th className="px-3 py-2">Evidence</th>
                <th className="px-3 py-2">Reasoning</th>
                <th className="px-3 py-2">Decision</th>
                <th className="px-3 py-2">Notes</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filteredVerdicts.map((v) => (
                <tr key={v.case_id}>
                  <td className="px-3 py-2 font-mono font-medium text-slate-900">{v.case_id}</td>
                  <td className="px-3 py-2">
                    <span
                      className={`inline-block rounded px-2 py-0.5 font-semibold ${
                        v.verdict.toUpperCase() === "PASS"
                          ? "bg-emerald-50 text-emerald-700"
                          : "bg-red-50 text-red-700"
                      }`}
                    >
                      {v.verdict}
                    </span>
                  </td>
                  <td className="px-3 py-2 text-slate-700">{v.evidence}</td>
                  <td className="px-3 py-2 text-slate-700">{v.reasoning}</td>
                  <td className="px-3 py-2 text-slate-700">{v.decision}</td>
                  <td className="px-3 py-2 text-slate-600">{v.notes}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}


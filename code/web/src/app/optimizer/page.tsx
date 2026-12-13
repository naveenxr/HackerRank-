"use client";

import React, { useEffect, useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api, CaseAnalysisResponse, fmtNum, fmtUsd, OptimizeJobResponse, RequestListItem } from "@/lib/api";
import { ErrorBanner, LoadingPanel, PageHeader, StatCard } from "@/components/UiStates";

export default function OptimizerPage() {
  const [requests, setRequests] = useState<RequestListItem[]>([]);
  const [search, setSearch] = useState("");
  const [selectedCaseId, setSelectedCaseId] = useState("");
  const [useLlm, setUseLlm] = useState(false);
  const [inspectMedia, setInspectMedia] = useState(false);

  const [baseline, setBaseline] = useState<CaseAnalysisResponse | null>(null);
  const [job, setJob] = useState<OptimizeJobResponse | null>(null);
  const [loadingInit, setLoadingInit] = useState(true);
  const [loadingBaseline, setLoadingBaseline] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [jobError, setJobError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .requests({ limit: 500 })
      .then((list) => {
        if (cancelled) return;
        setRequests(list);
        if (list.length > 0) setSelectedCaseId(list[0].case_id);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load scored requests");
      })
      .finally(() => {
        if (!cancelled) setLoadingInit(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!selectedCaseId) return;
    let cancelled = false;
    setLoadingBaseline(true);
    setJob(null);
    setJobError(null);
    api
      .caseAnalysis(selectedCaseId)
      .then((res) => {
        if (!cancelled) setBaseline(res);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load request analysis");
      })
      .finally(() => {
        if (!cancelled) setLoadingBaseline(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedCaseId]);

  useEffect(() => {
    if (!job || (job.status !== "queued" && job.status !== "running")) return;
    const timer = setInterval(() => {
      api
        .getJob(job.job_id)
        .then((next) => setJob(next))
        .catch((err) => {
          setJobError(err instanceof Error ? err.message : "Failed polling job");
          clearInterval(timer);
        });
    }, 1000);
    return () => clearInterval(timer);
  }, [job]);

  const filteredRequests = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return requests;
    return requests.filter(
      (r) =>
        r.case_id.toLowerCase().includes(q) ||
        r.campaign_id.toLowerCase().includes(q) ||
        r.brand.toLowerCase().includes(q) ||
        r.objective.toLowerCase().includes(q)
    );
  }, [requests, search]);

  const selectedRequest = useMemo(
    () => requests.find((r) => r.case_id === selectedCaseId) || null,
    [requests, selectedCaseId]
  );

  async function handleRunOptimization() {
    if (!selectedCaseId) return;
    setJobError(null);
    try {
      const started = await api.startOptimize({
        case_id: selectedCaseId,
        use_llm: useLlm,
        inspect_media: inspectMedia,
      });
      setJob(started);
    } catch (err) {
      setJobError(err instanceof Error ? err.message : "Failed to start optimization job");
    }
  }

  const activeResult = job?.status === "completed" ? job.result : null;
  const activeAllocations = activeResult
    ? activeResult.allocations
    : baseline?.saved_output?.allocations || [];
  const activeUnallocated = activeResult
    ? activeResult.unallocated_budget_usd
    : baseline?.saved_output?.unallocated_budget_usd ?? null;
  const activeBudget = selectedRequest?.budget_usd ?? 0;
  const activeAllocated = activeUnallocated !== null ? Math.max(0, activeBudget - activeUnallocated) : null;
  const activeRationale = activeResult
    ? activeResult.rationale
    : baseline?.saved_output?.rationale || "";
  const activeEvidence = activeResult
    ? activeResult.evidence_refs
    : baseline?.saved_output?.evidence_refs || [];

  const chartData = useMemo(() => {
    const rows = activeAllocations.map((a) => ({
      name: `${a.ad_variant_id} (${a.scope.scope_id})`,
      usd: a.allocation_usd,
    }));
    if (activeUnallocated !== null && activeUnallocated > 0) {
      rows.push({ name: "Unallocated Budget", usd: activeUnallocated });
    }
    return rows;
  }, [activeAllocations, activeUnallocated]);

  if (loadingInit) {
    return <LoadingPanel message="Loading scored marketing requests..." />;
  }

  if (error) {
    return <ErrorBanner message={error} />;
  }

  const isRunning = job?.status === "queued" || job?.status === "running";

  return (
    <div className="space-y-6">
      <PageHeader
        title="Budget Optimizer"
        subtitle="Execute the deterministic Python optimization pipeline against any scored marketing request."
        action={
          job?.csv_download_url ? (
            <a
              href={job.csv_download_url}
              download={`optimize_${job.case_id}.csv`}
              className="inline-flex items-center rounded-md border border-blue-600 bg-blue-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-blue-700"
            >
              Download Job 8-Col CSV
            </a>
          ) : null
        }
      />

      {/* Selection & Run Panel */}
      <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 lg:items-end">
          <div className="lg:col-span-3">
            <label className="mb-1 block text-xs font-medium text-slate-600" htmlFor="opt-search">
              Filter Requests ({filteredRequests.length} / {requests.length})
            </label>
            <input
              id="opt-search"
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search case, campaign, brand..."
              className="w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none"
            />
          </div>

          <div className="lg:col-span-5">
            <label className="mb-1 block text-xs font-medium text-slate-600" htmlFor="opt-case-select">
              Target Marketing Request
            </label>
            <select
              id="opt-case-select"
              value={selectedCaseId}
              onChange={(e) => setSelectedCaseId(e.target.value)}
              className="w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none"
            >
              {filteredRequests.map((r) => (
                <option key={r.case_id} value={r.case_id}>
                  {r.case_id} — {r.campaign_id} ({r.objective}, {fmtUsd(r.budget_usd)})
                </option>
              ))}
            </select>
          </div>

          <div className="flex flex-wrap items-center gap-4 lg:col-span-4 lg:justify-end">
            <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
              <input
                type="checkbox"
                checked={useLlm}
                onChange={(e) => setUseLlm(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-blue-600"
              />
              Use Live Gemini LLM
            </label>
            <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
              <input
                type="checkbox"
                checked={inspectMedia}
                onChange={(e) => setInspectMedia(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-blue-600"
              />
              Inspect Media
            </label>
            <button
              type="button"
              onClick={handleRunOptimization}
              disabled={!selectedCaseId || isRunning}
              className="rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {isRunning ? "Running Pipeline..." : "Run Optimization"}
            </button>
          </div>
        </div>

        {selectedRequest ? (
          <div className="mt-4 rounded-md border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700">
            <div className="flex flex-wrap gap-x-6 gap-y-1">
              <span>
                <strong>Campaign:</strong> {selectedRequest.campaign_id} ({selectedRequest.brand})
              </span>
              <span>
                <strong>Objective:</strong> {selectedRequest.objective} ({selectedRequest.success_event})
              </span>
              <span>
                <strong>Secondary Constraint:</strong> {selectedRequest.secondary_metric}{" "}
                {selectedRequest.secondary_operator} {selectedRequest.secondary_limit_pct}%
              </span>
              <span>
                <strong>as_of:</strong> {selectedRequest.as_of}
              </span>
              <span>
                <strong>Deadline:</strong> {selectedRequest.decision_deadline}
              </span>
            </div>
            <p className="mt-2 text-slate-800">{selectedRequest.question}</p>
          </div>
        ) : null}

        {jobError ? (
          <div className="mt-4">
            <ErrorBanner message={jobError} />
          </div>
        ) : null}

        {job?.status === "failed" && job.error ? (
          <div className="mt-4">
            <ErrorBanner message={`Optimization job failed: ${job.error}`} />
          </div>
        ) : null}
      </section>

      {loadingBaseline ? (
        <LoadingPanel message="Loading deterministic analytics and baseline allocation..." />
      ) : (
        <>
          {/* Source Mode Indicator: Saved Baseline vs Live Run */}
          <div
            className={`rounded-lg border px-4 py-3 text-xs ${
              activeResult
                ? "border-emerald-200 bg-emerald-50 text-emerald-950"
                : "border-slate-200 bg-slate-50 text-slate-800"
            }`}
          >
            {activeResult ? (
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="inline-block rounded bg-emerald-600 px-2 py-0.5 text-[11px] font-semibold uppercase text-white">
                    New Live Optimization Result
                  </span>{" "}
                  Job <strong className="font-mono">{job?.job_id}</strong> · Mode:{" "}
                  <strong>{job?.use_llm ? "Live Gemini + Deterministic" : "Deterministic Offline (No LLM)"}</strong> ·{" "}
                  Algorithm: <strong>{activeResult.algorithm_used}</strong> ·{" "}
                  <strong>{activeResult.optimization_time_ms.toFixed(1)} ms</strong> · LLM Calls:{" "}
                  <strong>{activeResult.llm_calls}</strong> · Tokens:{" "}
                  <strong>{fmtNum(activeResult.llm_tokens)}</strong> · Cache:{" "}
                  <strong>
                    {activeResult.cache_hits}h / {activeResult.cache_misses}m
                  </strong>
                </div>
                {baseline?.saved_output ? (
                  <span className="font-mono text-[11px] text-emerald-900">
                    {JSON.stringify(activeResult.allocations) ===
                      JSON.stringify(baseline.saved_output.allocations) &&
                    activeResult.unallocated_budget_usd === baseline.saved_output.unallocated_budget_usd
                      ? "Matches saved output.csv allocation"
                      : "Differs from saved output.csv allocation"}
                  </span>
                ) : null}
              </div>
            ) : (
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="inline-block rounded bg-slate-700 px-2 py-0.5 text-[11px] font-semibold uppercase text-white">
                    Saved Baseline (root output.csv)
                  </span>{" "}
                  Displaying the persisted scored prediction from <code className="font-mono">output.csv</code>. Click{" "}
                  <strong>Run Optimization</strong> above to execute a fresh pipeline run.
                </div>
              </div>
            )}
          </div>

          {/* Status / KPI Cards */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard
              label="Request Budget"
              value={fmtUsd(activeBudget)}
              hint={activeResult ? `Live Run · Job ${job?.job_id}` : "Saved Baseline · output.csv"}
              accent="blue"
            />
            <StatCard
              label="Allocated Budget"
              value={fmtUsd(activeAllocated)}
              hint={`${activeAllocations.length} funded ad-scope line item(s)`}
              accent="emerald"
            />
            <StatCard
              label="Unallocated Budget"
              value={fmtUsd(activeUnallocated)}
              hint="Held back when constraints/caps disallow full spend"
              accent="amber"
            />
            <StatCard
              label="Constraint Validation"
              value={
                activeResult
                  ? activeResult.validation_valid
                    ? "PASS"
                    : "FAIL"
                  : baseline?.saved_output
                  ? "PASS (Saved)"
                  : "N/A"
              }
              hint={
                activeResult
                  ? `${activeResult.algorithm_used} · ${activeResult.optimization_time_ms.toFixed(1)} ms`
                  : "Run optimization to test live execution"
              }
              accent="slate"
            />
          </div>

          {/* Chart & Allocations Table */}
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
            <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs lg:col-span-5">
              <h2 className="text-base font-semibold text-slate-900">Allocation Breakdown</h2>
              <p className="mt-0.5 text-xs text-slate-500">
                {activeResult
                  ? `Live optimization allocation (${job?.job_id}) across eligible ads and unallocated remainder.`
                  : "Saved baseline allocation (output.csv) across eligible ads and unallocated remainder."}
              </p>
              <div className="mt-4 h-72 w-full">
                {chartData.length > 0 ? (
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={chartData} margin={{ top: 10, right: 16, left: 12, bottom: 12 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis
                        dataKey="name"
                        height={66}
                        angle={-25}
                        textAnchor="end"
                        interval={0}
                        tickMargin={6}
                        tick={{ fontSize: 11, fill: "#475569" }}
                      />
                      <YAxis
                        width={60}
                        tick={{ fontSize: 11, fill: "#475569" }}
                        tickFormatter={(v) => `$${Number(v)}`}
                      />
                      <Tooltip formatter={(value) => fmtUsd(Number(value))} />
                      <Bar dataKey="usd" name="Budget USD" fill="#2563eb" radius={[4, 4, 0, 0]} isAnimationActive={false} />
                    </BarChart>
                  </ResponsiveContainer>
                ) : (
                  <div className="flex h-full items-center justify-center text-xs text-slate-500">
                    No allocation data available.
                  </div>
                )}
              </div>
            </section>

            <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs lg:col-span-7">
              <h2 className="text-base font-semibold text-slate-900">Recommended Budget Allocations</h2>
              <p className="mt-0.5 text-xs text-slate-500">
                Exact per-ad, per-scope allocations validated against block rules and remaining capacity.
              </p>
              <div className="mt-4 overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
                  <thead>
                    <tr className="bg-slate-50 text-xs font-semibold uppercase text-slate-500">
                      <th className="px-3 py-2">Ad Variant</th>
                      <th className="px-3 py-2">Scope ID</th>
                      <th className="px-3 py-2 text-right">Allocation (USD)</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {activeAllocations.length === 0 ? (
                      <tr>
                        <td colSpan={3} className="px-3 py-4 text-center text-xs text-slate-500">
                          $0 allocated — entire request budget held unallocated due to eligibility/constraint rules.
                        </td>
                      </tr>
                    ) : (
                      activeAllocations.map((a, idx) => (
                        <tr key={`${a.ad_variant_id}-${a.scope.scope_id}-${idx}`}>
                          <td className="px-3 py-2 font-mono text-xs font-medium text-slate-900">
                            {a.ad_variant_id}
                          </td>
                          <td className="px-3 py-2 font-mono text-xs text-slate-700">{a.scope.scope_id}</td>
                          <td className="px-3 py-2 text-right font-mono text-xs font-semibold text-slate-900">
                            {fmtUsd(a.allocation_usd)}
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>

              <div className="mt-4 rounded-md border border-slate-200 bg-slate-50 p-3">
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">Decision Rationale</p>
                <p className="mt-1 text-xs leading-relaxed text-slate-800">{activeRationale || "N/A"}</p>
              </div>
            </section>
          </div>

          {/* Analytics & Constraint Validation */}
          {baseline ? (
            <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
              <h2 className="text-base font-semibold text-slate-900">
                Objective Metrics & Secondary Constraint Validation
              </h2>
              <p className="mt-0.5 text-xs text-slate-500">
                Deterministic ad-scope evaluation strictly bounded by the request&apos;s as_of evidence cutoff.
              </p>
              <div className="mt-4 overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                  <thead>
                    <tr className="bg-slate-50 font-semibold uppercase text-slate-500">
                      <th className="px-3 py-2">Ad</th>
                      <th className="px-3 py-2">Scope</th>
                      <th className="px-3 py-2 text-right">Spend</th>
                      <th className="px-3 py-2 text-right">Outcomes</th>
                      <th className="px-3 py-2">Primary Metric</th>
                      <th className="px-3 py-2">Secondary Constraint</th>
                      <th className="px-3 py-2">Funding Eligible</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {baseline.analytics.ad_scope_analytics.map((row) => (
                      <tr key={`${row.ad_id}-${row.scope_id}`}>
                        <td className="px-3 py-2 font-mono font-medium text-slate-900">{row.ad_id}</td>
                        <td className="px-3 py-2 font-mono text-slate-700">{row.scope_id}</td>
                        <td className="px-3 py-2 text-right tabular-nums">{fmtUsd(row.spend_usd)}</td>
                        <td className="px-3 py-2 text-right tabular-nums">
                          {row.qualifying_outcomes !== null ? fmtNum(row.qualifying_outcomes) : "N/A"}
                        </td>
                        <td className="px-3 py-2">
                          <span className="font-medium text-slate-900">{row.primary_metric.name}:</span>{" "}
                          {row.primary_metric.value !== null ? fmtNum(row.primary_metric.value) : "N/A"}{" "}
                          <span className="text-slate-500">({row.primary_metric.status})</span>
                        </td>
                        <td className="px-3 py-2">
                          <span
                            className={`inline-block rounded px-2 py-0.5 font-medium ${
                              row.secondary_constraint.status === "pass"
                                ? "bg-emerald-50 text-emerald-700"
                                : row.secondary_constraint.status === "fail"
                                ? "bg-red-50 text-red-700"
                                : "bg-amber-50 text-amber-800"
                            }`}
                          >
                            {row.secondary_constraint.status}
                          </span>{" "}
                          {row.secondary_constraint.value_pct !== null
                            ? `${row.secondary_constraint.value_pct.toFixed(2)}%`
                            : "missing"}
                        </td>
                        <td className="px-3 py-2">
                          {row.eligible_for_funding ? (
                            <span className="font-semibold text-emerald-700">Eligible</span>
                          ) : (
                            <span className="text-red-700" title={row.ineligibility_reasons.join("; ")}>
                              Excluded ({row.ineligibility_reasons[0] || "ineligible"})
                            </span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {activeEvidence.length > 0 ? (
                <div className="mt-4">
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                    Cited Evidence References ({activeEvidence.length})
                  </h3>
                  <ul className="mt-2 grid grid-cols-1 gap-2 md:grid-cols-2">
                    {activeEvidence.map((ev, idx) => (
                      <li
                        key={`${ev.source_id}-${idx}`}
                        className="rounded border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-700"
                      >
                        <span className="font-mono font-semibold text-slate-900">{ev.source_id}</span>: {ev.detail}
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </section>
          ) : null}
        </>
      )}
    </div>
  );
}


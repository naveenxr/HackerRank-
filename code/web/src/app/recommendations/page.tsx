"use client";

import React, { useEffect, useMemo, useState } from "react";
import { api, CaseAnalysisResponse, fmtUsd, RequestListItem } from "@/lib/api";
import { ErrorBanner, LoadingPanel, PageHeader, StatCard } from "@/components/UiStates";

export default function RecommendationsPage() {
  const [requests, setRequests] = useState<RequestListItem[]>([]);
  const [search, setSearch] = useState("");
  const [selectedCaseId, setSelectedCaseId] = useState("");
  const [analysis, setAnalysis] = useState<CaseAnalysisResponse | null>(null);
  const [loadingInit, setLoadingInit] = useState(true);
  const [loadingCase, setLoadingCase] = useState(false);
  const [error, setError] = useState<string | null>(null);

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
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load requests");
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
    setLoadingCase(true);
    api
      .caseAnalysis(selectedCaseId)
      .then((res) => {
        if (!cancelled) setAnalysis(res);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load recommendations");
      })
      .finally(() => {
        if (!cancelled) setLoadingCase(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedCaseId]);

  const filteredRequests = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return requests;
    return requests.filter(
      (r) =>
        r.case_id.toLowerCase().includes(q) ||
        r.campaign_id.toLowerCase().includes(q) ||
        r.brand.toLowerCase().includes(q)
    );
  }, [requests, search]);

  if (loadingInit) {
    return <LoadingPanel message="Loading cases for AI recommendation explorer..." />;
  }

  if (error) {
    return <ErrorBanner message={error} />;
  }

  const bundle = analysis?.recommendation_bundle;
  const confidenceScore = analysis?.confidence?.level ?? analysis?.confidence?.confidence ?? bundle?.confidence;

  return (
    <div className="space-y-6">
      <PageHeader
        title="AI Recommendations"
        subtitle="Inspect grounded creative edits, A/B comparisons, proposed experiments, and supporting evidence traces."
      />

      {/* Case Selector */}
      <section className="rounded-lg border border-slate-200 bg-white p-4 shadow-xs">
        <div className="grid grid-cols-1 gap-4 md:grid-cols-12">
          <div className="md:col-span-4">
            <label className="mb-1 block text-xs font-medium text-slate-600" htmlFor="rec-search">
              Search Case ({filteredRequests.length})
            </label>
            <input
              id="rec-search"
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="case_id, campaign_id, brand..."
              className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none"
            />
          </div>
          <div className="md:col-span-8">
            <label className="mb-1 block text-xs font-medium text-slate-600" htmlFor="rec-select">
              Select Marketing Request
            </label>
            <select
              id="rec-select"
              value={selectedCaseId}
              onChange={(e) => setSelectedCaseId(e.target.value)}
              className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none"
            >
              {filteredRequests.map((r) => (
                <option key={r.case_id} value={r.case_id}>
                  {r.case_id} — {r.campaign_id} ({r.brand}, {fmtUsd(r.budget_usd)})
                </option>
              ))}
            </select>
          </div>
        </div>
      </section>

      {loadingCase || !analysis || !bundle ? (
        <LoadingPanel message="Loading Python agent recommendation bundle and trace..." />
      ) : (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard
              label="Confidence Assessment"
              value={String(confidenceScore || bundle.confidence || "N/A")}
              hint={`Deterministic evidence grade`}
              accent="blue"
            />
            <StatCard
              label="Creative Recommendations"
              value={String(bundle.creative_recommendations.length)}
              hint="Grounded in ad copy & inspection"
              accent="emerald"
            />
            <StatCard
              label="Proposed Experiments"
              value={String(bundle.proposed_experiments.length)}
              hint="Single-variable follow-up tests"
              accent="amber"
            />
            <StatCard
              label="Cited Evidence Refs"
              value={String(bundle.evidence_refs.length)}
              hint={`as_of <= ${analysis.request.as_of}`}
              accent="slate"
            />
          </div>

          {/* Agent Reasoning & Saved Output Rationale */}
          <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-semibold text-slate-900">
                On-Demand Agent Bundle (Offline + Cached Media) — {analysis.brief_title}
              </h2>
              {analysis.trace ? (
                <span className="rounded-full bg-slate-100 px-2.5 py-1 font-mono text-xs text-slate-700">
                  Saved Trace ({String(analysis.trace.mode || "scored")})
                </span>
              ) : null}
            </div>
            <p className="mt-2 text-sm leading-relaxed text-slate-700">{bundle.reasoning}</p>

            {analysis.saved_output?.rationale ? (
              <div className="mt-4 rounded-md border border-blue-200 bg-blue-50 p-3 text-xs text-blue-950">
                <p className="font-semibold uppercase tracking-wider text-blue-800">
                  Saved Output Rationale (output.csv)
                </p>
                <p className="mt-1 leading-relaxed">{analysis.saved_output.rationale}</p>
              </div>
            ) : null}

            {bundle.uncertainty_notes.length > 0 ? (
              <div className="mt-4 rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
                <p className="font-semibold">Uncertainty & Evidence Notes</p>
                <ul className="mt-1 list-disc pl-4">
                  {bundle.uncertainty_notes.map((n, i) => (
                    <li key={i}>{n}</li>
                  ))}
                </ul>
              </div>
            ) : null}
          </section>

          {/* Creative Recommendations */}
          <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
            <h2 className="text-base font-semibold text-slate-900">Creative Recommendations</h2>
            <p className="mt-0.5 text-xs text-slate-500">
              Each proposed change links back to concrete ad elements and retrieved evidence.
            </p>
            {bundle.creative_recommendations.length === 0 ? (
              <p className="mt-3 text-xs text-slate-500">No creative recommendations generated for this case.</p>
            ) : (
              <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2">
                {bundle.creative_recommendations.map((rec, i) => (
                  <div key={i} className="rounded-md border border-slate-200 bg-slate-50 p-4 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-semibold text-slate-900">
                        {rec.ad_variant_id || "Campaign-level"} · {rec.element}
                      </span>
                      {rec.source_id ? (
                        <span className="rounded bg-white px-2 py-0.5 font-mono text-[11px] text-blue-700 border border-blue-200">
                          {rec.source_id}
                        </span>
                      ) : null}
                    </div>
                    <p className="mt-2 font-medium text-slate-900">{rec.proposed_change}</p>
                    <p className="mt-1 text-slate-600">{rec.reason}</p>
                    {rec.reference ? (
                      <p className="mt-1 text-[11px] text-slate-500">Reference: {rec.reference}</p>
                    ) : null}
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Proposed Experiments & Completed A/B Comparisons */}
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
              <h2 className="text-base font-semibold text-slate-900">Proposed Experiments</h2>
              {bundle.proposed_experiments.length === 0 ? (
                <p className="mt-3 text-xs text-slate-500">No new experiments proposed.</p>
              ) : (
                <div className="mt-3 space-y-3">
                  {bundle.proposed_experiments.map((exp, idx) => (
                    <div key={idx} className="rounded-md border border-slate-200 p-3 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-slate-900">Arms: {exp.arms.join(" vs ")}</span>
                        {exp.estimated_cost_usd !== null && exp.estimated_cost_usd !== undefined ? (
                          <span className="font-mono text-slate-700">
                            Est. Cost: {fmtUsd(exp.estimated_cost_usd)}
                          </span>
                        ) : null}
                      </div>
                      <p className="mt-1 text-slate-600">
                        <strong>Varied:</strong> {exp.varied.join(", ") || "N/A"} |{" "}
                        <strong>Held fixed:</strong> {exp.held_fixed.join(", ") || "N/A"}
                      </p>
                      <p className="mt-1 text-slate-700">
                        <strong>Decision Rule:</strong> {exp.decision_rule}
                      </p>
                      <p className="mt-1 text-slate-600">{exp.rationale}</p>
                    </div>
                  ))}
                </div>
              )}
            </section>

            <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
              <h2 className="text-base font-semibold text-slate-900">A/B Comparison & Causal Findings</h2>
              {bundle.comparison_analysis.causal_warnings.length > 0 ? (
                <div className="mt-3 rounded border border-amber-200 bg-amber-50 p-2.5 text-xs text-amber-900">
                  {bundle.comparison_analysis.causal_warnings.map((w, i) => (
                    <p key={i}>• {w}</p>
                  ))}
                </div>
              ) : null}
              {bundle.comparison_analysis.completed_comparisons.length === 0 ? (
                <p className="mt-3 text-xs text-slate-500">No completed A/B comparisons eligible before as_of.</p>
              ) : (
                <div className="mt-3 space-y-3">
                  {bundle.comparison_analysis.completed_comparisons.map((cmp) => (
                    <div key={cmp.comparison_id} className="rounded-md border border-slate-200 p-3 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-mono font-semibold text-slate-900">{cmp.comparison_id}</span>
                        <span
                          className={`rounded px-2 py-0.5 font-medium ${
                            cmp.causal_claim_valid && !cmp.inconclusive
                              ? "bg-emerald-50 text-emerald-700"
                              : "bg-slate-100 text-slate-700"
                          }`}
                        >
                          {cmp.inconclusive
                            ? "Inconclusive"
                            : cmp.causal_claim_valid
                            ? "Valid Comparison"
                            : "Non-causal / Confounded"}
                        </span>
                      </div>
                      <p className="mt-1 text-slate-600">Arms: {cmp.arms.join(" vs ")}</p>
                      <p className="mt-1 text-slate-800">{cmp.finding}</p>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </div>

          {/* Supporting Evidence Table */}
          <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
            <h2 className="text-base font-semibold text-slate-900">Supporting Evidence References</h2>
            <div className="mt-3 overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                <thead>
                  <tr className="bg-slate-50 font-semibold uppercase text-slate-500">
                    <th className="px-3 py-2">Source ID</th>
                    <th className="px-3 py-2">Provenance</th>
                    <th className="px-3 py-2">Detail</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {bundle.evidence_refs.map((ev, i) => (
                    <tr key={`${ev.source_id}-${i}`}>
                      <td className="px-3 py-2 font-mono font-medium text-slate-900">{ev.source_id}</td>
                      <td className="px-3 py-2 font-mono text-slate-600">
                        {analysis.evidence_provenance[ev.source_id] || "retrieved_record"}
                      </td>
                      <td className="px-3 py-2 text-slate-700">{ev.detail}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}


"use client";

import React, { useEffect, useState } from "react";
import {
  api,
  CampaignDetailResponse,
  CampaignSummary,
  CaseAnalysisResponse,
  fmtNum,
  fmtUsd,
} from "@/lib/api";
import { ErrorBanner, LoadingPanel, PageHeader } from "@/components/UiStates";

export default function CampaignsPage() {
  const [campaigns, setCampaigns] = useState<CampaignSummary[]>([]);
  const [selectedCampaignId, setSelectedCampaignId] = useState<string>("");
  const [detail, setDetail] = useState<CampaignDetailResponse | null>(null);
  const [selectedCaseId, setSelectedCaseId] = useState<string>("");
  const [caseAnalysis, setCaseAnalysis] = useState<CaseAnalysisResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingCase, setLoadingCase] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .campaigns()
      .then((list) => {
        setCampaigns(list);
        if (list.length > 0) setSelectedCampaignId(list[0].campaign_id);
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (!selectedCampaignId) return;
    setDetail(null);
    setCaseAnalysis(null);
    api
      .campaignDetail(selectedCampaignId)
      .then((d) => {
        setDetail(d);
        if (d.requests.length > 0) setSelectedCaseId(d.requests[0].case_id);
      })
      .catch((e: Error) => setError(e.message));
  }, [selectedCampaignId]);

  useEffect(() => {
    if (!selectedCaseId) return;
    setLoadingCase(true);
    api
      .caseAnalysis(selectedCaseId)
      .then(setCaseAnalysis)
      .catch((e: Error) => setError(e.message))
      .finally(() => setLoadingCase(false));
  }, [selectedCaseId]);

  if (error) return <ErrorBanner message={error} />;
  if (loading) return <LoadingPanel message="Loading 30 client campaigns..." />;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Campaign Analysis"
        subtitle="Inspect campaign briefs, scored requests, primary objectives, secondary constraints, and provenance."
      />

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Left: Campaign list */}
        <div className="rounded-lg border border-slate-200 bg-white lg:col-span-4">
          <div className="border-b border-slate-200 px-4 py-3">
            <h2 className="text-sm font-semibold text-slate-900">
              Campaigns ({campaigns.length})
            </h2>
          </div>
          <div className="max-h-[720px] divide-y divide-slate-100 overflow-y-auto">
            {campaigns.map((c) => {
              const active = c.campaign_id === selectedCampaignId;
              return (
                <button
                  key={c.campaign_id}
                  type="button"
                  onClick={() => setSelectedCampaignId(c.campaign_id)}
                  className={`w-full px-4 py-3 text-left transition-colors ${
                    active ? "bg-blue-50 border-l-4 border-l-blue-600" : "hover:bg-slate-50"
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="text-sm font-semibold text-slate-900">{c.brand}</span>
                    <span className="font-mono text-xs text-slate-500">{c.campaign_id}</span>
                  </div>
                  <p className="mt-1 line-clamp-1 text-xs text-slate-600">{c.title}</p>
                  <div className="mt-2 flex items-center justify-between text-xs text-slate-500">
                    <span>{c.requests_count} requests</span>
                    <span className="tabular-nums font-medium text-slate-700">
                      {fmtUsd(c.allocated_budget_usd)} alloc
                    </span>
                  </div>
                </button>
              );
            })}
          </div>
        </div>

        {/* Right: Campaign & case details */}
        <div className="space-y-6 lg:col-span-8">
          {!detail ? (
            <LoadingPanel message="Loading campaign brief and requests..." />
          ) : (
            <>
              <div className="rounded-lg border border-slate-200 bg-white p-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <span className="font-mono text-xs font-medium text-blue-600">
                      {detail.campaign.campaign_id}
                    </span>
                    <h2 className="mt-1 text-lg font-semibold text-slate-900">
                      {detail.campaign.title}
                    </h2>
                  </div>
                  <div className="flex gap-4 text-xs">
                    <div>
                      <span className="text-slate-500">Brief Total Budget</span>
                      <p className="font-semibold tabular-nums text-slate-900">
                        {fmtUsd(detail.campaign.total_budget_usd)}
                      </p>
                    </div>
                    <div>
                      <span className="text-slate-500">Ads / Peers</span>
                      <p className="font-semibold tabular-nums text-slate-900">
                        {detail.campaign.ads_count} / {detail.campaign.peer_ads_count}
                      </p>
                    </div>
                  </div>
                </div>
                <p className="mt-3 text-sm text-slate-700">{detail.campaign.summary}</p>
                <div className="mt-4 grid grid-cols-1 gap-3 border-t border-slate-100 pt-3 text-xs md:grid-cols-2">
                  <div>
                    <span className="font-semibold text-slate-800">Primary Metric:</span>{" "}
                    <span className="text-slate-600">{detail.primary_metric_desc}</span>
                  </div>
                  <div>
                    <span className="font-semibold text-slate-800">Qualifying Outcome:</span>{" "}
                    <span className="text-slate-600">{detail.qualifying_outcome_desc}</span>
                  </div>
                </div>
              </div>

              {/* Request Selector */}
              <div className="rounded-lg border border-slate-200 bg-white p-5">
                <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                  <h3 className="text-sm font-semibold text-slate-900">
                    Scored Requests ({detail.requests.length})
                  </h3>
                  <select
                    value={selectedCaseId}
                    onChange={(e) => setSelectedCaseId(e.target.value)}
                    className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-800 focus:border-blue-600 focus:outline-none"
                  >
                    {detail.requests.map((r) => (
                      <option key={r.case_id} value={r.case_id}>
                        {r.case_id} — {r.objective} · {fmtUsd(r.budget_usd)} (as_of {r.as_of})
                      </option>
                    ))}
                  </select>
                </div>

                {loadingCase || !caseAnalysis ? (
                  <div className="mt-4">
                    <LoadingPanel message="Running retrieval & analytics check..." />
                  </div>
                ) : (
                  <div className="mt-4 space-y-5">
                    <div className="rounded-md bg-slate-50 p-3 text-xs text-slate-700">
                      <p className="font-medium text-slate-900">{caseAnalysis.request.question}</p>
                      <div className="mt-2 flex flex-wrap gap-4 text-slate-600">
                        <span>
                          <strong>as_of:</strong> {caseAnalysis.request.as_of}
                        </span>
                        <span>
                          <strong>Objective:</strong> {caseAnalysis.request.objective}
                        </span>
                        <span>
                          <strong>Secondary Limit:</strong> {caseAnalysis.request.secondary_metric}{" "}
                          {caseAnalysis.request.secondary_operator}{" "}
                          {caseAnalysis.request.secondary_limit_pct}%
                        </span>
                        <span>
                          <strong>Budget:</strong> {fmtUsd(caseAnalysis.request.budget_usd)}
                        </span>
                      </div>
                    </div>

                    {/* Performance Metrics Table */}
                    <div className="overflow-x-auto">
                      <table className="w-full border-collapse text-left text-xs">
                        <thead>
                          <tr className="border-b border-slate-200 bg-slate-50 text-slate-600">
                            <th className="px-3 py-2 font-medium">Ad / Scope</th>
                            <th className="px-3 py-2 font-medium">Eligible</th>
                            <th className="px-3 py-2 font-medium">Hist. Spend</th>
                            <th className="px-3 py-2 font-medium">Outcomes</th>
                            <th className="px-3 py-2 font-medium">Primary</th>
                            <th className="px-3 py-2 font-medium">Secondary</th>
                            <th className="px-3 py-2 font-medium">Fundable</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100">
                          {caseAnalysis.analytics.ad_scope_analytics.map((row) => (
                            <tr key={`${row.scope_id}-${row.ad_id}`} className="hover:bg-slate-50">
                              <td className="px-3 py-2 font-mono text-slate-800">
                                {row.ad_id} / {row.scope_id}
                              </td>
                              <td className="px-3 py-2">
                                {row.scope_eligible ? (
                                  <span className="text-emerald-700">Yes</span>
                                ) : (
                                  <span className="text-slate-400">No</span>
                                )}
                              </td>
                              <td className="px-3 py-2 tabular-nums">{fmtUsd(row.spend_usd)}</td>
                              <td className="px-3 py-2 tabular-nums">
                                {fmtNum(row.qualifying_outcomes)}
                              </td>
                              <td className="px-3 py-2 tabular-nums">
                                {row.primary_metric.value !== null
                                  ? `${row.primary_metric.value} ${row.primary_metric.unit}`
                                  : row.primary_metric.status}
                              </td>
                              <td className="px-3 py-2 tabular-nums">
                                <span
                                  className={
                                    row.secondary_constraint.meets_limit === true
                                      ? "text-emerald-700"
                                      : row.secondary_constraint.meets_limit === false
                                      ? "text-red-700"
                                      : "text-amber-700"
                                  }
                                >
                                  {row.secondary_constraint.value_pct !== null
                                    ? `${row.secondary_constraint.value_pct}%`
                                    : row.secondary_constraint.status}
                                </span>
                              </td>
                              <td className="px-3 py-2">
                                <span
                                  className={`rounded px-2 py-0.5 text-[11px] font-medium ${
                                    row.eligible_for_funding
                                      ? "bg-emerald-100 text-emerald-800"
                                      : "bg-slate-100 text-slate-600"
                                  }`}
                                >
                                  {row.eligible_for_funding ? "Eligible" : "Blocked"}
                                </span>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>

                    {/* Evidence Sources */}
                    <div>
                      <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                        Verified Evidence Sources ({Object.keys(caseAnalysis.evidence_provenance).length})
                      </h4>
                      <div className="mt-2 max-h-48 space-y-1 overflow-y-auto rounded border border-slate-200 p-3 text-xs">
                        {Object.entries(caseAnalysis.evidence_provenance).map(([sid, detailTxt]) => (
                          <div key={sid} className="flex gap-2">
                            <span className="shrink-0 font-mono font-medium text-blue-700">
                              {sid}
                            </span>
                            <span className="text-slate-600">{detailTxt}</span>
                          </div>
                        ))}
                      </div>
                    </div>
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}


"use client";

import React, { useEffect, useMemo, useState } from "react";
import { api, CampaignSummary, CreativeAssetSummary } from "@/lib/api";
import { ErrorBanner, LoadingPanel, PageHeader } from "@/components/UiStates";

interface CreativeDetailPayload {
  creative: CreativeAssetSummary;
  ab_comparisons: Array<Record<string, unknown>>;
  video_segments: Array<Record<string, unknown>>;
}

export default function CreativesPage() {
  const [campaigns, setCampaigns] = useState<CampaignSummary[]>([]);
  const [creatives, setCreatives] = useState<CreativeAssetSummary[]>([]);
  const [campaignFilter, setCampaignFilter] = useState<string>("");
  const [mediaFilter, setMediaFilter] = useState<string>("all");
  const [search, setSearch] = useState("");
  const [selectedAdId, setSelectedAdId] = useState<string>("");
  const [detail, setDetail] = useState<CreativeDetailPayload | null>(null);

  const [loading, setLoading] = useState(true);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([api.campaigns(), api.creatives()])
      .then(([camps, ads]) => {
        if (cancelled) return;
        setCampaigns(camps);
        setCreatives(ads);
        if (ads.length > 0) setSelectedAdId(ads[0].ad_id);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load creatives");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!selectedAdId) return;
    let cancelled = false;
    setLoadingDetail(true);
    api
      .creativeDetail(selectedAdId)
      .then((res) => {
        if (!cancelled) setDetail(res);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load creative details");
      })
      .finally(() => {
        if (!cancelled) setLoadingDetail(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedAdId]);

  const filteredCreatives = useMemo(() => {
    const q = search.trim().toLowerCase();
    return creatives.filter((ad) => {
      if (campaignFilter && ad.campaign_id !== campaignFilter) return false;
      if (mediaFilter !== "all" && ad.media_type.toLowerCase() !== mediaFilter) return false;
      if (q) {
        const hay = `${ad.ad_id} ${ad.campaign_id} ${ad.brand} ${ad.ad_copy || ""} ${ad.cta || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [creatives, campaignFilter, mediaFilter, search]);

  if (loading) {
    return <LoadingPanel message="Loading campaign creative assets from ads.sqlite..." />;
  }

  if (error) {
    return <ErrorBanner message={error} />;
  }

  const activeCreative = detail?.creative;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Creative Analysis"
        subtitle="Inspect supplied image/video advertisement assets, extracted video segments, and A/B test comparisons."
      />

      {/* Filters */}
      <section className="rounded-lg border border-slate-200 bg-white p-4 shadow-xs">
        <div className="grid grid-cols-1 gap-4 md:grid-cols-12">
          <div className="md:col-span-4">
            <label className="mb-1 block text-xs font-medium text-slate-600" htmlFor="cr-campaign">
              Campaign
            </label>
            <select
              id="cr-campaign"
              value={campaignFilter}
              onChange={(e) => setCampaignFilter(e.target.value)}
              className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none"
            >
              <option value="">All Campaigns ({campaigns.length})</option>
              {campaigns.map((c) => (
                <option key={c.campaign_id} value={c.campaign_id}>
                  {c.campaign_id} — {c.brand}
                </option>
              ))}
            </select>
          </div>
          <div className="md:col-span-3">
            <label className="mb-1 block text-xs font-medium text-slate-600" htmlFor="cr-type">
              Media Type
            </label>
            <select
              id="cr-type"
              value={mediaFilter}
              onChange={(e) => setMediaFilter(e.target.value)}
              className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none"
            >
              <option value="all">All Types</option>
              <option value="image">Image</option>
              <option value="video">Video</option>
              <option value="text">Text / None</option>
            </select>
          </div>
          <div className="md:col-span-5">
            <label className="mb-1 block text-xs font-medium text-slate-600" htmlFor="cr-search">
              Search Ads ({filteredCreatives.length} shown)
            </label>
            <input
              id="cr-search"
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search ad_id, headline, CTA..."
              className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none"
            />
          </div>
        </div>
      </section>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Ad Selector List */}
        <aside className="rounded-lg border border-slate-200 bg-white shadow-xs lg:col-span-4">
          <div className="border-b border-slate-200 px-4 py-3">
            <h2 className="text-sm font-semibold text-slate-900">Advertisement Assets</h2>
          </div>
          <ul className="max-h-[680px] divide-y divide-slate-100 overflow-y-auto">
            {filteredCreatives.slice(0, 120).map((ad) => {
              const selected = ad.ad_id === selectedAdId;
              return (
                <li key={ad.ad_id}>
                  <button
                    type="button"
                    onClick={() => setSelectedAdId(ad.ad_id)}
                    className={`w-full px-4 py-3 text-left transition-colors ${
                      selected ? "bg-blue-50 border-l-4 border-l-blue-600" : "hover:bg-slate-50"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-xs font-semibold text-slate-900">{ad.ad_id}</span>
                      <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium uppercase text-slate-700">
                        {ad.media_type}
                      </span>
                    </div>
                    <p className="mt-1 text-xs text-slate-600">
                      {ad.campaign_id} · {ad.brand} · <span className="text-slate-500">{ad.ad_source}</span>
                    </p>
                    {ad.ad_copy ? (
                      <p className="mt-1 line-clamp-2 text-xs text-slate-700">{ad.ad_copy}</p>
                    ) : null}
                  </button>
                </li>
              );
            })}
          </ul>
        </aside>

        {/* Detailed Asset & Inspection Pane */}
        <section className="space-y-6 lg:col-span-8">
          {loadingDetail || !activeCreative ? (
            <LoadingPanel message="Inspecting creative media, video segments, and A/B comparisons..." />
          ) : (
            <>
              <div className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-lg font-semibold text-slate-900">
                      {activeCreative.ad_id} — {activeCreative.brand}
                    </h2>
                    <p className="text-xs text-slate-500">
                      Campaign {activeCreative.campaign_id} · Source: {activeCreative.ad_source} · Type:{" "}
                      {activeCreative.media_type}
                    </p>
                  </div>
                  <span className="rounded-full bg-slate-100 px-3 py-1 text-xs font-medium text-slate-700">
                    {activeCreative.inspected_with_llm ? "Gemini Inspected" : "Deterministic Inspection"}
                  </span>
                </div>

                {activeCreative.ad_copy || activeCreative.cta ? (
                  <div className="mt-4 rounded-md border border-slate-200 bg-slate-50 p-3 text-xs">
                    {activeCreative.ad_copy ? (
                      <p className="text-slate-800">
                        <strong>Ad Copy:</strong> {activeCreative.ad_copy}
                      </p>
                    ) : null}
                    {activeCreative.cta ? (
                      <p className="mt-1 text-slate-700">
                        <strong>CTA:</strong> {activeCreative.cta}
                      </p>
                    ) : null}
                  </div>
                ) : null}

                {/* Media Gallery */}
                {activeCreative.media_urls.length > 0 ? (
                  <div className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-2">
                    {activeCreative.media_urls.map((url, idx) =>
                      url.toLowerCase().endsWith(".mp4") ? (
                        <div key={idx} className="overflow-hidden rounded-md border border-slate-200 bg-black">
                          <video src={url} controls className="max-h-72 w-full object-contain" />
                        </div>
                      ) : (
                        <div key={idx} className="overflow-hidden rounded-md border border-slate-200 bg-slate-50 p-2">
                          <img
                            src={url}
                            alt={`${activeCreative.ad_id} creative ${idx + 1}`}
                            className="max-h-72 w-full rounded object-contain"
                          />
                        </div>
                      )
                    )}
                  </div>
                ) : (
                  <p className="mt-4 text-xs text-slate-500">No external image or video file attached to this ad.</p>
                )}
              </div>

              {/* Image Inspections */}
              {activeCreative.image_inspections.length > 0 ? (
                <div className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
                  <h3 className="text-base font-semibold text-slate-900">Image Inspection Results</h3>
                  <div className="mt-3 space-y-4">
                    {activeCreative.image_inspections.map((ins, i) => (
                      <div key={i} className="rounded-md border border-slate-200 bg-slate-50 p-4 text-xs">
                        <p className="font-mono text-slate-700">
                          {ins.image_format} · {ins.width}×{ins.height}px · {ins.media_path}
                        </p>
                        <p className="mt-2 text-slate-800">
                          <strong>Visual Hierarchy:</strong> {ins.visual_hierarchy}
                        </p>
                        {ins.cta_detected ? (
                          <p className="mt-1 text-slate-700">
                            <strong>Detected CTA:</strong> {ins.cta_detected}
                          </p>
                        ) : null}
                        {ins.visual_elements.length > 0 ? (
                          <p className="mt-1 text-slate-700">
                            <strong>Visual Elements:</strong> {ins.visual_elements.join(", ")}
                          </p>
                        ) : null}
                        {ins.potential_improvements.length > 0 ? (
                          <ul className="mt-2 list-disc pl-4 text-slate-700">
                            {ins.potential_improvements.map((imp, k) => (
                              <li key={k}>{imp}</li>
                            ))}
                          </ul>
                        ) : null}
                        <p className="mt-2 text-[11px] text-slate-500">{ins.inspection_note}</p>
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}

              {/* Video Inspections & Segment Metrics */}
              {activeCreative.video_inspections.length > 0 ? (
                <div className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
                  <h3 className="text-base font-semibold text-slate-900">Video Inspection & Keyframes</h3>
                  <div className="mt-3 space-y-4">
                    {activeCreative.video_inspections.map((v, i) => (
                      <div key={i} className="rounded-md border border-slate-200 bg-slate-50 p-4 text-xs space-y-2">
                        <p className="font-mono text-slate-700">
                          Duration: {v.duration_sec !== null ? `${v.duration_sec}s` : "unknown"} · {v.media_path}
                        </p>
                        <p>
                          <strong>Opening:</strong> {v.opening_observation}
                        </p>
                        <p>
                          <strong>Middle:</strong> {v.middle_observation}
                        </p>
                        <p>
                          <strong>CTA Segment:</strong> {v.cta_segment_observation}
                        </p>
                        <p>
                          <strong>Engagement Pattern:</strong> {v.segment_engagement_comparison}
                        </p>
                        {v.extracted_frames.length > 0 ? (
                          <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
                            {v.extracted_frames.map((fr, k) =>
                              fr.frame_url ? (
                                <div key={k} className="rounded border border-slate-200 bg-white p-1.5">
                                  <img
                                    src={fr.frame_url}
                                    alt={`Frame ${fr.timestamp_label}`}
                                    className="h-24 w-full rounded object-cover"
                                  />
                                  <p className="mt-1 text-center font-mono text-[11px] text-slate-600">
                                    {fr.timestamp_label}
                                  </p>
                                </div>
                              ) : null
                            )}
                          </div>
                        ) : null}
                        {v.recommended_edits.length > 0 ? (
                          <ul className="list-disc pl-4 text-slate-700">
                            {v.recommended_edits.map((ed, k) => (
                              <li key={k}>{ed}</li>
                            ))}
                          </ul>
                        ) : null}
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}

              {detail && detail.video_segments.length > 0 ? (
                <div className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
                  <h3 className="text-base font-semibold text-slate-900">
                    Video Segment Metrics ({detail.video_segments.length})
                  </h3>
                  <div className="mt-3 overflow-x-auto">
                    <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                      <thead>
                        <tr className="bg-slate-50 font-semibold uppercase text-slate-500">
                          {Object.keys(detail.video_segments[0]).map((col) => (
                            <th key={col} className="px-3 py-2">
                              {col}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {detail.video_segments.map((row, idx) => (
                          <tr key={idx}>
                            {Object.keys(detail.video_segments[0]).map((col) => (
                              <td key={col} className="px-3 py-2 font-mono text-slate-700">
                                {String(row[col] ?? "")}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ) : null}

              {/* A/B Comparisons */}
              <div className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
                <h3 className="text-base font-semibold text-slate-900">
                  A/B Comparisons Involving {activeCreative.ad_id}
                </h3>
                {!detail || detail.ab_comparisons.length === 0 ? (
                  <p className="mt-2 text-xs text-slate-500">
                    No recorded A/B comparison pairs reference this advertisement.
                  </p>
                ) : (
                  <div className="mt-3 overflow-x-auto">
                    <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                      <thead>
                        <tr className="bg-slate-50 font-semibold uppercase text-slate-500">
                          {Object.keys(detail.ab_comparisons[0]).map((col) => (
                            <th key={col} className="px-3 py-2">
                              {col}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {detail.ab_comparisons.map((row, idx) => (
                          <tr key={idx}>
                            {Object.keys(detail.ab_comparisons[0]).map((col) => (
                              <td key={col} className="px-3 py-2 text-slate-700">
                                {String(row[col] ?? "")}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}


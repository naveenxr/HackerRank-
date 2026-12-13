export interface HealthResponse {
  status: string;
  gemini_api_configured: boolean;
  gemini_model: string;
  scored_requests_count: number;
  output_csv_ready: boolean;
  output_csv_rows: number;
}

export interface UnsupportedMetricNote {
  metric: string;
  status: "unavailable_in_dataset";
  reason: string;
}

export interface CampaignChartPoint {
  campaign_id: string;
  brand: string;
  title: string;
  requests_count: number;
  total_request_budget_usd: number;
  allocated_budget_usd: number;
  unallocated_budget_usd: number;
  historical_spend_usd: number;
  confirmed_outcomes: number;
  avg_cpo_usd: number | null;
}

export interface ObjectiveBreakdownItem {
  objective: string;
  cases_count: number;
  budget_usd: number;
  allocated_usd: number;
  unallocated_usd: number;
}

export interface OverviewResponse {
  total_campaigns: number;
  total_scored_requests: number;
  total_request_budget_usd: number;
  total_allocated_budget_usd: number;
  total_unallocated_budget_usd: number;
  total_historical_spend_usd: number;
  total_confirmed_outcomes: number;
  avg_cost_per_outcome_usd: number | null;
  net_value_cases_count: number;
  total_net_value_usd: number | null;
  unsupported_metrics: UnsupportedMetricNote[];
  by_campaign: CampaignChartPoint[];
  by_objective: ObjectiveBreakdownItem[];
}

export interface CampaignSummary {
  campaign_id: string;
  brand: string;
  title: string;
  summary: string;
  total_budget_usd: number | null;
  testing_allowance_usd: number | null;
  decision_deadline_desc: string;
  ads_count: number;
  peer_ads_count: number;
  requests_count: number;
  allocated_budget_usd: number;
  unallocated_budget_usd: number;
}

export interface CreativeAssetSummary {
  ad_id: string;
  campaign_id: string;
  brand: string;
  ad_source: string;
  media_type: string;
  ad_copy: string | null;
  cta: string | null;
  media_urls: string[];
  inspected_with_llm: boolean;
  image_inspections: Array<{
    ad_id: string;
    media_path: string;
    media_url?: string;
    width: number;
    height: number;
    image_format: string;
    visual_elements: string[];
    readable_text: string[];
    cta_detected: string | null;
    visual_hierarchy: string;
    potential_improvements: string[];
    inspected_with_llm: boolean;
    inspection_note: string;
  }>;
  video_inspections: Array<{
    ad_id: string;
    media_path: string;
    media_url?: string;
    duration_sec: number | null;
    extracted_frames: Array<{
      timestamp_sec: number;
      timestamp_label: string;
      segment_report_id: string | null;
      frame_path: string;
      frame_url?: string;
    }>;
    opening_observation: string;
    middle_observation: string;
    cta_segment_observation: string;
    segment_engagement_comparison: string;
    recommended_edits: string[];
    inspected_with_llm: boolean;
    inspection_note: string;
  }>;
}

export interface RequestListItem {
  case_id: string;
  campaign_id: string;
  brand: string;
  as_of: string;
  decision_deadline: string;
  budget_usd: number;
  objective: string;
  success_event: string;
  secondary_metric: string;
  secondary_operator: string;
  secondary_limit_pct: number;
  question: string;
  allocated_usd: number;
  unallocated_usd: number;
}

export interface CampaignDetailResponse {
  campaign: CampaignSummary;
  brief_raw: string;
  primary_metric_desc: string;
  qualifying_outcome_desc: string;
  ads: CreativeAssetSummary[];
  requests: RequestListItem[];
}

export interface CaseAnalysisResponse {
  request: RequestListItem;
  brief_title: string;
  brief_summary: string;
  scopes: Array<Record<string, unknown>>;
  ad_limits: Array<Record<string, unknown>>;
  analytics: {
    ad_scope_analytics: Array<{
      ad_id: string;
      scope_id: string;
      scope_eligible: boolean;
      spend_usd: number;
      impressions: number;
      clicks: number;
      ctr_pct: number | null;
      cpc_usd: number | null;
      cpm_usd: number | null;
      qualifying_outcomes: number | null;
      primary_metric: {
        name: string;
        value: number | null;
        unit: string;
        status: string;
      };
      secondary_constraint: {
        metric_name: string;
        value_pct: number | null;
        status: string;
        operator: string;
        limit_pct: number;
        meets_limit: boolean | null;
        numerator: number | null;
        denominator: number | null;
        window_days: number | null;
        reason: string;
      };
      eligible_for_funding: boolean;
      ineligibility_reasons: string[];
      evidence_ids: string[];
    }>;
    ranked_eligible_candidates: Array<[string, string]>;
  };
  candidates: Array<Record<string, unknown>>;
  confidence: Record<string, unknown>;
  saved_output: {
    case_id: string;
    allocations: Array<{
      ad_variant_id: string;
      scope: { scope_id: string };
      allocation_usd: number;
    }>;
    unallocated_budget_usd: number;
    decision_metrics: Array<Record<string, unknown>>;
    creative_recommendations: Array<Record<string, unknown>>;
    comparisons: Array<Record<string, unknown>>;
    evidence_refs: Array<{ source_id: string; detail: string }>;
    rationale: string;
  } | null;
  recommendation_bundle: {
    confidence: string;
    uncertainty_notes: string[];
    reasoning: string;
    creative_recommendations: Array<{
      ad_variant_id: string | null;
      element: string;
      reference?: string | null;
      proposed_change: string;
      reason: string;
      source_id?: string | null;
    }>;
    proposed_experiments: Array<{
      arms: string[];
      varied: string[];
      held_fixed: string[];
      decision_rule: string;
      estimated_cost_usd?: number | null;
      rationale: string;
    }>;
    comparison_analysis: {
      completed_comparisons: Array<{
        comparison_id: string;
        arms: string[];
        varied: string[];
        held_fixed: string[];
        finding: string;
        causal_claim_valid: boolean;
        inconclusive: boolean;
      }>;
      causal_warnings: string[];
    };
    evidence_refs: Array<{ source_id: string; detail: string }>;
  };
  evidence_provenance: Record<string, string>;
  trace: Record<string, unknown> | null;
}

export interface OptimizeJobResponse {
  job_id: string;
  case_id: string;
  status: "queued" | "running" | "completed" | "failed";
  use_llm: boolean;
  inspect_media: boolean;
  created_at: string;
  completed_at: string | null;
  error: string | null;
  result: {
    case_id: string;
    algorithm_used: string;
    allocations: Array<{
      ad_variant_id: string;
      scope: { scope_id: string };
      allocation_usd: number;
    }>;
    unallocated_budget_usd: number;
    decision_metrics: Array<Record<string, unknown>>;
    creative_recommendations: Array<Record<string, unknown>>;
    comparisons: Array<Record<string, unknown>>;
    evidence_refs: Array<{ source_id: string; detail: string }>;
    rationale: string;
    validation_valid: boolean;
    optimization_time_ms: number;
    llm_calls: number;
    llm_tokens: number;
    cache_hits: number;
    cache_misses: number;
  } | null;
  csv_download_url: string | null;
}

export interface ReportsSummaryResponse {
  output_csv_exists: boolean;
  output_csv_rows: number;
  evaluation_summary: Record<string, unknown>;
  usage_summary: {
    exists: boolean;
    models: Array<{
      provider: string;
      model: string;
      calls: string;
      failed: string;
      retries: string;
      http_429: string;
      http_503: string;
      input_tokens: string;
      output_tokens: string;
      total_tokens: string;
      estimated_cost: string;
    }>;
    [key: string]: unknown;
  };
  verdict_preview: Array<{
    case_id: string;
    verdict: string;
    evidence: string;
    reasoning: string;
    decision: string;
    notes: string;
  }>;
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
    cache: "no-store",
  });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (body?.detail) msg = String(body.detail);
    } catch {
      // ignore non-JSON error
    }
    throw new Error(msg);
  }
  return (await res.json()) as T;
}

export const api = {
  health: () => fetchJson<HealthResponse>("/api/health"),
  overview: () => fetchJson<OverviewResponse>("/api/overview"),
  campaigns: () => fetchJson<CampaignSummary[]>("/api/campaigns"),
  campaignDetail: (id: string) => fetchJson<CampaignDetailResponse>(`/api/campaigns/${encodeURIComponent(id)}`),
  requests: (params?: { campaign_id?: string; objective?: string; limit?: number }) => {
    const qs = new URLSearchParams();
    if (params?.campaign_id) qs.set("campaign_id", params.campaign_id);
    if (params?.objective) qs.set("objective", params.objective);
    if (params?.limit) qs.set("limit", String(params.limit));
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return fetchJson<RequestListItem[]>(`/api/requests${suffix}`);
  },
  caseAnalysis: (caseId: string) =>
    fetchJson<CaseAnalysisResponse>(`/api/requests/${encodeURIComponent(caseId)}/analysis`),
  startOptimize: (body: { case_id: string; use_llm: boolean; inspect_media: boolean }) =>
    fetchJson<OptimizeJobResponse>("/api/optimize", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getJob: (jobId: string) => fetchJson<OptimizeJobResponse>(`/api/jobs/${encodeURIComponent(jobId)}`),
  creatives: (campaignId?: string) =>
    fetchJson<CreativeAssetSummary[]>(
      campaignId ? `/api/creatives?campaign_id=${encodeURIComponent(campaignId)}` : "/api/creatives"
    ),
  creativeDetail: (adId: string) =>
    fetchJson<{
      creative: CreativeAssetSummary;
      ab_comparisons: Array<Record<string, unknown>>;
      video_segments: Array<Record<string, unknown>>;
    }>(`/api/creatives/${encodeURIComponent(adId)}`),
  reportsSummary: () => fetchJson<ReportsSummaryResponse>("/api/reports/summary"),
};

export function fmtUsd(v: number | null | undefined): string {
  if (v === null || v === undefined) return "N/A";
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: v % 1 === 0 ? 0 : 2,
  }).format(v);
}

export function fmtNum(v: number | null | undefined): string {
  if (v === null || v === undefined) return "N/A";
  return new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(v);
}


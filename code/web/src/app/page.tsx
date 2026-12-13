"use client";

import React, { useEffect, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api, fmtNum, fmtUsd, OverviewResponse } from "@/lib/api";
import { ErrorBanner, LoadingPanel, PageHeader, StatCard } from "@/components/UiStates";

const OBJ_COLORS = ["#2563EB", "#0F172A", "#64748B"];

export default function OverviewPage() {
  const [data, setData] = useState<OverviewResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .overview()
      .then(setData)
      .catch((err: Error) => setError(err.message));
  }, []);

  if (error) return <ErrorBanner message={error} />;
  if (!data) return <LoadingPanel message="Loading campaign overview from FastAPI backend..." />;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Campaign Overview"
        subtitle={`Real-time portfolio metrics across ${data.total_campaigns} client campaigns and ${data.total_scored_requests} scored requests.`}
      />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Total Request Budget"
          value={fmtUsd(data.total_request_budget_usd)}
          hint={`${fmtUsd(data.total_allocated_budget_usd)} allocated · ${fmtUsd(data.total_unallocated_budget_usd)} unallocated`}
          accent="blue"
        />
        <StatCard
          label="Historical Ad Spend"
          value={fmtUsd(data.total_historical_spend_usd)}
          hint="Deduplicated across as_of-eligible scored deliveries"
          accent="slate"
        />
        <StatCard
          label="Confirmed Conversions"
          value={fmtNum(data.total_confirmed_outcomes)}
          hint={`Avg Cost/Outcome: ${fmtUsd(data.avg_cost_per_outcome_usd)}`}
          accent="emerald"
        />
        <StatCard
          label="Net Value (52 Cases)"
          value={fmtUsd(data.total_net_value_usd)}
          hint={`${data.net_value_cases_count} net_value requests with unit contribution`}
          accent="blue"
        />
      </div>

      {/* Explicit transparency card for unsupported Revenue & ROAS metrics */}
      <div className="rounded-lg border border-amber-200 bg-amber-50 p-4">
        <h2 className="text-sm font-semibold text-amber-900">
          Unsupported Dataset Metrics: Revenue &amp; ROAS (Not Fabricated)
        </h2>
        <div className="mt-2 grid grid-cols-1 gap-3 md:grid-cols-2">
          {data.unsupported_metrics.map((u) => (
            <div key={u.metric} className="rounded border border-amber-200 bg-white p-3 text-xs text-slate-700">
              <div className="flex items-center justify-between">
                <span className="font-semibold uppercase text-slate-900">{u.metric}</span>
                <span className="rounded bg-amber-100 px-2 py-0.5 font-medium text-amber-800">
                  Unavailable in Dataset
                </span>
              </div>
              <p className="mt-1.5 text-slate-600">{u.reason}</p>
            </div>
          ))}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <div className="rounded-lg border border-slate-200 bg-white p-5 lg:col-span-2">
          <h2 className="text-sm font-semibold text-slate-900">
            Allocated vs Unallocated Budget by Campaign (Top 15 by Budget)
          </h2>
          <p className="mt-0.5 text-xs text-slate-500">
            Verified from root output.csv across scored requests
          </p>
          <div className="mt-4 h-96 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={[...data.by_campaign]
                  .sort((a, b) => b.total_request_budget_usd - a.total_request_budget_usd)
                  .slice(0, 15)}
                margin={{ top: 12, right: 20, left: 16, bottom: 12 }}
              >
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis
                  dataKey="brand"
                  height={78}
                  tick={{ fontSize: 11, fill: "#475569" }}
                  angle={-35}
                  textAnchor="end"
                  interval={0}
                  tickMargin={6}
                />
                <YAxis
                  width={68}
                  tick={{ fontSize: 11, fill: "#475569" }}
                  tickFormatter={(v) => `$${Number(v).toLocaleString()}`}
                />
                <Tooltip
                  formatter={(value) => fmtUsd(Number(value))}
                  contentStyle={{ fontSize: "12px", borderRadius: "6px", borderColor: "#cbd5e1" }}
                />
                <Legend verticalAlign="top" align="right" wrapperStyle={{ fontSize: "12px", paddingBottom: "8px" }} />
                <Bar
                  dataKey="allocated_budget_usd"
                  name="Allocated ($)"
                  stackId="a"
                  fill="#2563EB"
                  isAnimationActive={false}
                />
                <Bar
                  dataKey="unallocated_budget_usd"
                  name="Unallocated ($)"
                  stackId="a"
                  fill="#94A3B8"
                  isAnimationActive={false}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-5">
          <h2 className="text-sm font-semibold text-slate-900">Requests by Primary Objective</h2>
          <p className="mt-0.5 text-xs text-slate-500">Distribution across 500 scored cases</p>
          <div className="mt-4 h-64 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie
                  data={data.by_objective}
                  dataKey="cases_count"
                  nameKey="objective"
                  cx="50%"
                  cy="45%"
                  innerRadius={34}
                  outerRadius={62}
                  paddingAngle={2}
                  label={({ value }) => String(value)}
                  labelLine={true}
                  isAnimationActive={false}
                >
                  {data.by_objective.map((entry, idx) => (
                    <Cell key={entry.objective} fill={OBJ_COLORS[idx % OBJ_COLORS.length]} />
                  ))}
                </Pie>
                <Tooltip contentStyle={{ fontSize: "12px" }} />
                <Legend verticalAlign="bottom" height={36} wrapperStyle={{ fontSize: "12px", paddingTop: "8px" }} />
              </PieChart>
            </ResponsiveContainer>
          </div>
          <div className="mt-3 space-y-2 border-t border-slate-100 pt-3 text-xs">
            {data.by_objective.map((o) => (
              <div key={o.objective} className="flex items-center justify-between">
                <span className="font-mono text-slate-700">{o.objective}</span>
                <span className="tabular-nums text-slate-900">
                  {o.cases_count} cases · {fmtUsd(o.allocated_usd)}
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>

      <div className="rounded-lg border border-slate-200 bg-white p-5">
        <h2 className="text-sm font-semibold text-slate-900">
          Historical Spend vs Confirmed Qualifying Outcomes by Campaign (Campaigns 01–15)
        </h2>
        <div className="mt-4 h-96 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart
              data={data.by_campaign.slice(0, 15)}
              margin={{ top: 12, right: 24, left: 20, bottom: 12 }}
            >
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis
                dataKey="brand"
                height={78}
                tick={{ fontSize: 11, fill: "#475569" }}
                angle={-35}
                textAnchor="end"
                interval={0}
                tickMargin={6}
              />
              <YAxis
                yAxisId="left"
                width={72}
                tick={{ fontSize: 11, fill: "#475569" }}
                tickFormatter={(v) => `$${Math.round(Number(v) / 1000)}k`}
              />
              <YAxis
                yAxisId="right"
                orientation="right"
                width={58}
                tick={{ fontSize: 11, fill: "#475569" }}
                tickFormatter={(v) => `${Math.round(Number(v) / 1000)}k`}
              />
              <Tooltip
                formatter={(value, name) =>
                  String(name).includes("Spend") ? fmtUsd(Number(value)) : fmtNum(Number(value))
                }
                contentStyle={{ fontSize: "12px", borderRadius: "6px", borderColor: "#cbd5e1" }}
              />
              <Legend verticalAlign="top" align="right" wrapperStyle={{ fontSize: "12px", paddingBottom: "8px" }} />
              <Bar
                yAxisId="left"
                dataKey="historical_spend_usd"
                name="Historical Spend ($)"
                fill="#0F172A"
                isAnimationActive={false}
              />
              <Bar
                yAxisId="right"
                dataKey="confirmed_outcomes"
                name="Confirmed Outcomes"
                fill="#2563EB"
                isAnimationActive={false}
              />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>
    </div>
  );
}


"use client";

import React from "react";

export function PageHeader({
  title,
  subtitle,
  action,
}: {
  title: string;
  subtitle: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-col gap-3 border-b border-slate-200 pb-4 sm:flex-row sm:items-center sm:justify-between">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">{title}</h1>
        <p className="mt-1 text-sm text-slate-600">{subtitle}</p>
      </div>
      {action ? <div className="shrink-0">{action}</div> : null}
    </div>
  );
}

export function StatCard({
  label,
  value,
  hint,
  accent,
}: {
  label: string;
  value: string;
  hint?: string;
  accent?: "blue" | "slate" | "amber" | "emerald";
}) {
  const barColor =
    accent === "blue"
      ? "border-t-blue-600"
      : accent === "amber"
      ? "border-t-amber-500"
      : accent === "emerald"
      ? "border-t-emerald-600"
      : "border-t-slate-700";

  return (
    <div className={`rounded-lg border border-slate-200 border-t-2 ${barColor} bg-white p-4 shadow-xs`}>
      <p className="text-xs font-medium uppercase tracking-wider text-slate-500">{label}</p>
      <p className="mt-2 text-2xl font-semibold tabular-nums text-slate-900">{value}</p>
      {hint ? <p className="mt-1 text-xs text-slate-500">{hint}</p> : null}
    </div>
  );
}

export function LoadingPanel({ message = "Loading data from CampaignIQ backend..." }: { message?: string }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-8 text-center">
      <div className="mx-auto h-6 w-6 rounded-full border-2 border-blue-600 border-t-transparent animate-spin" />
      <p className="mt-3 text-sm text-slate-600">{message}</p>
    </div>
  );
}

export function ErrorBanner({ message }: { message: string }) {
  return (
    <div className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-800">
      <span className="font-semibold">Backend Error:</span> {message}
    </div>
  );
}


"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  BarChart3,
  Briefcase,
  Calculator,
  FileSpreadsheet,
  Image as ImageIcon,
  Menu,
  Sparkles,
  X,
} from "lucide-react";
import { api, HealthResponse } from "@/lib/api";

const NAV_ITEMS = [
  { href: "/", label: "Overview", icon: BarChart3 },
  { href: "/campaigns", label: "Campaign Analysis", icon: Briefcase },
  { href: "/optimizer", label: "Budget Optimizer", icon: Calculator },
  { href: "/recommendations", label: "AI Recommendations", icon: Sparkles },
  { href: "/creatives", label: "Creative Analysis", icon: ImageIcon },
  { href: "/reports", label: "Reports", icon: FileSpreadsheet },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [health, setHealth] = useState<HealthResponse | null>(null);

  useEffect(() => {
    api.health().then(setHealth).catch(() => setHealth(null));
  }, []);

  const navContent = (
    <div className="flex h-full flex-col bg-slate-900 text-slate-100">
      <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
        <div>
          <div className="flex items-center gap-2">
            <span className="inline-block h-2.5 w-2.5 rounded-sm bg-blue-500" />
            <span className="text-base font-semibold tracking-tight text-white">
              CampaignIQ AI
            </span>
          </div>
          <p className="mt-0.5 text-xs text-slate-400">Orchestrate Dec 2026</p>
        </div>
        <button
          type="button"
          className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white lg:hidden"
          onClick={() => setMobileOpen(false)}
          aria-label="Close navigation"
        >
          <X className="h-5 w-5" />
        </button>
      </div>

      <nav className="flex-1 space-y-1 px-3 py-4">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const active = pathname === item.href;
          return (
            <Link
              key={item.href}
              href={item.href}
              onClick={() => setMobileOpen(false)}
              className={`flex items-center gap-3 rounded-md px-3 py-2.5 text-sm font-medium transition-colors ${
                active
                  ? "bg-blue-600 text-white"
                  : "text-slate-300 hover:bg-slate-800 hover:text-white"
              }`}
            >
              <Icon className="h-4 w-4 shrink-0" />
              <span>{item.label}</span>
            </Link>
          );
        })}
      </nav>

      <div className="border-t border-slate-800 px-4 py-3 text-xs text-slate-400">
        {health ? (
          <div className="space-y-1">
            <div className="flex items-center justify-between">
              <span>API Backend</span>
              <span className="font-medium text-emerald-400">Online</span>
            </div>
            <div className="flex items-center justify-between">
              <span>Scored Cases</span>
              <span className="tabular-nums text-slate-200">{health.scored_requests_count}</span>
            </div>
            <div className="flex items-center justify-between">
              <span>Gemini Key</span>
              <span className={health.gemini_api_configured ? "text-blue-400" : "text-amber-400"}>
                {health.gemini_api_configured ? "Server-side" : "Unset"}
              </span>
            </div>
          </div>
        ) : (
          <span>Connecting to Python API...</span>
        )}
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-slate-50">
      <aside className="hidden w-64 shrink-0 lg:block">{navContent}</aside>

      {mobileOpen ? (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div className="w-64">{navContent}</div>
          <div className="flex-1 bg-slate-950/50" onClick={() => setMobileOpen(false)} />
        </div>
      ) : null}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between border-b border-slate-200 bg-white px-4 py-3 lg:hidden">
          <div className="flex items-center gap-2">
            <span className="inline-block h-2.5 w-2.5 rounded-sm bg-blue-600" />
            <span className="text-sm font-semibold text-slate-900">CampaignIQ AI</span>
          </div>
          <button
            type="button"
            className="rounded border border-slate-200 p-1.5 text-slate-700"
            onClick={() => setMobileOpen(true)}
            aria-label="Open navigation"
          >
            <Menu className="h-5 w-5" />
          </button>
        </header>

        <main className="mx-auto w-full max-w-7xl flex-1 p-4 sm:p-6 lg:p-8">{children}</main>
      </div>
    </div>
  );
}


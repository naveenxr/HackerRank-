# CampaignIQ AI — Backend, Pipeline & Web Dashboard

CampaignIQ AI is an evidence-based advertising budget optimization and marketing analytics platform built for the HackerRank Orchestrate December 2026 challenge (*"Are the Campaigns Working?"*).

## Architecture Overview

- **`code/campaigniq/`**: SQLite and CSV retrieval engine enforcing `as_of` cutoffs, snapshot revisions, campaign briefs, case scopes, ad limits, and media resolution.
- **`code/engine/`**: Deterministic analytics (`metrics.py`, `analyzer.py`), candidate generation, objective functions, budget optimization (`optimizer.py`), budget reconciliation (`budget_validator.py`), confidence scoring, and strict 8-column CSV serialization (`output_serializer.py`).
- **`code/agents/`**: Gemini API multimodal reasoning (`creative_agent.py`, `request_agent.py`, `semantic_analyzer.py`, `comparison_agent.py`, `recommendation_agent.py`) with pacing/retry handling and content-hashed creative caching.
- **`code/evaluation/`**: Sample benchmark evaluator, full 500-case mechanical validator, `evaluation.md`, `usage_report.md`, and per-case agent traces.
- **`code/api/`**: FastAPI server exposing campaigns, deterministic analytics, live async pipeline jobs (`POST /api/optimize`), creative/media assets, and CSV/report downloads.
- **`code/web/`**: Next.js + TypeScript + Tailwind CSS + Recharts SaaS web dashboard running at `http://localhost:3000` (proxying `/api/*` to FastAPI).

## Prerequisites

- Python 3.11+
- Node.js 20+ and npm 10+
- Optional for live LLM inspection/reasoning: a Gemini API key in `code/.env`
- Optional for video keyframe extraction: `ffmpeg` on `PATH`

## 1. Environment Configuration (Without Secrets Committed)

Copy the example environment templates and keep secrets local:

```powershell
Copy-Item code/.env.example code/.env
Copy-Item code/web/.env.example code/web/.env.local
```

In `code/.env`:
- `LLM_PROVIDER=gemini`
- `GEMINI_API_KEY=<your-local-api-key>` (never commit or share `code/.env`)
- `GEMINI_MODEL=gemini-3.5-flash-lite` (or `gemini-3.1-flash-lite`)

In `code/web/.env.local`:
- `BACKEND_API_URL=http://127.0.0.1:8000`

## 2. Backend & Python Setup

```powershell
cd e:\hackerrank-orchestrate-december26
pip install -r code/requirements.txt
```

Start the FastAPI backend server:

```powershell
python -m uvicorn api.app:app --app-dir code --host 127.0.0.1 --port 8000
```

## 3. Frontend Setup (`http://localhost:3000`)

In a second terminal:

```powershell
cd e:\hackerrank-orchestrate-december26\code\web
npm install
npm run dev
```

Open `http://localhost:3000` in your browser.

For production builds:

```powershell
cd e:\hackerrank-orchestrate-december26\code\web
npm run build
npm run start
```

## 4. Dashboard Pages

1. **Overview (`/`)**: Portfolio request budgets, historical spend, confirmed outcomes, net-value cases, Recharts breakdowns, and explicit indication that `Revenue` and `ROAS` are unavailable in the supplied dataset.
2. **Campaign Analysis (`/campaigns`)**: Campaign briefs, ad inventory counts, case request metrics, secondary constraint thresholds, and source evidence provenance.
3. **Budget Optimizer (`/optimizer`)**: Select any scored request, optionally toggle live Gemini reasoning or media inspection, execute the Python optimization job asynchronously, and download the generated 8-column CSV.
4. **AI Recommendations (`/recommendations`)**: Case reasoning, confidence assessment, creative recommendations, completed A/B findings, proposed experiments, and evidence links.
5. **Creative Analysis (`/creatives`)**: Filterable creative catalog with live image/video previews, Pillow/Gemini inspections, extracted video frames, segment metrics, and A/B test comparisons.
6. **Reports (`/reports`)**: Full-run evaluation verdicts, LLM token/cost usage table, and downloads for `output.csv` and `sample_output.csv`.

## 5. Preserved Python CLI Commands

All original CLI modes in `code/main.py` remain unchanged:

```powershell
# Reproduce scored root output.csv (Option B: targeted Gemini + multimodal + deterministic optimizer)
python code/main.py --mode scored --fresh

# Fast offline deterministic reproduction without Gemini API calls
python code/main.py --mode scored --fresh --no-llm --no-media

# Run deterministic sample benchmark (37 cases)
python code/main.py --mode sample --no-llm --no-media

# Evaluate existing root output.csv against all 500 scored cases
python code/main.py --mode evaluate --output output.csv

# Pre-run audit (counts, overlap, model availability)
python code/main.py --mode audit
```

## 6. Automated Tests

```powershell
# FastAPI + dashboard API integration tests
python -m pytest code/tests/test_api.py -v

# Full offline deterministic + mocked AI + API test suite
python -m pytest code/tests -v -k "not live_gemini"

# Complete test suite (including live Gemini multimodal integration tests)
python -m pytest code/tests -v
```

## 7. Decision Pipeline, Evaluation & Reproducibility

- **How comparison results are used**: `code/engine/historical_analyzer.py` and `code/agents/comparison_agent.py` load completed A/B comparisons strictly prior to each request's `as_of` cutoff. They inspect `varied` vs `held_fixed` factors and reporting-window compatibility before attributing any lift to a creative change. Valid comparisons are surfaced in `comparisons_json` and `rationale`; inconclusive or confounded comparisons emit causal warnings and drive structured `proposed_test` recommendations.
- **How the evaluator reviews decisions**: `code/evaluation/evaluate.py` checks exact 8-column UTF-8 LF CSV formatting, unique coverage of all 500 scored `case_id`s, zero overlap with `sample_marketing_requests.csv`, strict budget reconciliation (`allocated + unallocated == budget_usd`), per-ad spend caps, remaining capacity, scope/placement eligibility, secondary constraint limits, `as_of` date enforcement, and `evidence_refs` provenance. Per-case verdicts live in `code/evaluation/evaluation.md`.
- **Model costs & nondeterminism**: Deterministic retrieval, metric calculation, secondary constraint checks, and budget optimization are 100% reproducible from the dataset. Live Gemini calls (creative inspection, semantic parsing, and rationale phrasing) introduce mild natural-language variation and depend on API availability/rate-limit fallbacks. The submitted `output.csv` run recorded `388` model calls (`gemini-3.1-flash-lite` + `gemini-3.5-flash-lite`), `684,855` total tokens, `311` creative cache hits / `167` misses, and an estimated cost of `$0.096246` (documented in `code/evaluation/usage_report.md`).


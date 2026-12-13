# Dataset Architecture Report — CampaignIQ AI (Phase 1)

## 1. Repository & Dataset Inventory

- **Scored Requests:** `dataset/marketing_requests.csv` — `500` rows, `500` unique `case_id`s across `30` campaigns (`0` overlap with sample `case_id`s).
- **Worked Samples:** `dataset/sample_marketing_requests.csv` (`37` rows) paired 1:1 with `dataset/sample_output.csv` (`37` rows).
- **Campaign Briefs:** `dataset/campaign_briefs/*.md` — `30` Markdown files keyed by `Campaign ID` (`campaign_01`–`campaign_30`).
- **Media Assets:** `dataset/media/` — `88` files (`60` `.jpg`, `28` `.mp4`), referenced by `ads.media_path` (with `8` text-only ads having empty `media_path` and `6` carousel ads using `\n`-separated multi-line paths).

## 2. SQLite Databases & Join Graph

| Database | Table | Rows | Primary Key | Joins / Foreign Keys |
| :--- | :--- | ---: | :--- | :--- |
| `case_scopes.sqlite` | `case_scopes` | 1,239 | `scope_id` | `case_id` (1,194 client scopes, 45 `NULL` peer scopes) |
| `ads.sqlite` | `ads` | 221 | `ad_id` | `campaign_id` (`207` `campaign`, `14` `peer`) |
| `ad_limits.sqlite` | `ad_limits` | 792 | `limit_id` | `(scope_id, ad_id)` |
| `delivery_report.sqlite` | `delivery_report` | 2,155 | `delivery_id` | `scope_id`, `ad_id` |
| `outcome_reports.sqlite` | `outcome_reports` | 4,571 | `report_id` | `delivery_id` (`stage`: `funnel` / `outcome`) |
| `secondary_reports.sqlite` | `secondary_reports` | 2,193 | `report_id` | `delivery_id` |
| `ab_tests.sqlite` | `ab_tests` | 210 | `(comparison_id, arm_id, delivery_id)` | `delivery_id` (`98` 2-arm comparisons) |
| `video_segment_metrics.sqlite` | `video_segment_metrics` | 594 | `segment_report_id` | `delivery_id` (`270` deliveries) |

## 3. Cutoff (`as_of`) & Snapshot Rules

- `delivery_report`: `delivery_date <= as_of`
- `outcome_reports`: `reported_on <= as_of`, latest snapshot per `(delivery_id, event)` by `reported_on DESC`. Pending rows have `count IS NULL` and `settles_on > as_of`.
- `secondary_reports`: `reported_on <= as_of`, latest snapshot per `(delivery_id, metric)` by `reported_on DESC`. Pending rows have `numerator IS NULL` and `settles_on > as_of`.
- `ad_limits`: `effective_on <= as_of AND reported_on <= as_of`, latest row per `(scope_id, ad_id)` by `(effective_on DESC, reported_on DESC, numeric_id DESC)`. `reason` encodes signed contribution terms and indivisible block rules.
- `ab_tests`: `reported_on <= as_of`
- `video_segment_metrics`: `reported_on <= as_of`

## 4. Objectives & Constraints

- **Objectives in scored set:** `cost_per_outcome` (`418`), `net_value` (`52`), `max_confirmed_outcomes` (`30`).
- **Secondary operators:** `<=` (`490`), `>=` (`10`).
- **Funding Eligibility:** `case_scopes.eligible == 1`, `ads.ad_source == 'campaign'`, required primary and secondary metrics confirmed (unless explicitly instructed to project settled rates for a reservation/block), and `secondary.meets_limit == True`.
- **Caps & Special Modes:** Respect `case_scopes.max_spend_usd`, `ad_limits.max_spend_usd`, `ad_limits.remaining_capacity`, total `budget_usd`, and indivisible/at-most-one block rules where specified.


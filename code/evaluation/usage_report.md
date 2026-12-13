# CampaignIQ AI — Token Usage & Cost Report

## Overall Totals

- **Requests Processed:** 500
- **Execution Duration (s, current resume/final run):** 492.94
- **Model Providers & Models Used:** `google-genai` (`gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`)
- **Total Model Calls:** 388
- **Average Calls per Request:** 0.78
- **Failed Calls Logged:** 12
- **Retry Count:** 1
- **HTTP 429 Errors:** 0
- **HTTP 503 Errors:** 0
- **Input Tokens:** 592284
- **Output Tokens:** 92571
- **Total Tokens:** 684855
- **Average Tokens per Request:** 1369.71
- **Creative Cache Hits:** 311
- **Creative Cache Misses:** 167
- **Estimated Total Cost (USD):** $0.096246
- **Estimated Cost per Request (USD):** $0.000192

## Per-Model Breakdown

| Provider | Model | Calls | Failed | Retries | 429 | 503 | Input Tokens | Output Tokens | Total Tokens | Estimated Cost (USD) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `gemini` | `gemini-3.1-flash-lite` | 83 | 12 | 1 | 0 | 0 | 115578 | 22740 | 138318 | $0.020648 |
| `gemini` | `gemini-3.5-flash-lite` | 305 | 0 | 0 | 0 | 0 | 476706 | 69831 | 546537 | $0.075598 |

> Pricing assumptions (per 1M tokens): `gemini-3.5-flash-lite` ($0.10 input / $0.40 output), `gemini-3.1-flash-lite` ($0.10 input / $0.40 output), computed from actual provider usage metadata.


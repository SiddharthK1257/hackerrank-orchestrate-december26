# Token Usage and Cost Report

## Final Full-Dataset Run Summary

- **Requests Processed**: 500
- **Execution Mode**: Deterministic Python Analytics, Constraint Optimization & Verified Media Catalog (No External LLM API Calls)
- **Runtime**: 0.18 seconds
- **Model Provider**: None (Deterministic Engine)
- **Model Name**: deterministic-python-v1
- **Number of Model Calls**: 0
- **Input Tokens**: 0
- **Output Tokens**: 0
- **Total Tokens**: 0
- **Estimated Total Cost (USD)**: $0.000000
- **Average Tokens per Request**: 0.00
- **Estimated Cost per Request (USD)**: $0.000000

## Notes on Model Accounting

- All arithmetic calculations, `as_of` cutoff filtering, SQLite joins, secondary metric rate checks, full-block projections, signed contribution formulas, and budget constraint optimizations are executed deterministically in Python (`agent/`).
- No external LLM API key was configured in the runtime environment (`GEMINI_API_KEY` unset), so **0 external API calls and 0 model API tokens** were incurred during the production run that generated `output.csv`.
- Creative visual inspection used local image/video inspection documented in `prompts/media_catalog.json` alongside deterministic copy/CTA/video-segment matching in `agent/creative_analyzer.py`.

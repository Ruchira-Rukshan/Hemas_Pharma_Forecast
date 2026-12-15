# Forecast experiments with the Databricks data (15 Dec 2026)

**Question:** do the new Databricks tables make the Net_Sales_Qty forecast more accurate?

**Method:** the frozen production model (lgbm_a, same blend weights), plus ONE group of new
features at a time. Nothing else changed.

- **Back-test:** 15 origins, Jul-2025 to Sep-2026. Horizons M+1 to M+6, with target months up to Oct-2026 (75 origin × horizon cells).
- **Final test:** origin Oct-2026, scored on the held-out November 2026 file. November was never used for training or for choosing features.
- **Products:** the 727 focus SKUs. **Metric:** WAPE of the shipped forecast (lower is better).

Code: `experiments/build_dw_features.py`, `experiments/run_feature_experiments.py`.
Inputs: copies of the exports in `data/dw_exports/` (git-ignored).
Results: `Forecast_Net/outputs/experiments/`.

## Results

| Exp | Added | Back-test WAPE (all) | M+1 | M+2 | M+6 | November M+1 |
|---|---|---|---|---|---|---|
| E0 | nothing (baseline) | 27.54 | 23.33 | 26.34 | 30.81 | 27.49 |
| **E1** | **month-end warehouse + distributor stock** | **27.39** | **22.93** | **26.10** | 30.86 | **27.27** |
| E2 | distributor breadth (secondary by distributor) | 27.53 | 23.25 | 26.34 | 30.96 | - |
| E3 | tender sales (channel 33) | 27.53 | 23.37 | 26.26 | 30.97 | - |
| E4 | primary vs secondary pipeline | 27.51 | 23.27 | 26.18 | 30.92 | 26.82 |
| E5 | product master (agency, category, generic ...) | 27.57 | 23.21 | 26.40 | 31.09 | - |
| E6 | realised price change | 27.54 | 23.35 | 26.31 | 30.81 | - |
| E7 | planners' saved forecast | 27.52 | 23.19 | 26.39 | 30.81 | 27.14 |
| E9 | E1 + E4 + E7 | 27.39 | 22.85 | 26.06 | 30.84 | 27.24 |

## Reading
- **E1, month-end stock, is the only clear gain.**
  - M+1 improves by 0.4 points (better in 10 of 15 origins), and M+2 by 0.24.
  - The gain grew through 2026: 0.8 to 1.6 points in four of the last six origins.
  - It also improved November.
  - It costs nothing, because the stock comes from the same feed as sales.
- **E9, the combination, is only slightly better than E1 alone** (M+1 22.85 against 22.93).
  - It needs two more feeds, including the planners' upload.
  - Not worth the extra dependency yet.
- **Everything else moves by less than 0.1 points, which is noise.** The model already gets that information from sales history.
- **None of the features help beyond M+3.** Errors at longer horizons come from things none of these tables describe: promotions, phase-outs, tenders won or lost, and supply.

## Recommendation
1. Add the E1 features (`wh_end_r`, `db_end_r`, `stock_end_cover`) to production when the forecast switches to `sales_forecast_input_v2`.
2. Then retune and re-freeze through dev, as the existing process requires.
3. Do not add E2, E3, E5 or E6.
4. Re-test E4 and E7 after a few more months of data.

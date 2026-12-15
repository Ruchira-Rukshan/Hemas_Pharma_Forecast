import joblib, pandas as pd, numpy as np
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def main():
    print("Loading data for Walk-Forward Champion Validation...")
    df_eval = joblib.load(ROOT / "backend" / "models" / "long_eval_with_champion_df.pkl")
    df_eval["ItemCode"] = df_eval["ItemCode"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    df_eval["Period"] = df_eval["Year"].astype(int) * 100 + df_eval["Month_Number"].astype(int)
    df_eval["Period_Str"] = df_eval["Year"].astype(str) + "-" + df_eval["Month_Number"].astype(str).str.zfill(2)

    # Validated profiles
    profiles = pd.read_csv(ROOT / "evaluation_reports" / "sku_old_vs_new_comparison.csv")
    profiles["ItemCode"] = profiles["ItemCode"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    prof_dict = profiles.set_index("ItemCode")["Behavior_Type"].to_dict()

    # Load closed facts
    hist = pd.read_csv(ROOT / "data" / "fact_monthly_closed.csv.gz", compression="gzip")
    hist["ItemCode"] = hist["ItemCode"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    m_col = "MonthNo" if "MonthNo" in hist.columns else "Month_Number"
    hist["Period"] = hist["Year"].astype(int) * 100 + hist[m_col].astype(int)

    hist_dict = {}
    for sku, grp in hist.groupby("ItemCode"):
        hist_dict[sku] = grp.sort_values("Period")[["Period", "Secondary_Sales_Qty"]].values

    # Distinct periods in chronological order
    periods = sorted(df_eval["Period"].unique())
    print(f"Evaluation periods ({len(periods)}): {periods}")

    # Build model lookup: (sku, period, model_name) -> pred
    # Also get actual for (sku, period)
    actual_dict = {}
    pred_lookup = {}
    for idx, r in df_eval.iterrows():
        sku = r["ItemCode"]
        p = r["Period"]
        m = r["Model_Name"]
        actual_dict[(sku, p)] = r["Actual"]
        pred_lookup[(sku, p, m)] = r["Pred"]

    # Also extract retrospective champion prediction for comparison
    retrospective_champs = df_eval[df_eval["Is_Champion_Model"] == 1].set_index(["ItemCode", "Period"])["Pred"].to_dict()

    # Walk-forward simulation
    walk_forward_records = []
    
    # Priority for tie-breaking: CATBOOST = 1, XGBOOST = 2, GRU = 3
    priority = {"CATBOOST": 1, "XGBOOST": 2, "GRU": 3}

    for p in periods:
        p_str = str(p)[:4] + "-" + str(p)[4:]
        # All SKUs present in period p
        skus_in_p = sorted(list(set(df_eval[df_eval["Period"] == p]["ItemCode"])))

        for sku in skus_in_p:
            act = actual_dict[(sku, p)]
            b_type = prof_dict.get(sku, "UNKNOWN")

            # Prior historical sales for MA baselines
            if sku in hist_dict:
                arr = hist_dict[sku]
                prior_sales = arr[arr[:, 0] < p][:, 1]
            else:
                prior_sales = np.array([])

            if len(prior_sales) >= 1:
                ma3 = float(np.mean(prior_sales[-3:]))
                ma6 = float(np.mean(prior_sales[-6:]))
                ema3 = float(pd.Series(prior_sales).ewm(span=3, adjust=False).mean().iloc[-1])
            else:
                ma3 = ma6 = ema3 = 0.0

            # 1. Chronological Champion Selection using ONLY data strictly before p (< p)
            prior_periods = [prev_p for prev_p in periods if prev_p < p]

            chosen_model = None
            chosen_pred = None
            selection_reason = ""

            if len(prior_periods) == 0:
                # WARM-UP DEFAULT: First month (2025-02), no prior out-of-fold data exists.
                # Documented default: CATBOOST (Model Priority #1)
                chosen_model = "CATBOOST"
                chosen_pred = pred_lookup.get((sku, p, "CATBOOST"), pred_lookup.get((sku, p, "XGBOOST"), ma3))
                selection_reason = "WARM_UP_DEFAULT_CATBOOST"
            else:
                # Evaluate each model on prior periods
                candidate_scores = []
                for m in ["CATBOOST", "XGBOOST", "GRU"]:
                    eval_pairs = []
                    for prev_p in prior_periods:
                        if (sku, prev_p, m) in pred_lookup and (sku, prev_p) in actual_dict:
                            eval_pairs.append((actual_dict[(sku, prev_p)], pred_lookup[(sku, prev_p, m)]))
                    
                    if len(eval_pairs) >= 1:
                        acts = np.array([pair[0] for pair in eval_pairs])
                        preds = np.array([pair[1] for pair in eval_pairs])
                        tot_a = acts.sum()
                        if tot_a > 0:
                            wape = np.abs(acts - preds).sum() / tot_a * 100
                            bias = (preds.sum() - tot_a) / tot_a * 100
                        else:
                            wape = 0.0 if np.abs(preds).sum() == 0 else 100.0
                            bias = 0.0
                        score = wape + 0.20 * abs(bias)
                        is_unreliable = 1 if wape > 90 else 0
                        candidate_scores.append({
                            "model": m,
                            "wape": wape,
                            "bias": bias,
                            "score": score,
                            "unreliable": is_unreliable,
                            "n_months": len(eval_pairs),
                            "priority": priority[m]
                        })

                if len(candidate_scores) == 0:
                    chosen_model = "CATBOOST"
                    chosen_pred = pred_lookup.get((sku, p, "CATBOOST"), ma3)
                    selection_reason = "NO_PRIOR_EVAL_FALLBACK"
                else:
                    # Sort candidates: reliable first, lowest score, priority
                    cand_df = pd.DataFrame(candidate_scores)
                    cand_df = cand_df.sort_values(["unreliable", "score", "priority"])
                    best_cand = cand_df.iloc[0]

                    if best_cand["unreliable"] == 1:
                        # Fallback if all models are unreliable (>90% WAPE)
                        chosen_model = "FALLBACK_MA3"
                        chosen_pred = ma3
                        selection_reason = f"ALL_UNRELIABLE_FALLBACK_MA3 (Best Score: {best_cand['score']:.1f})"
                    else:
                        chosen_model = best_cand["model"]
                        # Get model's prediction at period p
                        chosen_pred = pred_lookup.get((sku, p, chosen_model))
                        if chosen_pred is None:
                            # Model missing at period p (e.g. GRU failed to predict), fallback to CatBoost / MA3
                            chosen_pred = pred_lookup.get((sku, p, "CATBOOST"), ma3)
                            chosen_model = "FALLBACK_CATBOOST_GRU_MISSING"
                        selection_reason = f"CHRONO_WINNER_{best_cand['n_months']}M (Score: {best_cand['score']:.1f})"

            # Retrospective prediction
            retrospective_pred = retrospective_champs.get((sku, p), chosen_pred)

            walk_forward_records.append({
                "ItemCode": sku,
                "Period": p_str,
                "Period_Int": p,
                "Behavior_Type": b_type,
                "Actual": act,
                "Chrono_AI_Champion": chosen_pred,
                "Chosen_Model": chosen_model,
                "Selection_Reason": selection_reason,
                "Retrospective_AI_Champion": retrospective_pred,
                "Pure_MA3": ma3,
                "Pure_MA6": ma6,
                "Pure_EMA3": ema3,
                "Chrono_Blend_AI_MA6_All": 0.50 * chosen_pred + 0.50 * ma6,
                "Chrono_Blend_AI_MA6_Stable": (0.50 * chosen_pred + 0.50 * ma6) if b_type == "STABLE" else chosen_pred,
                "Chrono_Blend_AI_MA3_Stable": (0.50 * chosen_pred + 0.50 * ma3) if b_type == "STABLE" else chosen_pred,
            })

    res_df = pd.DataFrame(walk_forward_records)
    print(f"\nTotal Walk-Forward Observations: {len(res_df)}")
    
    # Save detailed walk-forward dataset
    out_dir = ROOT / "evaluation_reports" / "walk_forward_validation"
    out_dir.mkdir(parents=True, exist_ok=True)
    res_df.to_csv(out_dir / "walk_forward_sku_predictions.csv", index=False)

    compare_models = [
        "Chrono_AI_Champion", "Retrospective_AI_Champion",
        "Pure_MA3", "Pure_MA6", "Pure_EMA3",
        "Chrono_Blend_AI_MA6_All", "Chrono_Blend_AI_MA6_Stable", "Chrono_Blend_AI_MA3_Stable"
    ]

    # 1. Full Period (Feb 2025 - May 2026, 15 Months)
    tot_act = res_df["Actual"].sum()
    print("\n=== 1. FULL PERIOD POOLED ACCURACY (N=9,449, 15 Months) ===")
    full_metrics = []
    for m in compare_models:
        preds = res_df[m].values
        errs = np.abs(res_df["Actual"].values - preds)
        wape = errs.sum() / tot_act * 100
        bias = (preds.sum() - tot_act) / tot_act * 100
        mae = errs.mean()
        full_metrics.append({"Model": m, "WAPE_%": wape, "Bias_%": bias, "MAE": mae, "Total_Abs_Error": errs.sum()})
    print(pd.DataFrame(full_metrics).to_string(index=False))

    # 2. Post-Warmup Period (May 2025 - May 2026, 12 Months: >= 3 months history)
    post_warmup_df = res_df[res_df["Period_Int"] >= 202505].copy()
    tot_act_post = post_warmup_df["Actual"].sum()
    print(f"\n=== 2. POST-WARMUP POOLED ACCURACY (May 2025 - May 2026, 12 Months, N={len(post_warmup_df)}) ===")
    post_metrics = []
    for m in compare_models:
        preds = post_warmup_df[m].values
        errs = np.abs(post_warmup_df["Actual"].values - preds)
        wape = errs.sum() / tot_act_post * 100
        bias = (preds.sum() - tot_act_post) / tot_act_post * 100
        mae = errs.mean()
        post_metrics.append({"Model": m, "WAPE_%": wape, "Bias_%": bias, "MAE": mae, "Total_Abs_Error": errs.sum()})
    print(pd.DataFrame(post_metrics).to_string(index=False))

    # 3. Monthly Breakdown (WAPE %)
    print("\n=== 3. MONTHLY WAPE (%) BREAKDOWN ===")
    m_rows = []
    for p, g in res_df.groupby("Period"):
        m_tot = g["Actual"].sum()
        r = {"Period": p, "Actual_Units": m_tot, "SKUs": len(g)}
        for m in compare_models:
            err = np.abs(g["Actual"] - g[m]).sum()
            r[m] = err / m_tot * 100
        m_rows.append(r)
    m_df = pd.DataFrame(m_rows)
    print(m_df.to_string(index=False))
    m_df.to_csv(out_dir / "walk_forward_monthly_accuracy.csv", index=False)

    # 4. Behavior Segment Breakdown (WAPE %)
    print("\n=== 4. BEHAVIOR SEGMENT WAPE (%) BREAKDOWN ===")
    b_rows = []
    for b, g in res_df.groupby("Behavior_Type"):
        b_tot = g["Actual"].sum()
        r = {"Behavior_Type": b, "Observations": len(g), "Actual_Units": b_tot}
        for m in compare_models:
            err = np.abs(g["Actual"] - g[m]).sum()
            r[m] = err / b_tot * 100
        b_rows.append(r)
    b_df = pd.DataFrame(b_rows)
    print(b_df.to_string(index=False))
    b_df.to_csv(out_dir / "walk_forward_behavior_accuracy.csv", index=False)

    # 5. Model Win Counts in Walk-Forward
    print("\n=== 5. CHRONOLOGICAL CHAMPION MODEL DISTRIBUTION ===")
    print(res_df["Chosen_Model"].value_counts(dropna=False))

if __name__ == "__main__":
    main()


import joblib, pandas as pd, numpy as np
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def main():
    print("Loading walk-forward SKU predictions from V2 package...")
    v2_dir = ROOT / "evaluation_reports" / "walk_forward_verified_candidate_v2"
    pred_path = v2_dir / "walk_forward_sku_predictions.csv"
    df = pd.read_csv(pred_path)
    print(f"Loaded {len(df)} walk-forward predictions across {df['Period'].nunique()} periods.")

    # Distinct splits:
    # Full Period: All 15 months (Feb 2025 - May 2026, N=9,526)
    # Post-Warmup: 12 months with >= 3 months prior history (May 2025 - May 2026, N=7,603)
    post_warmup = df[df["Period_Int"] >= 202505].copy()

    architectures = {
        "A: Pure Chrono AI Champion": "Chrono_AI_Champion",
        "B: AI + MA6 (STABLE only)": "Chrono_Blend_AI_MA6_Stable",
        "C: AI + MA6 (All eligible)": "Chrono_Blend_AI_MA6_All",
    }

    # 1. Reproduce Reported Numbers on Post-Warmup & Full Period
    print("\n" + "="*80)
    print("1. INDEPENDENT REPRODUCTION OF REPORTED WAPE NUMBERS")
    print("="*80)
    
    for split_name, split_df in [("Full 15-Month Window (Feb 2025 - May 2026, N=9,526)", df),
                                  ("Post-Warmup Window (May 2025 - May 2026, N=7,603)", post_warmup)]:
        print(f"\n--- {split_name} ---")
        tot_act = split_df["Actual"].sum()
        rows = []
        for label, col in architectures.items():
            preds = split_df[col].values
            errs = np.abs(split_df["Actual"].values - preds)
            wape = errs.sum() / tot_act * 100
            bias = (preds.sum() - tot_act) / tot_act * 100
            mae = errs.mean()
            tot_err = errs.sum()
            rows.append({
                "Architecture": label,
                "WAPE_%": wape,
                "Bias_%": bias,
                "MAE": mae,
                "Total_Abs_Error": tot_err
            })
        res_table = pd.DataFrame(rows)
        print(res_table.to_string(index=False))

    # 2. Monthly WAPE Breakdown (Post-Warmup)
    print("\n" + "="*80)
    print("2. MONTH-BY-MONTH WAPE (%) COMPARISON")
    print("="*80)
    monthly_rows = []
    for p, g in df.groupby("Period"):
        tot_m = g["Actual"].sum()
        r = {"Period": p, "Actual_Units": tot_m, "SKUs": len(g)}
        for label, col in architectures.items():
            err = np.abs(g["Actual"] - g[col]).sum()
            r[label] = err / tot_m * 100
        monthly_rows.append(r)
    m_df = pd.DataFrame(monthly_rows)
    print(m_df.to_string(index=False))

    # 3. Behavior-Level Breakdown (Post-Warmup)
    print("\n" + "="*80)
    print("3. BEHAVIOR-LEVEL WAPE (%) & BIAS (%) (POST-WARMUP)")
    print("="*80)
    beh_rows = []
    for b, g in post_warmup.groupby("Behavior_Type"):
        tot_b = g["Actual"].sum()
        r = {"Behavior": b, "Obs": len(g), "Actual_Units": tot_b}
        for label, col in architectures.items():
            err = np.abs(g["Actual"] - g[col]).sum()
            b_val = (g[col].sum() - tot_b) / tot_b * 100
            r[f"{label}_WAPE"] = err / tot_b * 100
            r[f"{label}_Bias"] = b_val
        beh_rows.append(r)
    b_df = pd.DataFrame(beh_rows)
    print(b_df.to_string(index=False))

    # 4. High-Volume SKU Performance (Top 20% by Sales Volume)
    print("\n" + "="*80)
    print("4. HIGH-VOLUME SKU ANALYSIS (TOP 20% OF SKUS BY VOLUME)")
    print("="*80)
    sku_volumes = post_warmup.groupby("ItemCode")["Actual"].sum().sort_values(ascending=False)
    top_20_pct_count = int(len(sku_volumes) * 0.20)
    top_skus = set(sku_volumes.head(top_20_pct_count).index)
    
    top_df = post_warmup[post_warmup["ItemCode"].isin(top_skus)].copy()
    tot_top = top_df["Actual"].sum()
    print(f"Top 20% SKUs count: {top_20_pct_count} items ({tot_top:,.0f} units, {tot_top/post_warmup['Actual'].sum()*100:.1f}% of post-warmup sales)")
    
    top_rows = []
    for label, col in architectures.items():
        err = np.abs(top_df["Actual"] - top_df[col]).sum()
        bias = (top_df[col].sum() - tot_top) / tot_top * 100
        mae = err / len(top_df)
        top_rows.append({"Architecture": label, "Top20_WAPE_%": err / tot_top * 100, "Top20_Bias_%": bias, "MAE": mae, "Total_Error": err})
    print(pd.DataFrame(top_rows).to_string(index=False))

    # 5. Intermittent & Low-Volume SKU Performance
    print("\n" + "="*80)
    print("5. INTERMITTENT & VOLATILE PERFORMANCE (POST-WARMUP)")
    print("="*80)
    for target_beh in ["INTERMITTENT", "VOLATILE"]:
        sub = post_warmup[post_warmup["Behavior_Type"] == target_beh]
        tot_sub = sub["Actual"].sum()
        print(f"\n--- {target_beh} (N={len(sub)}, Sales={tot_sub:,.0f}) ---")
        sub_rows = []
        for label, col in architectures.items():
            err = np.abs(sub["Actual"] - sub[col]).sum()
            bias = (sub[col].sum() - tot_sub) / tot_sub * 100 if tot_sub > 0 else 0.0
            sub_rows.append({"Architecture": label, "WAPE_%": err / tot_sub * 100 if tot_sub > 0 else 0.0, "Bias_%": bias, "MAE": err / len(sub)})
        print(pd.DataFrame(sub_rows).to_string(index=False))

    # 6. Fallback Behavior & Eligibility Audit
    print("\n" + "="*80)
    print("6. MISSING-HISTORY FALLBACK BEHAVIOR AUDIT")
    print("="*80)
    # Check rows where Chosen_Model is FALLBACK
    fallback_df = post_warmup[post_warmup["Chosen_Model"].str.startswith("FALLBACK")].copy()
    print(f"Fallback rows in post-warmup: {len(fallback_df)} / {len(post_warmup)} ({len(fallback_df)/len(post_warmup)*100:.1f}%)")
    print("Fallback reasons:\n", fallback_df["Selection_Reason"].value_counts().head(5))

    # Save detailed comparison table
    out_path = ROOT / "evaluation_reports" / "walk_forward_verified_candidate_v2" / "m1_architecture_comparison_audit.csv"
    pd.DataFrame(rows).to_csv(out_path, index=False)
    print(f"\nSaved comparison summary to {out_path}")

if __name__ == "__main__":
    main()


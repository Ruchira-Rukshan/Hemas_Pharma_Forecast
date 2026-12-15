import joblib, pandas as pd, numpy as np
from pathlib import Path
from scipy import stats

ROOT = Path(__file__).resolve().parent.parent

def main():
    print("Loading data...")
    df_eval = joblib.load(ROOT / "backend" / "models" / "long_eval_with_champion_df.pkl")
    champs = df_eval[df_eval["Is_Champion_Model"] == 1].copy()
    champs["ItemCode"] = champs["ItemCode"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    champs["Period_Str"] = champs["Year"].astype(str) + "-" + champs["Month_Number"].astype(str).str.zfill(2)
    champs["Period_Int"] = champs["Year"].astype(int) * 100 + champs["Month_Number"].astype(int)

    # Validated profiles
    profiles = pd.read_csv(ROOT / "evaluation_reports" / "sku_old_vs_new_comparison.csv")
    profiles["ItemCode"] = profiles["ItemCode"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    prof_dict = profiles.set_index("ItemCode")["Behavior_Type"].to_dict()

    # Load closed facts
    hist = pd.read_csv(ROOT / "data" / "fact_monthly_closed.csv.gz", compression="gzip")
    hist["ItemCode"] = hist["ItemCode"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    m_col = "MonthNo" if "MonthNo" in hist.columns else "Month_Number"
    hist["Period_Int"] = hist["Year"].astype(int) * 100 + hist[m_col].astype(int)

    hist_dict = {}
    for sku, grp in hist.groupby("ItemCode"):
        hist_dict[sku] = grp.sort_values("Period_Int")[["Period_Int", "Secondary_Sales_Qty"]].values

    rows = []
    for idx, r in champs.iterrows():
        sku = r["ItemCode"]
        p_int = r["Period_Int"]
        p_str = r["Period_Str"]
        act = r["Actual"]
        ai_fc = r["Pred"]
        b_type = prof_dict.get(sku, "UNKNOWN")

        if sku in hist_dict:
            arr = hist_dict[sku]
            prior = arr[arr[:, 0] < p_int][:, 1]
        else:
            prior = np.array([])

        if len(prior) >= 1:
            ma3 = float(np.mean(prior[-3:]))
            ma6 = float(np.mean(prior[-6:]))
            ema3 = float(pd.Series(prior).ewm(span=3, adjust=False).mean().iloc[-1])
        else:
            ma3 = ma6 = ema3 = 0.0

        rows.append({
            "ItemCode": sku,
            "Period": p_str,
            "Behavior_Type": b_type,
            "Actual": act,
            "AI_Champion": ai_fc,
            "Pure_MA3": ma3,
            "Pure_MA6": ma6,
            "Pure_EMA3": ema3,
            "Blend_AI_MA6_All": 0.50 * ai_fc + 0.50 * ma6,
            "Blend_AI_MA6_Stable": (0.50 * ai_fc + 0.50 * ma6) if b_type == "STABLE" else ai_fc,
            "Blend_AI_MA3_Stable": (0.50 * ai_fc + 0.50 * ma3) if b_type == "STABLE" else ai_fc,
        })

    eval_df = pd.DataFrame(rows)
    print(f"Total matched SKU-month observations: {len(eval_df)}")
    
    models = [
        "AI_Champion", "Pure_MA3", "Pure_MA6", "Pure_EMA3",
        "Blend_AI_MA6_All", "Blend_AI_MA6_Stable", "Blend_AI_MA3_Stable"
    ]

    # Portfolio metrics
    tot_act = eval_df["Actual"].sum()
    print("\n=== 1. PORTFOLIO-LEVEL ACCURACY (N=9,449, 15 Months) ===")
    port_metrics = []
    for m in models:
        preds = eval_df[m].values
        errs = np.abs(eval_df["Actual"].values - preds)
        wape = errs.sum() / tot_act * 100
        bias = (preds.sum() - tot_act) / tot_act * 100
        mae = errs.mean()
        port_metrics.append({"Model": m, "WAPE_%": wape, "Bias_%": bias, "MAE": mae, "Total_Error": errs.sum()})
    
    port_df = pd.DataFrame(port_metrics)
    print(port_df.to_string(index=False))

    # Monthly breakdown
    print("\n=== 2. MONTH-BY-MONTH BREAKDOWN (WAPE %) ===")
    monthly_rows = []
    for p, g in eval_df.groupby("Period"):
        m_tot = g["Actual"].sum()
        row = {"Period": p, "Actual_Units": m_tot, "SKUs": len(g)}
        for m in models:
            err = np.abs(g["Actual"] - g[m]).sum()
            row[m] = err / m_tot * 100
        monthly_rows.append(row)
    m_df = pd.DataFrame(monthly_rows)
    print(m_df.to_string(index=False))

    # Behavior breakdown
    print("\n=== 3. BEHAVIOR SEGMENT BREAKDOWN (WAPE %) ===")
    beh_rows = []
    for b, g in eval_df.groupby("Behavior_Type"):
        b_tot = g["Actual"].sum()
        row = {"Behavior_Type": b, "Observations": len(g), "Actual_Units": b_tot}
        for m in models:
            err = np.abs(g["Actual"] - g[m]).sum()
            row[m] = err / b_tot * 100
        beh_rows.append(row)
    b_df = pd.DataFrame(beh_rows)
    print(b_df.to_string(index=False))

    # Statistical significance testing (Accounting for panel dependence)
    # Cluster by SKU: compute mean absolute error difference per SKU
    print("\n=== 4. STATISTICAL SIGNIFICANCE TESTING (SKU-CLUSTERED PAIRED DIFFERENCES) ===")
    # Baseline comparison: AI_Champion vs others
    sku_errors = eval_df.groupby("ItemCode").apply(
        lambda g: pd.Series({
            m: np.abs(g["Actual"] - g[m]).mean() for m in models
        })
    )
    for m in [mod for mod in models if mod != "AI_Champion"]:
        # Paired difference d_i = MAE(m)_i - MAE(AI_Champion)_i
        diff = sku_errors[m] - sku_errors["AI_Champion"]
        t_stat, p_val = stats.ttest_rel(sku_errors[m], sku_errors["AI_Champion"])
        wilcoxon = stats.wilcoxon(diff, zero_method="pratt")
        print(f"{m:22s} vs AI_Champion: Mean Diff = {diff.mean():+8.2f}, Clustered t = {t_stat:+6.2f} (p = {p_val:.4e}), Wilcoxon p = {wilcoxon.pvalue:.4e}")

    # Save artifact
    out_path = ROOT / "evaluation_reports" / "historical_ml_comprehensive_eval.csv"
    eval_df.to_csv(out_path, index=False)
    print(f"\nSaved detailed evaluation to {out_path}")

if __name__ == "__main__":
    main()


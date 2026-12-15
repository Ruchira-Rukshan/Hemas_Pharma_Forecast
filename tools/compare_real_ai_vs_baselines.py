import joblib, pandas as pd, numpy as np

df_eval = joblib.load('Agentic-AI-for-Pharma-Stockout-Problem/backend/models/long_eval_with_champion_df.pkl')
champs = df_eval[df_eval['Is_Champion_Model'] == 1].copy()
champs['ItemCode'] = champs['ItemCode'].astype(str).str.strip().str.replace(r'\.0$', '', regex=True)
champs['Period'] = champs['Year'].astype(int) * 100 + champs['Month_Number'].astype(int)

hist = pd.read_csv('Agentic-AI-for-Pharma-Stockout-Problem/data/fact_monthly_closed.csv.gz', compression='gzip')
hist['ItemCode'] = hist['ItemCode'].astype(str).str.strip().str.replace(r'\.0$', '', regex=True)
m_col = 'MonthNo' if 'MonthNo' in hist.columns else 'Month_Number'
hist['Period'] = hist['Year'].astype(int) * 100 + hist[m_col].astype(int)

# Group hist by ItemCode
hist_dict = {}
for sku, grp in hist.groupby('ItemCode'):
    hist_dict[sku] = grp.sort_values('Period')[['Period', 'Secondary_Sales_Qty']].values

results = []
for idx, row in champs.iterrows():
    sku = row['ItemCode']
    tgt_p = row['Period']
    act = row['Actual']
    pred_ai = row['Pred']
    
    if sku in hist_dict:
        arr = hist_dict[sku]
        prior_arr = arr[arr[:, 0] < tgt_p][:, 1]
    else:
        prior_arr = np.array([])
        
    if len(prior_arr) >= 1:
        ma3 = float(np.mean(prior_arr[-3:]))
        ma6 = float(np.mean(prior_arr[-6:]))
        ema3 = float(pd.Series(prior_arr).ewm(span=3, adjust=False).mean().iloc[-1])
    else:
        ma3 = ma6 = ema3 = 0.0
        
    results.append({
        'Period': tgt_p,
        'ItemCode': sku,
        'Actual': act,
        'AI_Pred': pred_ai,
        'MA3': ma3,
        'MA6': ma6,
        'EMA3': ema3,
        'Behavior_Type': row.get('Behavior_Type', 'UNKNOWN')
    })

res_df = pd.DataFrame(results)
tot_act = res_df['Actual'].sum()

wape_ai = (res_df['Actual'] - res_df['AI_Pred']).abs().sum() / tot_act * 100
bias_ai = (res_df['AI_Pred'] - res_df['Actual']).sum() / tot_act * 100

wape_ma3 = (res_df['Actual'] - res_df['MA3']).abs().sum() / tot_act * 100
bias_ma3 = (res_df['MA3'] - res_df['Actual']).sum() / tot_act * 100

wape_ma6 = (res_df['Actual'] - res_df['MA6']).abs().sum() / tot_act * 100
bias_ma6 = (res_df['MA6'] - res_df['Actual']).sum() / tot_act * 100

wape_ema3 = (res_df['Actual'] - res_df['EMA3']).abs().sum() / tot_act * 100
bias_ema3 = (res_df['EMA3'] - res_df['Actual']).sum() / tot_act * 100

blend_ai_ma6 = 0.5 * res_df['AI_Pred'] + 0.5 * res_df['MA6']
wape_blend_ma6 = (res_df['Actual'] - blend_ai_ma6).abs().sum() / tot_act * 100
bias_blend_ma6 = (blend_ai_ma6 - res_df['Actual']).sum() / tot_act * 100

blend_ai_ma3 = 0.5 * res_df['AI_Pred'] + 0.5 * res_df['MA3']
wape_blend_ma3 = (res_df['Actual'] - blend_ai_ma3).abs().sum() / tot_act * 100
bias_blend_ma3 = (blend_ai_ma3 - res_df['Actual']).sum() / tot_act * 100

print(f"Total matched observations: {len(res_df)}")
print(f"Total Actual Sales: {tot_act:,.0f}")
print(f"AI Champion:        WAPE = {wape_ai:.2f}%, Bias = {bias_ai:+.2f}%")
print(f"Pure MA3:           WAPE = {wape_ma3:.2f}%, Bias = {bias_ma3:+.2f}%")
print(f"Pure MA6:           WAPE = {wape_ma6:.2f}%, Bias = {bias_ma6:+.2f}%")
print(f"Pure EMA3:          WAPE = {wape_ema3:.2f}%, Bias = {bias_ema3:+.2f}%")
print(f"AI + MA6 (50/50):   WAPE = {wape_blend_ma6:.2f}%, Bias = {bias_blend_ma6:+.2f}%")
print(f"AI + MA3 (50/50):   WAPE = {wape_blend_ma3:.2f}%, Bias = {bias_blend_ma3:+.2f}%")


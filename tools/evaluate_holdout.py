#!/usr/bin/env python3
"""Evaluate *locked July-origin* Aug/Sep/Oct forecasts vs Secondary_Sales_Qty.

This script NEVER trains or tunes a model. The Compare table is opened only
here, after forecasts are already generated/exported. Missing actual != zero.
"""
import argparse
from pathlib import Path
import pandas as pd
import numpy as np

EXPECTED={'2026-08':'M+1','2026-09':'M+2','2026-10':'M+3'}

def codes(s):
    return (s.astype(str).str.strip().str.replace(r'\.0$', '',regex=True))


def load_actuals(compare_path):
    p=Path(compare_path)
    if p.suffix.lower() in ('.xlsx','.xls'):
        needed={'ItemCode','Year','MonthNo','Month_Number','Secondary_Sales_Qty'}
        try:
            df=pd.read_excel(p,engine='calamine',usecols=lambda c:c in needed)
        except ImportError:
            print('[WARN] python-calamine not installed; large Compare workbook can load slowly.')
            df=pd.read_excel(p,usecols=lambda c:c in needed)
    else:
        df=pd.read_csv(p,usecols=lambda c:c in {'ItemCode','Year','MonthNo','Month_Number','Secondary_Sales_Qty'})
    m='MonthNo' if 'MonthNo' in df.columns else 'Month_Number'
    for c in ['ItemCode','Year',m,'Secondary_Sales_Qty']:
        if c not in df.columns:raise ValueError(f'Compare table missing required column {c}')
    df=df.dropna(subset=['ItemCode','Year',m,'Secondary_Sales_Qty']).copy()
    df['ItemCode']=codes(df['ItemCode'])
    df['Period']=pd.to_numeric(df['Year']).astype(int).astype(str)+'-'+pd.to_numeric(df[m]).astype(int).astype(str).str.zfill(2)
    df=df[df['Period'].isin(EXPECTED)].copy()
    if df.duplicated(['ItemCode','Period']).any():raise ValueError('Duplicate actual SKU-month keys')
    df['Actual']=pd.to_numeric(df['Secondary_Sales_Qty'],errors='coerce')
    if df['Actual'].isna().any() or (df['Actual']<0).any():raise ValueError('Invalid actual sales')
    missing=set(EXPECTED)-set(df['Period'])
    if missing:raise ValueError(f'Missing holdout month actuals: {sorted(missing)}')
    return df[['ItemCode','Period','Actual']]


def load_locked_forecasts(prediction_path):
    p=Path(prediction_path)
    df=pd.read_csv(p) if p.suffix.lower()=='.csv' else pd.read_excel(p)
    if 'Forecast_Qty' not in df.columns and 'Forecast_Prediction' in df.columns:
        df=df.rename(columns={'Forecast_Prediction':'Forecast_Qty'})
    for c in ['ItemCode','Forecast_Month','Forecast_Qty']:
        if c not in df.columns:raise ValueError(f'Forecast file missing required column: {c}')
    df=df.copy();df['ItemCode']=codes(df['ItemCode'])
    df['Period']=df['Forecast_Month'].astype(str).str[:7]
    df=df[df['Period'].isin(EXPECTED)].copy()
    if df.empty:raise ValueError('No August–October forecasts in forecast file')
    if 'History_Base_Month' in df.columns:
        hist=df['History_Base_Month'].astype(str).str[:7]
        if not hist.eq('2026-07').all():raise ValueError('Forecast not exclusively based on July 2026!')
    else:
        raise ValueError('History_Base_Month column required to prove July-origin predictions. Re-export with provenance; do not score an unverified run.')
    if 'Horizon' in df.columns:
        bad=df['Horizon'].astype(str)!=df['Period'].map(EXPECTED)
        if bad.any():raise ValueError('Horizon labels do not match month (M+1 Aug, M+2 Sep, M+3 Oct)')
    if df.duplicated(['ItemCode','Period']).any():raise ValueError('Duplicate forecast SKU-month keys')
    df['Forecast']=pd.to_numeric(df['Forecast_Qty'],errors='coerce')
    if df['Forecast'].isna().any() or (df['Forecast']<0).any():raise ValueError('Invalid forecast quantity')
    return df[['ItemCode','Period','Forecast']]


def ma6_from_july(training_path):
    p = Path(training_path)
    needed = {'ItemCode','Year','MonthNo','Month_Number','Secondary_Sales_Qty'}
    if p.suffix.lower() in ('.csv', '.gz'):
        src = pd.read_csv(p, usecols=lambda c: c in needed)
    else:
        src = pd.read_excel(p, usecols=lambda c: c in needed)
    m = 'MonthNo' if 'MonthNo' in src.columns else 'Month_Number'
    src=src.dropna(subset=['ItemCode','Year',m,'Secondary_Sales_Qty']).copy()
    src['ItemCode']=codes(src['ItemCode'])
    src['yearmonth']=pd.to_numeric(src['Year']).astype(int)*100+pd.to_numeric(src[m]).astype(int)
    if src['yearmonth'].gt(202607).any():raise ValueError('Unexpected future data in training history')
    src=src.sort_values(['ItemCode','yearmonth'])
    return (src.groupby('ItemCode').tail(6).groupby('ItemCode')['Secondary_Sales_Qty'].mean().rename('MA6_July_Origin').reset_index())


def evaluate(train_path,compare_path,prediction_path,out_dir):
    actual=load_actuals(compare_path); forecast=load_locked_forecasts(prediction_path)
    # Always left join from requested forecast rows, never silently fill missing actuals as zero.
    merged=forecast.merge(actual,on=['ItemCode','Period'],how='left',validate='one_to_one',indicator=True)
    matched=merged[merged['_merge']=='both'].drop(columns='_merge').copy()
    if matched.empty:raise ValueError('No matched holdout SKU-months')
    baselines=ma6_from_july(train_path)
    matched=matched.merge(baselines,on='ItemCode',how='left',validate='many_to_one')
    matched['Error']=matched['Forecast']-matched['Actual']
    matched['Abs_Error']=matched['Error'].abs()
    matched['MA6_Abs_Error']=(matched['MA6_July_Origin']-matched['Actual']).abs()
    matched['AbsPctError_%']=np.where(matched['Actual']>0,matched['Abs_Error']/matched['Actual']*100,np.nan)
    rows=[]
    for period,g in matched.groupby('Period'):
        total=g['Actual'].sum()
        rows.append({'Period':period,'Horizon':EXPECTED[period],
                     'ForecastRows':int(len(forecast[forecast['Period']==period])),
                     'MatchedRows':len(g),
                     'MissingActualRows':int(len(forecast[forecast['Period']==period])-len(g)),
                     'Actual_Qty':float(total),'Forecast_Qty':float(g['Forecast'].sum()),
                     'WAPE_%':float(g['Abs_Error'].sum()/total*100) if total>0 else None,
                     'MA6_WAPE_%':float(g['MA6_Abs_Error'].sum()/total*100) if total>0 else None,
                     'Bias_%':float(g['Error'].sum()/total*100) if total>0 else None,
                     'Beats_MA6':bool(g['Abs_Error'].sum()<g['MA6_Abs_Error'].sum())})
    summary=pd.DataFrame(rows).sort_values('Period')
    out_dir=Path(out_dir);out_dir.mkdir(parents=True,exist_ok=True)
    summary.to_csv(out_dir/'aug_oct_monthly_accuracy.csv',index=False)
    matched.sort_values(['Period','Abs_Error'],ascending=[True,False]).to_csv(out_dir/'aug_oct_sku_errors.csv',index=False)
    missing=merged[merged['_merge']!='both'].copy()
    missing.to_csv(out_dir/'aug_oct_missing_actual.csv',index=False)
    print(summary.to_string(index=False))
    print(f'\nREPORTS: {out_dir}')
    return summary

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--train',required=True,help='July-only fact_monthly_closed.xlsx')
    ap.add_argument('--actual',required=True,help='Compare table.xlsx (evaluation only)')
    ap.add_argument('--forecast',required=True,help='Horizon CSV generated by NEW model artifacts')
    ap.add_argument('--output-dir',required=True)
    a=ap.parse_args()
    evaluate(a.train,a.actual,a.forecast,a.output_dir)

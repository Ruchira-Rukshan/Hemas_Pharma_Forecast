"""Training input validator for the legacy pipeline (configurable cutoff and target).

Input must be the stamped file from `python -m Forecast_Net.data_prep --cutoff YYYYMM`.

This is intentionally separate from the training script: fail before any models are fitted.
Expected on Google Colab, also works on local Windows/Linux/Mac.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import pandas as pd
import numpy as np

CUTOFF_PERIOD = 202607          # default; override with validate_training_data(cutoff=...)
HOLDOUT = ['2026-08','2026-09','2026-10']   # only meaningful for the 202607 final check
DEFAULT_TARGET_SOURCE = 'Net_Sales_Qty'
REQUIRED = ['ItemCode','Year','Secondary_Sales_Qty','Primary_Sales_Qty',
            'Free_Qty','Available_Primary_Inventory_Qty','Distributor_Inventory_Qty',
            'Blocked_Stock_Qty','Inspection_Stock_Qty','Total_Primary_Inventory_Qty',
            'Bonus_Flag','Supply_Constraint_Flag','Distributor_Buffer_Flag']


def sha256_file(path, block_size=1024*1024):
    h = hashlib.sha256()
    with open(path,'rb') as f:
        for chunk in iter(lambda:f.read(block_size),b''):
            h.update(chunk)
    return h.hexdigest()


def normalized_sku(x):
    s = str(x).strip()
    if s.endswith('.0'): s = s[:-2]
    return s


def validate_training_data(xlsx_path, focus_path, min_records=30000, cutoff=CUTOFF_PERIOD,
                           target_source=DEFAULT_TARGET_SOURCE):
    xlsx_path,focus_path=Path(xlsx_path),Path(focus_path)
    if not xlsx_path.is_file(): raise FileNotFoundError(f'Training workbook missing: {xlsx_path}')
    if not focus_path.is_file(): raise FileNotFoundError(f'Focus SKU workbook missing: {focus_path}')
    data=(pd.read_csv(xlsx_path,parse_dates=['Month']) if str(xlsx_path).lower().endswith(('.csv','.csv.gz')) else pd.read_excel(xlsx_path)).dropna(how='all').copy()
    cols=set(data.columns)
    month_key = 'MonthNo' if 'MonthNo' in cols else 'Month_Number'
    required=REQUIRED+[month_key]
    missing=sorted(set(required)-cols)
    if missing: raise ValueError(f'Missing columns: {missing}')
    if len(data)<min_records:
        raise ValueError(f'Only {len(data):,} valid rows; suspected truncated extract. Expected >= {min_records:,}.')
    if 'Target_Source_Col' not in cols:
        raise ValueError('Not a prepared file (no Target_Source_Col). In raw sales.csv Secondary_Sales_Qty == Invoice_Qty. '
                         f'Build it with: python -m Forecast_Net.data_prep --cutoff {cutoff}')
    src=set(data['Target_Source_Col'].dropna().astype(str).unique())
    if src!={target_source}:
        raise ValueError(f'Prepared file target {src} != expected {target_source}')
    for c in ('ItemCode','Year',month_key,'Secondary_Sales_Qty'):
        if data[c].isna().any(): raise ValueError(f'Null/blank keys or sales in {c}: {data[c].isna().sum()}')
    for c in ('Year',month_key,'Secondary_Sales_Qty'):
        numeric=pd.to_numeric(data[c],errors='coerce')
        if numeric.isna().any():raise ValueError(f'Non-numeric values in {c}')
        data[c]=numeric
    if not data[month_key].between(1,12).all():raise ValueError('Month values outside 1..12')
    if not (data[month_key]%1==0).all() or not (data['Year']%1==0).all():
        raise ValueError('Non-integer Year / Month values')
    if (data['Secondary_Sales_Qty']<0).any():raise ValueError('Negative Secondary_Sales_Qty values found')
    data['ItemCode']=data['ItemCode'].map(normalized_sku)
    if (data['ItemCode']=='').any() or (data['ItemCode'].str.lower()=='nan').any():
        raise ValueError('Invalid ItemCode values found')
    data['Period']=data['Year'].astype(int)*100+data[month_key].astype(int)
    if (data['Period']>cutoff).any():
        bad=sorted(data.loc[data['Period']>cutoff,'Period'].unique().tolist())
        raise ValueError(f'LEAKAGE: training file contains months after cutoff {cutoff}: {bad}')
    if not (data['Period']==cutoff).any():raise ValueError(f'No {cutoff} rows in training file')
    if data.duplicated(['ItemCode','Period']).any():
        examples=data[data.duplicated(['ItemCode','Period'],keep=False)][['ItemCode','Period']].head(10).to_dict('records')
        raise ValueError(f'Duplicate SKU-month records: {examples}')
    global_months=sorted(data['Period'].unique().tolist())
    start=pd.Period(f'{global_months[0]//100}-{global_months[0]%100:02d}',freq='M')
    stop=pd.Period(f'{cutoff//100}-{cutoff%100:02d}',freq='M')
    expected={int(p.year*100+p.month) for p in pd.period_range(start,stop,freq='M')}
    missing_global=sorted(expected-set(global_months))
    if missing_global:raise ValueError(f'Missing global history months: {missing_global}')
    focus=pd.read_excel(focus_path)
    if 'Code' not in focus.columns:raise ValueError('FocusItemCodes workbook missing Code column')
    focus_ids=set(focus['Code'].dropna().map(normalized_sku))
    if not focus_ids:raise ValueError('No focus SKUs found')
    found=set(data['ItemCode']) & focus_ids
    missing_focus=sorted(focus_ids-found)
    if not found:raise ValueError('None of the focus SKUs are in training history')
    # Verify that shift(12) can represent a calendar lag for all focus SKU histories.
    gaps=[]
    for sku,g in data[data['ItemCode'].isin(found)].groupby('ItemCode',sort=False):
        months=np.sort(g['Year'].astype(int).to_numpy()*12+g[month_key].astype(int).to_numpy())
        if (np.diff(months)!=1).any():gaps.append(sku)
    if gaps:
        raise ValueError(f'Focus SKU histories have calendar gaps; shift(12) unsafe. Examples: {gaps[:12]} (total {len(gaps)})')
    return {
      'contract_version':'configurable-cutoff-v2',
      'training_cutoff':f'{cutoff//100}-{cutoff%100:02d}',
      'holdout_months':HOLDOUT if cutoff==202607 else [],
      'target':target_source,
      'internal_column':'Secondary_Sales_Qty',
      'source_rows':int(len(data)),
      'source_skus':int(data['ItemCode'].nunique()),
      'focus_skus_in_master':int(len(focus_ids)),
      'focus_skus_with_history':int(len(found)),
      'focus_skus_missing_history_count':int(len(missing_focus)),
      'focus_skus_missing_history_sample':missing_focus[:25],
      'months':int(len(global_months)),
      'first_month':f'{global_months[0]//100}-{global_months[0]%100:02d}',
      'last_month':f'{cutoff//100}-{cutoff%100:02d}',
      'training_file_sha256':sha256_file(xlsx_path),
      'focus_file_sha256':sha256_file(focus_path),
      'note':'Months after the cutoff are neither used nor read by training code.'
    }

if __name__=='__main__':
    import argparse
    pa=argparse.ArgumentParser()
    pa.add_argument('--data',required=True)
    pa.add_argument('--focus',required=True)
    pa.add_argument('--out')
    pa.add_argument('--cutoff',type=int,default=CUTOFF_PERIOD)
    pa.add_argument('--target',default=DEFAULT_TARGET_SOURCE)
    args=pa.parse_args()
    obj=validate_training_data(args.data,args.focus,cutoff=args.cutoff,target_source=args.target)
    print(json.dumps(obj,indent=2))
    if args.out:Path(args.out).write_text(json.dumps(obj,indent=2))

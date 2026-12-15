#!/usr/bin/env python3
"""Restore original workbook representation from the lossless training-table CSV.gz.

Run before the project's existing XLSX validator and legacy trainer.
"""
from pathlib import Path
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
SRC=ROOT/'data'/'fact_monthly_closed.csv.gz'
DST=ROOT/'data'/'fact_monthly_closed.xlsx'

def restore():
    if not SRC.is_file():
        raise FileNotFoundError(f'Compressed training dataset not found: {SRC}')
    df=pd.read_csv(SRC,parse_dates=['Month'],float_precision='round_trip')
    if df.shape!=(167388,21):
        raise ValueError(f'Unexpected training table shape: {df.shape}, expected (167388,21)')
    if int(df['Secondary_Sales_Qty'].sum())!=269513817:
        raise ValueError('Secondary_Sales_Qty control sum does not match verified source')
    p=df['Year'].astype(int)*100+df['MonthNo'].astype(int)
    if p.max()!=202607 or (p>202607).any():
        raise ValueError('Training input contains dates beyond July 2026')
    if df.duplicated(['ItemCode','Year','MonthNo']).any():
        raise ValueError('Duplicate SKU-month rows in compressed input')
    if DST.exists():
        print('Existing Excel workbook detected; validating control rows first')
        check=pd.read_excel(DST,usecols=['Secondary_Sales_Qty'])
        if len(check)==len(df) and int(check['Secondary_Sales_Qty'].sum())==269513817:
            print('Existing workbook matches row count and sales control total')
            return DST
        raise ValueError('Existing workbook differs from compressed dataset; refusing overwrite')
    tmp = DST.with_name('fact_monthly_closed_BUILDING.xlsx')
    try:
        df.to_excel(tmp,index=False,engine='xlsxwriter')
        tmp.replace(DST)
    finally:
        if tmp.exists():tmp.unlink()
    print(f'Reconstructed workbook: {DST} ({len(df):,} rows)')
    return DST

if __name__=='__main__':
    restore()

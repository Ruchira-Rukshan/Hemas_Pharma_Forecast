#!/usr/bin/env python3
"""Local isolated-model training launcher (configurable cutoff and target).
Does not deploy or edit backend. All trained files remain in a timestamped run directory.
Builds the stamped training file from data/sales.csv, then preflights it.

  python Forecast_Model/run_training_local.py --preflight-only --cutoff 202607
  python Forecast_Model/run_training_local.py --train --cutoff 202607   # final-check model
  python Forecast_Model/run_training_local.py --train --cutoff 202610   # production model
"""
from __future__ import annotations
import argparse
from datetime import datetime,timezone
import importlib.metadata as metadata
import json, os, sys, subprocess, shutil, zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
sys.path.insert(0,str(ROOT))
from data_contract import validate_training_data

MAP={
 'champion_long_map_df.pkl':'registry/champion_long_map_df.pkl',
 'champion_medium_map_df.pkl':'registry/champion_medium_map_df.pkl',
 'xgb_long_deploy_artifacts_residual.pkl':'long/xgboost_long.pkl',
 'catboost_long_deploy_artifacts_residual.pkl':'long/catboost_long.pkl',
 'promo_heavy_xgboost_deploy_artifacts_residual.pkl':'medium/promo_heavy/xgboost.pkl',
 'promo_heavy_catboost_deploy_artifacts_residual.pkl':'medium/promo_heavy/catboost.pkl',
 'stable_xgboost_deploy_artifacts_residual.pkl':'medium/stable/xgboost.pkl',
 'stable_catboost_deploy_artifacts_residual.pkl':'medium/stable/catboost.pkl',
 'stable_random_forest_deploy_artifacts_residual.pkl':'medium/stable/random_forest.pkl',
 'short_rule_deploy_artifacts.pkl':'short/base_rule.pkl',
 'short_promo_rule_deploy_artifacts.pkl':'short/promo_rule.pkl',
 'short_normal_rule_deploy_artifacts.pkl':'short/normal_rule.pkl',
}

def versions():
    d={'python':sys.version.split()[0]}
    for k in ['numpy','pandas','scikit-learn','xgboost','catboost','optuna','torch','joblib']:
        try:d[k]=metadata.version(k)
        except metadata.PackageNotFoundError:d[k]='not installed'
    return d

def gpu_status():
    try:
        import torch
        print(f'PyTorch: {torch.__version__}; CUDA available: {torch.cuda.is_available()}',flush=True)
        if torch.cuda.is_available():
            print('GPU:',torch.cuda.get_device_name(0),flush=True)
            print('GPU VRAM (GB):',round(torch.cuda.get_device_properties(0).total_memory/(1024**3),2),flush=True)
        return bool(torch.cuda.is_available())
    except Exception as e:
        print('PyTorch GPU probe failed:',repr(e),flush=True)
        return False

def package_artifacts(mdir,run_dir,meta):
    for old,sub in MAP.items():
        src=mdir/old
        if src.exists():
            dst=mdir/sub;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dst)
    src=mdir/'gru_long_deploy_artifacts'
    if src.is_dir():
        shutil.copytree(src,mdir/'long'/'gru_long_deploy_artifacts',dirs_exist_ok=True)
    required=['registry/champion_long_map_df.pkl','registry/champion_medium_map_df.pkl',
              'long/gru_long_deploy_artifacts/gru_long_deploy_model.pt']
    missing=[k for k in required if not (mdir/k).is_file()]
    if missing:raise RuntimeError(f'Model export incomplete. Missing: {missing}')
    meta['artifacts']=[f.relative_to(mdir).as_posix() for f in mdir.rglob('*') if f.is_file()]
    zip_path=run_dir/f"trained_backend_models_{meta['training_cutoff']}.zip"
    with zipfile.ZipFile(zip_path,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for name in ('registry','long','medium','short'):
            src=mdir/name
            if src.is_dir():
                for f in src.rglob('*'):
                    if f.is_file():z.write(f,Path('backend/models')/f.relative_to(mdir))
        z.writestr('manifest.json',json.dumps(meta,indent=2))
    if zipfile.ZipFile(zip_path).testzip() is not None:raise RuntimeError('Export ZIP integrity failed')
    return zip_path

def main(argv=None):
    ap=argparse.ArgumentParser(description='Local training with configurable cutoff/target.')
    group=ap.add_mutually_exclusive_group(required=True)
    group.add_argument('--check-env',action='store_true')
    group.add_argument('--preflight-only',action='store_true')
    group.add_argument('--train',action='store_true')
    ap.add_argument('--require-cuda',action='store_true',help='Fail if PyTorch CUDA unavailable (only GRU uses GPU)')
    ap.add_argument('--output-root',default=str(ROOT/'training_runs_local'))
    ap.add_argument('--cutoff',type=int,default=202607,help='last training month, e.g. 202607 (final check) or 202610 (production)')
    ap.add_argument('--target',default='Net_Sales_Qty',help='sales.csv column to forecast')
    a=ap.parse_args(argv)
    if a.check_env:
        print(json.dumps(versions(),indent=2),flush=True)
        return 0 if (gpu_status() or not a.require_cuda) else 2
    os.environ['FORECAST_TARGET_COL']=a.target
    from Forecast_Net.data_prep import write_legacy_file   # imports config after the env var is set
    data=ROOT/'data'/f'legacy_history_{a.cutoff}.csv.gz'
    focus=ROOT/'data'/'Master Data'/'FocusItemCodes.xlsx'
    prep=write_legacy_file(a.cutoff,data)
    print('PREPARED TRAINING FILE:\n'+json.dumps(prep,indent=2),flush=True)
    contract=validate_training_data(data,focus,cutoff=a.cutoff,target_source=a.target)
    print('PRE-FLIGHT PASSED:\n'+json.dumps(contract,indent=2),flush=True)
    if a.preflight_only:return 0
    if a.require_cuda and not gpu_status():
        raise RuntimeError('CUDA is unavailable; refusing unexpectedly CPU-only GRU training. Use --train without --require-cuda to allow CPU training.')
    if not a.require_cuda:
        print('GPU optional: GRU uses CUDA only if available; XGBoost/CatBoost train on CPU.',flush=True)
        gpu_status()
    run_id=f'cutoff{a.cutoff}_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')
    output_root=Path(a.output_root).expanduser().resolve()
    run_dir=output_root/run_id
    mdir=run_dir/'backend'/'models'
    mdir.mkdir(parents=True,exist_ok=False)
    (run_dir/'input_validation.json').write_text(json.dumps(contract,indent=2),encoding='utf-8')
    meta={
      'run_id':run_id,'mode':'FINAL_CHECK' if a.cutoff==202607 else 'TRAIN','training_cutoff':contract['training_cutoff'],
      'holdout_months':contract['holdout_months'],
      'target':a.target,'internal_column':'Secondary_Sales_Qty','source_data_sha256':contract['training_file_sha256'],
      'status':'TRAINING_STARTED','started_at_utc':datetime.now(timezone.utc).isoformat(),
      'dependencies':versions(),
      'limitations':['Train/inference alignment requires parity verification',
                     'Possible fold-wise profile lookahead in legacy code',
                     'No backend/risk-engine changes included',
                     'Multi-month predictions must be generated separately and checked against held-out actuals'],
    }
    manifest=run_dir/'manifest.json'
    manifest.write_text(json.dumps(meta,indent=2),encoding='utf-8')
    env=os.environ.copy()
    env.update({'FORECAST_DATA_PATH':str(data.resolve()),
                'FORECAST_FOCUS_PATH':str(focus.resolve()),
                'FORECAST_MODEL_OUTPUT_DIR':str(mdir.resolve()),
                'FORECAST_CUTOFF':str(a.cutoff),'FORECAST_TARGET_COL':a.target,
                'PYTHONUNBUFFERED':'1','OMP_NUM_THREADS':str(min(os.cpu_count() or 2,4))})
    cmd=[sys.executable,'-u',str(ROOT/'Forecast_Model'/'train_local.py')]
    logfile=run_dir/'train.log'
    print('Starting isolated model training. Run directory:',run_dir,flush=True)
    print('Live log:',logfile,flush=True)
    exit_code=None
    with logfile.open('w',encoding='utf-8',errors='replace',buffering=1) as writer:
        writer.write('Training launched (model may be silent during long tuning phases).\n')
        writer.write('Command: '+repr(cmd)+'\n')
        writer.flush()
        try:
            with subprocess.Popen(cmd,env=env,cwd=str(ROOT),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                  text=True,encoding='utf-8',errors='replace',bufsize=1) as proc:
                for line in proc.stdout:
                    print(line,end='',flush=True)
                    writer.write(line)
                    writer.flush()  # fixes previously empty train.log due to buffering
                exit_code=proc.wait()
            if exit_code:raise RuntimeError(f'Training exited with code {exit_code}')
            meta['status']='TRAINED_UNVALIDATED'
            meta['completed_at_utc']=datetime.now(timezone.utc).isoformat()
            output=package_artifacts(mdir,run_dir,meta)
            manifest.write_text(json.dumps(meta,indent=2),encoding='utf-8')
            print('TRAINING COMPLETED: NOT production approved. ZIP:',output,flush=True)
            return 0
        except BaseException as e:
            meta['status']='FAILED'
            meta['exit_code']=exit_code
            meta['completed_at_utc']=datetime.now(timezone.utc).isoformat()
            meta['error']=repr(e)
            manifest.write_text(json.dumps(meta,indent=2),encoding='utf-8')
            writer.write('FAILED: '+repr(e)+'\n')
            writer.flush()
            raise

if __name__=='__main__':sys.exit(main())

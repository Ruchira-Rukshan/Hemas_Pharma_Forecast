#!/usr/bin/env python3
from pathlib import Path
import json
root=Path(__file__).resolve().parents[1]/'training_runs_local'
if not root.exists():
    print('No runs found.');raise SystemExit(0)
runs=sorted((p for p in root.iterdir() if p.is_dir()),key=lambda p:p.stat().st_mtime,reverse=True)
if not runs:print('No run folders.');raise SystemExit(0)
r=runs[0];print('LATEST RUN:',r)
p=r/'manifest.json'
if p.exists():
    m=json.loads(p.read_text(encoding='utf-8'))
    print('STATUS:',m.get('status'),'ERROR:',m.get('error',''))
else:print('No manifest yet')
log=r/'train.log'
if log.exists():
    print('TRAIN.LOG BYTES:',log.stat().st_size)
    with log.open('rb') as f:
        f.seek(max(0,log.stat().st_size-14000))
        txt=f.read().decode('utf-8','replace')
        print('\n'.join(txt.splitlines()[-25:]))
else:print('No train.log yet')

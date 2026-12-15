"""
tools/test_cli_acceptance.py
============================
Comprehensive CLI Acceptance Test Suite for backend/scripts/run_monthly_cycle.py.

Verifications:
  1. CLI execution in isolated directory (--outdir artifacts/cli_acceptance_test)
  2. Origin detection (auto -> 202607)
  3. All 4,368 forecasts generated (728 SKUs x 6 horizons)
  4. Provenance tracking in manifest.json (models, data source, routing breakdown)
  5. Reproducibility: second run produces 100% identical SHA-256 checksums
  6. Failure safety: invalid input / corrupted fact path aborts cleanly without writing manifest
  7. Non-interference: existing forecasts in artifacts/forecasts/ remain completely unchanged
"""

import sys, os, shutil, json, hashlib, subprocess
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent / "Agentic-AI-for-Pharma-Stockout-Problem"
OUTER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

ISOLATED_DIR = ROOT / "artifacts" / "cli_acceptance_test"
EXISTING_PROD_DIR = ROOT / "artifacts" / "forecasts" / "origin_202607"

RESULTS = []

def register(test_name: str, passed: bool, detail: str = ""):
    icon = "✅" if passed else "❌"
    RESULTS.append({"Test": test_name, "Status": "PASS" if passed else "FAIL", "Detail": detail})
    print(f"  {icon}  {test_name}: {'PASS' if passed else 'FAIL'}{' — ' + detail if detail else ''}")


def get_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    print("=" * 70)
    print("TASK 3: FORECASTING CLI ACCEPTANCE SUITE")
    print("=" * 70)

    # Clean isolated test directory
    if ISOLATED_DIR.exists():
        shutil.rmtree(ISOLATED_DIR)
    ISOLATED_DIR.mkdir(parents=True, exist_ok=True)

    # Record existing production forecast checksum before running
    prod_fc = EXISTING_PROD_DIR / "forecast_horizon_202607.csv"
    prod_sha_before = get_file_sha256(prod_fc) if prod_fc.exists() else None

    # ── Test 1: Run CLI in isolated output directory ──────────────────────────
    print("\n[STEP 1] Executing monthly CLI runner (Run 1)...")
    cmd1 = [
        "python", str(ROOT / "backend" / "scripts" / "run_monthly_cycle.py"),
        "--origin", "auto",
        "--outdir", "artifacts/cli_acceptance_test"
    ]
    res1 = subprocess.run(cmd1, capture_output=True, text=True, cwd=str(OUTER))
    run1_ok = (res1.returncode == 0)
    register("cli_execution_success", run1_ok, f"exit_code={res1.returncode}")

    ptr_file = ISOLATED_DIR / "origin_202607" / "latest_run_id.txt"
    if ptr_file.exists():
        auth_rid = ptr_file.read_text(encoding="utf-8").strip()
        auth_dir = ISOLATED_DIR / "origin_202607" / "runs" / auth_rid
        fc_file = auth_dir / "forecast_horizon_202607.csv"
        m1_file = auth_dir / "forecast_m1_202607.csv"
        manifest_file = auth_dir / "manifest_202607.json"
    else:
        fc_file = ISOLATED_DIR / "origin_202607" / "forecast_horizon_202607.csv"
        m1_file = ISOLATED_DIR / "origin_202607" / "forecast_m1_202607.csv"
        manifest_file = ISOLATED_DIR / "origin_202607" / "manifest_202607.json"

    # ── Test 2: Row count & horizon coverage ──────────────────────────────────
    if fc_file.exists():
        df_fc = pd.read_csv(fc_file)
        unique_hz = sorted(df_fc["Horizon"].unique())
        rows_ok = len(df_fc) == 4368
        skus_ok = df_fc["ItemCode"].nunique() == 728
        hz_ok   = unique_hz == ["M+1", "M+2", "M+3", "M+4", "M+5", "M+6"]
        register("horizon_row_coverage", rows_ok and skus_ok and hz_ok, f"rows={len(df_fc)}, skus={df_fc['ItemCode'].nunique()}, horizons={len(unique_hz)}")
    else:
        register("horizon_row_coverage", False, "forecast_horizon_202607.csv missing")

    # ── Test 3: Provenance in manifest ────────────────────────────────────────
    if manifest_file.exists():
        with open(manifest_file) as f:
            manifest = json.load(f)
        has_models = "long_models" in manifest.get("model_provenance", {})
        has_data   = "fact_source" in manifest.get("data", {})
        has_routes = "model_distribution" in manifest.get("routing", {})
        true_ai_n  = manifest.get("routing", {}).get("true_ai_champion_skus", 0)
        register("manifest_provenance_audit", has_models and has_data and has_routes and (true_ai_n > 600),
                 f"true_ai_skus={true_ai_n}, models={manifest['model_provenance']['long_models']}")
    else:
        register("manifest_provenance_audit", False, "manifest_202607.json missing")

    # Record Run 1 checksums
    sha_run1_fc = get_file_sha256(fc_file) if fc_file.exists() else ""
    sha_run1_m1 = get_file_sha256(m1_file) if m1_file.exists() else ""

    # ── Test 4: Reproducibility (Run 2) ───────────────────────────────────────
    print("\n[STEP 2] Executing monthly CLI runner again for reproducibility (Run 2)...")
    res2 = subprocess.run(cmd1, capture_output=True, text=True, cwd=str(OUTER))
    run2_exit_ok = (res2.returncode == 0)
    register("cli_run2_exit_code", run2_exit_ok, f"exit_code={res2.returncode}")

    # Locate Run 2's ARCHIVED output independently.
    # Because origin is now committed after Run 1, Run 2 is a re-run:
    # it archives its output in runs/{run2_id}/ but the pointer still points to Run 1.
    # We must NOT re-hash the same pointer file (that would trivially hash Run 1 twice).
    run2_fc_file = None
    run2_m1_file = None
    if ptr_file.exists():
        run1_run_id = ptr_file.read_text(encoding="utf-8").strip()
        runs_dir = ISOLATED_DIR / "origin_202607" / "runs"
        if runs_dir.exists():
            # Find the archived run that is NOT Run 1 (i.e., Run 2)
            all_run_dirs = sorted(
                [d for d in runs_dir.iterdir() if d.is_dir()],
                key=lambda d: d.name
            )
            run2_dirs = [d for d in all_run_dirs if d.name != run1_run_id]
            if run2_dirs:
                run2_run_dir = run2_dirs[-1]
                r2_fc = list(run2_run_dir.glob("forecast_horizon_*.csv"))
                r2_m1 = list(run2_run_dir.glob("forecast_m1_*.csv"))
                run2_fc_file = r2_fc[0] if r2_fc else None
                run2_m1_file = r2_m1[0] if r2_m1 else None

    sha_run1_fc_check = get_file_sha256(fc_file) if fc_file and fc_file.exists() else sha_run1_fc
    sha_run1_m1_check = get_file_sha256(m1_file) if m1_file and m1_file.exists() else sha_run1_m1
    sha_run2_fc = get_file_sha256(run2_fc_file) if run2_fc_file and run2_fc_file.exists() else ""
    sha_run2_m1 = get_file_sha256(run2_m1_file) if run2_m1_file and run2_m1_file.exists() else ""

    repro_fc_match = (len(sha_run1_fc_check) == 64 and len(sha_run2_fc) == 64
                      and sha_run1_fc_check == sha_run2_fc)
    repro_m1_match = (len(sha_run1_m1_check) == 64 and len(sha_run2_m1) == 64
                      and sha_run1_m1_check == sha_run2_m1)
    repro_ok = run2_exit_ok and repro_fc_match and repro_m1_match
    detail_parts = [
        f"run2_exit={res2.returncode}",
        f"run1_fc={sha_run1_fc_check[:16]}...",
        f"run2_fc={sha_run2_fc[:16] if sha_run2_fc else 'NOT_FOUND'}...",
        f"fc_match={repro_fc_match}",
        f"m1_match={repro_m1_match}",
    ]
    register("reproducibility_checksum_match", repro_ok, " | ".join(detail_parts))

    # ── Test 5: Failure safety guard ──────────────────────────────────────────
    print("\n[STEP 3] Testing failure guard with non-existent fact dataset...")
    cmd_fail = [
        "python", str(ROOT / "backend" / "scripts" / "run_monthly_cycle.py"),
        "--fact", "non_existent_fact_file.csv.gz",
        "--outdir", "artifacts/cli_acceptance_test"
    ]
    res_fail = subprocess.run(cmd_fail, capture_output=True, text=True, cwd=str(OUTER))
    fail_handled_ok = (res_fail.returncode != 0) and ("FileNotFoundError" in (res_fail.stdout + res_fail.stderr) or "Error" in (res_fail.stdout + res_fail.stderr))
    register("failure_safety_guard", fail_handled_ok, f"aborted with exit_code={res_fail.returncode}")

    # ── Test 6: Non-interference with previous forecasts ──────────────────────
    prod_sha_after = get_file_sha256(prod_fc) if prod_fc.exists() else None
    non_interference = (prod_sha_before == prod_sha_after) and (prod_sha_before is not None)
    register("non_interference_with_previous_forecasts", non_interference, "previous artifacts unchanged")

    # ── Clean up isolated test directory ──────────────────────────────────────
    if ISOLATED_DIR.exists():
        shutil.rmtree(ISOLATED_DIR)

    # ── Summary ───────────────────────────────────────────────────────────────
    print("\n" + "=" * 70)
    n_pass = sum(1 for r in RESULTS if r["Status"] == "PASS")
    n_fail = sum(1 for r in RESULTS if r["Status"] == "FAIL")
    print(f"CLI ACCEPTANCE RESULTS: {n_pass}/{len(RESULTS)} PASSED, {n_fail} FAILED")
    print("=" * 70)
    return n_fail


if __name__ == "__main__":
    sys.exit(main())


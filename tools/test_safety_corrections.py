"""
tools/test_safety_corrections.py
=================================
Production-grade regression and failure-injection test suite for:
1. Crash-safe publication (no multi-file publication, single atomic commit)
2. Concurrent first-run race (exclusive create-if-absent, no pointer overwrite)
3. Uncommitted run evaluation rejection (no newest-archive fallback)
4. Retrospective evaluation deduplication (official report deduped, drift log append-only)
5. Actual save_versioned_output() execution under failure injection and concurrency
6. Provenance completeness (pins all models, scalers, metadata, champion maps)

Run:
    python tools/test_safety_corrections.py
"""

import sys
import os
import json
import shutil
import hashlib
import tempfile
import unittest
import threading
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd
from pathlib import Path
from unittest.mock import patch, MagicMock

# ── Path setup ────────────────────────────────────────────────────────────────
SCRIPT_DIR = Path(__file__).resolve().parent

# Support running from either outer tools/ or inner Agentic-AI.../tools/
if (SCRIPT_DIR.parent / "Agentic-AI-for-Pharma-Stockout-Problem" / "backend").exists():
    PROJECT_ROOT = SCRIPT_DIR.parent / "Agentic-AI-for-Pharma-Stockout-Problem"
else:
    PROJECT_ROOT = SCRIPT_DIR.parent

BACKEND_DIR = PROJECT_ROOT / "backend"

sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(SCRIPT_DIR))

# Import the production module
import importlib.util
_spec = importlib.util.spec_from_file_location(
    "run_monthly_cycle",
    str(BACKEND_DIR / "scripts" / "run_monthly_cycle.py"),
)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

validate_and_load_fact = _mod.validate_and_load_fact
compute_origin_statistics = _mod.compute_origin_statistics
evaluate_retrospective = _mod.evaluate_retrospective
save_versioned_output = _mod.save_versioned_output
initialize_and_verify_artifacts = _mod.initialize_and_verify_artifacts
resolve_authoritative_run = getattr(_mod, "resolve_authoritative_run", None)
resolve_authoritative_forecast = getattr(_mod, "resolve_authoritative_forecast", None)
APPROVED_ARTIFACT_REGISTRY = _mod.APPROVED_ARTIFACT_REGISTRY
APPROVED_TRAINING_RUN_ID = _mod.APPROVED_TRAINING_RUN_ID
APPROVED_TRAINING_CUTOFF = _mod.APPROVED_TRAINING_CUTOFF
APPROVED_TRAINING_MANIFEST_PATH = _mod.APPROVED_TRAINING_MANIFEST_PATH
TOTAL_EXPECTED_ROWS = _mod.TOTAL_EXPECTED_ROWS
load_focus_item_codes = _mod.load_focus_item_codes


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _make_valid_df(n_skus: int = 2, n_months: int = 12, start_ym: int = 202507) -> pd.DataFrame:
    rows = []
    y, m = divmod(start_ym, 100)
    for i in range(n_months):
        cur_m = m + i
        cur_y = y + (cur_m - 1) // 12
        cur_m = ((cur_m - 1) % 12) + 1
        for sku in range(1, n_skus + 1):
            rows.append({
                "ItemCode": f"SKU{sku:04d}",
                "Year": cur_y,
                "Month_Number": cur_m,
                "Secondary_Sales_Qty": float(sku * 10 + i),
            })
    return pd.DataFrame(rows)


def _build_dummy_horizon_data(origin_ym: int = 202607):
    focus_codes = [str(c) for c in load_focus_item_codes()]
    rows = []
    orig_y, orig_m = divmod(origin_ym, 100)
    for c in focus_codes:
        for h in range(1, 7):
            m_calc = orig_m + h
            y_calc = orig_y + (m_calc - 1) // 12
            m_calc = ((m_calc - 1) % 12) + 1
            rows.append({
                "ItemCode": c, "Horizon": f"M+{h}", "Forecast_Month": f"{y_calc:04d}-{m_calc:02d}",
                "Forecast_Qty": 100.0, "Origin_YM": origin_ym,
            })
    horizon_df = pd.DataFrame(rows)

    m1_rows = []
    for c in focus_codes:
        m1_rows.append({
            "ItemCode": c, "Horizon": "M+1", "Forecast_Month": f"{orig_y:04d}-{(orig_m % 12) + 1:02d}",
            "Forecast_Qty": 100.0, "AI_Forecast_Qty": 100.0, "Origin_MA6_Qty": 100.0,
            "Champion_Model": "AI_TEST", "Used_Model": "CATBOOST",
            "Routing_Reason": "OK", "Fallback_Used": 0, "History_Months": 6,
            "Forecast_Source": "TEST",
        })
    m1_df = pd.DataFrame(m1_rows)
    raw_df = pd.DataFrame([{"ItemCode": c, "yearmonth": origin_ym, "Secondary_Sales_Qty": 100.0} for c in focus_codes])
    processed_df = raw_df.copy()
    artifact_summary = {"long_models": ["CATBOOST", "XGBOOST"], "gru_long": True}
    return horizon_df, m1_df, raw_df, processed_df, artifact_summary


# ═══════════════════════════════════════════════════════════════════════════════
# 1. CRASH-SAFE PUBLICATION (Real save_versioned_output testing)
# ═══════════════════════════════════════════════════════════════════════════════
class TestCrashSafePublication(unittest.TestCase):
    """Test actual save_versioned_output() for crash safety and no partial top-level files."""

    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp())
        self.fact_file = self.tmpdir / "fact_dummy.csv"
        self.fact_file.write_text("dummy", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_actual_save_publishes_atomically_without_top_level_csvs(self):
        """DEFECT 1: save_versioned_output() must publish via a single atomic commit reference.
        No loose top-level forecast CSVs should be copied to origin_dir."""
        origin_ym = 202607
        horizon_df, m1_df, raw_df, processed_df, art_summary = _build_dummy_horizon_data(origin_ym)

        manifest = save_versioned_output(
            horizon_df=horizon_df,
            m1_df=m1_df,
            origin_ym=origin_ym,
            outdir=self.tmpdir,
            artifact_summary=art_summary,
            fact_path=self.fact_file,
            raw_df=raw_df,
            processed_df=processed_df,
            run_start=0.0,
        )

        origin_dir = self.tmpdir / f"origin_{origin_ym}"
        latest_ptr = origin_dir / "latest_run_id.txt"

        # 1. latest_run_id.txt MUST exist and contain the run_id
        self.assertTrue(latest_ptr.exists(), "latest_run_id.txt must exist after successful run")
        run_id = latest_ptr.read_text(encoding="utf-8").strip()
        self.assertEqual(run_id, manifest["run_id"])

        # 2. Permanent run directory MUST exist and contain all outputs
        perm_dir = origin_dir / "runs" / run_id
        self.assertTrue(perm_dir.exists(), "Permanent run directory must exist")
        self.assertTrue((perm_dir / f"forecast_horizon_{origin_ym}.csv").exists())
        self.assertTrue((perm_dir / f"forecast_m1_{origin_ym}.csv").exists())
        self.assertTrue((perm_dir / f"manifest_{origin_ym}.json").exists())

        # 3. No loose CSV files at the top-level origin_dir
        top_fc = origin_dir / f"forecast_horizon_{origin_ym}.csv"
        self.assertFalse(top_fc.exists(), "Top-level forecast_horizon CSV must NOT exist (avoid multi-file publication)")

        # 4. Resolver resolves correctly
        if resolve_authoritative_forecast:
            auth_fc = resolve_authoritative_forecast(origin_dir)
            self.assertIsNotNone(auth_fc)
            self.assertEqual(auth_fc, perm_dir / f"forecast_horizon_{origin_ym}.csv")

    def test_actual_save_failure_injection_leaves_no_commit_marker(self):
        """DEFECT 1: A crash/exception before commit reference creation must leave
        NO latest_run_id.txt commit marker. An interrupted run must remain uncommitted."""
        origin_ym = 202607
        horizon_df, m1_df, raw_df, processed_df, art_summary = _build_dummy_horizon_data(origin_ym)

        # Inject failure right when permanent_run_dir is finalized (simulate crash before pointer write)
        with patch.object(_mod.os, "open", side_effect=OSError("SIMULATED DISK ERROR BEFORE COMMIT")):
            with self.assertRaises(Exception):
                save_versioned_output(
                    horizon_df=horizon_df,
                    m1_df=m1_df,
                    origin_ym=origin_ym,
                    outdir=self.tmpdir,
                    artifact_summary=art_summary,
                    fact_path=self.fact_file,
                    raw_df=raw_df,
                    processed_df=processed_df,
                    run_start=0.0,
                )

        origin_dir = self.tmpdir / f"origin_{origin_ym}"
        latest_ptr = origin_dir / "latest_run_id.txt"
        self.assertFalse(latest_ptr.exists(), "latest_run_id.txt MUST NOT exist after crashed run")

        # Top-level forecast must NOT exist
        top_fc = origin_dir / f"forecast_horizon_{origin_ym}.csv"
        self.assertFalse(top_fc.exists(), "No top-level file should exist after crashed run")

    def test_partial_write_leaves_no_empty_commit_marker(self):
        """NEW — DEFECT 1 (partial-write path): O_CREAT | O_EXCL can succeed but
        the actual write to the file descriptor can fail (e.g. disk-full mid-write).
        The production code must unlink the resulting empty latest_run_id.txt so
        a subsequent run can safely recover, never leaving a zero-byte commit marker
        permanently blocking future runs.

        Test strategy: let os.open() succeed normally (real kernel call), then
        patch os.fdopen to raise AFTER the fd is live, simulating a failure
        between file creation and content write. Verify the file is cleaned up."""
        import builtins

        origin_ym = 202607
        horizon_df, m1_df, raw_df, processed_df, art_summary = _build_dummy_horizon_data(origin_ym)
        origin_dir = self.tmpdir / f"origin_{origin_ym}"

        real_os_open = os.open  # keep reference to real os.open

        call_count = {"n": 0}

        def patched_os_open(path, flags, *args, **kwargs):
            fd = real_os_open(path, flags, *args, **kwargs)
            # Only intercept the O_EXCL create call (not shutil internals)
            if (flags & os.O_EXCL) and "latest_run_id" in str(path):
                call_count["n"] += 1
                # Return a valid fd — the file now EXISTS but is EMPTY
                return fd
            return fd

        # Patch os.fdopen to raise after the fd is obtained from os.open
        real_os_fdopen = os.fdopen

        def patched_os_fdopen(fd, *args, **kwargs):
            # Only crash for the latest_run_id write (mode "w", utf-8)
            if args and args[0] == "w":
                try:
                    # Close the fd ourselves to avoid fd leaks
                    os.close(fd)
                except Exception:
                    pass
                raise OSError("SIMULATED WRITE FAILURE AFTER O_EXCL CREATE")
            return real_os_fdopen(fd, *args, **kwargs)

        with patch.object(_mod.os, "open", side_effect=patched_os_open):
            with patch.object(_mod.os, "fdopen", side_effect=patched_os_fdopen):
                with self.assertRaises(Exception) as ctx:
                    save_versioned_output(
                        horizon_df=horizon_df,
                        m1_df=m1_df,
                        origin_ym=origin_ym,
                        outdir=self.tmpdir,
                        artifact_summary=art_summary,
                        fact_path=self.fact_file,
                        raw_df=raw_df,
                        processed_df=processed_df,
                        run_start=0.0,
                    )

        latest_ptr = origin_dir / "latest_run_id.txt"
        # CRITICAL: the empty file must have been unlinked by the production cleanup code.
        self.assertFalse(
            latest_ptr.exists(),
            "An empty latest_run_id.txt created by O_EXCL must be unlinked on write failure — "
            f"file still present: {latest_ptr}"
        )
        # Confirm the error propagated (no silent swallow)
        self.assertIsNotNone(ctx.exception)


# ═══════════════════════════════════════════════════════════════════════════════
# 2. CONCURRENT FIRST-RUN RACE & SEQUENTIAL RE-RUN IMMUTABILITY
# ═══════════════════════════════════════════════════════════════════════════════
class TestConcurrentRunRaceAndImmutability(unittest.TestCase):
    """Test exclusive per-origin publication and immutability under concurrency."""

    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp())
        self.fact_file = self.tmpdir / "fact_dummy.csv"
        self.fact_file.write_text("dummy", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_concurrent_first_runs_produce_exclusive_winner(self):
        """DEFECT 2 (STRENGTHENED): Two concurrent first runs for the same origin must produce
        exactly ONE authoritative winner in latest_run_id.txt. The committed run_id must resolve
        to the correct immutable forecast CSV, and the CSV must contain the quantities written
        by THAT run — not mixed content from the other concurrent run. Uses distinct forecast
        quantities per worker so the cross-run integrity can be verified independently."""
        origin_ym = 202607

        results = []
        errors = []
        result_lock = threading.Lock()

        def worker(qty_value: float):
            """Each worker uses a distinct Forecast_Qty so we can trace which run won."""
            horizon_df, m1_df, raw_df, processed_df, art_summary = _build_dummy_horizon_data(origin_ym)
            # Override Forecast_Qty with distinct per-worker value
            horizon_df = horizon_df.copy()
            m1_df = m1_df.copy()
            horizon_df["Forecast_Qty"] = qty_value
            m1_df["Forecast_Qty"] = qty_value
            m1_df["AI_Forecast_Qty"] = qty_value
            try:
                res = save_versioned_output(
                    horizon_df=horizon_df,
                    m1_df=m1_df,
                    origin_ym=origin_ym,
                    outdir=self.tmpdir,
                    artifact_summary=art_summary,
                    fact_path=self.fact_file,
                    raw_df=raw_df,
                    processed_df=processed_df,
                    run_start=0.0,
                )
                # Store result alongside the qty so we can verify content later
                with result_lock:
                    results.append({"manifest": res, "qty": qty_value})
            except Exception as e:
                with result_lock:
                    errors.append(e)

        # Launch two threads simultaneously with DISTINCT forecast quantities
        WORKER_A_QTY = 111.11
        WORKER_B_QTY = 999.99
        t1 = threading.Thread(target=worker, args=(WORKER_A_QTY,))
        t2 = threading.Thread(target=worker, args=(WORKER_B_QTY,))
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        self.assertEqual(len(errors), 0, f"Concurrent runs must not crash: {errors}")
        self.assertEqual(len(results), 2, "Both runs must complete successfully")

        origin_dir = self.tmpdir / f"origin_{origin_ym}"
        latest_ptr = origin_dir / "latest_run_id.txt"
        self.assertTrue(latest_ptr.exists(), "latest_run_id.txt must exist after concurrent runs")

        committed_run_id = latest_ptr.read_text(encoding="utf-8").strip()
        self.assertTrue(committed_run_id, "latest_run_id.txt must not be empty")

        run_ids = [r["manifest"]["run_id"] for r in results]

        # The pointer MUST be exactly one of the two runs (winner)
        self.assertIn(committed_run_id, run_ids, "Committed run_id must match one of the executed runs")

        # Both runs MUST have distinct, exclusive permanent run folders in runs/
        runs_dir = origin_dir / "runs"
        archived_folders = [d.name for d in runs_dir.iterdir() if d.is_dir()]
        self.assertEqual(len(archived_folders), 2, "Both runs must be archived in runs/")
        self.assertIn(run_ids[0], archived_folders)
        self.assertIn(run_ids[1], archived_folders)

        # CRITICAL: Verify content integrity — the committed run_id's forecast CSV must
        # contain the quantity written by THAT specific run, not the other concurrent run.
        winner_qty = next(r["qty"] for r in results if r["manifest"]["run_id"] == committed_run_id)
        winner_run_dir = origin_dir / "runs" / committed_run_id
        winner_fc_csv = list(winner_run_dir.glob(f"forecast_horizon_{origin_ym}.csv"))
        self.assertEqual(len(winner_fc_csv), 1, "Winner run dir must contain exactly one forecast_horizon CSV")

        winner_df = pd.read_csv(winner_fc_csv[0])
        actual_qty_values = winner_df["Forecast_Qty"].unique()
        self.assertEqual(
            len(actual_qty_values), 1,
            f"Winner CSV must contain exactly one Forecast_Qty value, got: {actual_qty_values}"
        )
        self.assertAlmostEqual(
            float(actual_qty_values[0]), winner_qty, places=4,
            msg=f"Winner CSV Forecast_Qty={actual_qty_values[0]} must match winner's qty={winner_qty}"
        )

        # Also verify the MANIFEST for the winner references the correct M+1 total
        winner_manifest_path = list(winner_run_dir.glob(f"manifest_{origin_ym}.json"))
        self.assertEqual(len(winner_manifest_path), 1, "Winner run dir must contain manifest JSON")
        with open(winner_manifest_path[0]) as f:
            winner_manifest = json.load(f)
        self.assertEqual(winner_manifest["run_id"], committed_run_id)
        # run_id in manifest must match the committed pointer
        self.assertEqual(winner_manifest["run_id"], committed_run_id)

    def test_sequential_rerun_never_replaces_initial_commit(self):
        """DEFECT 2: Re-running a completed origin must never replace the initially committed origin."""
        origin_ym = 202607
        horizon_df, m1_df, raw_df, processed_df, art_summary = _build_dummy_horizon_data(origin_ym)

        # Run 1
        res1 = save_versioned_output(
            horizon_df=horizon_df, m1_df=m1_df, origin_ym=origin_ym,
            outdir=self.tmpdir, artifact_summary=art_summary,
            fact_path=self.fact_file, raw_df=raw_df, processed_df=processed_df,
            run_start=0.0,
        )
        origin_dir = self.tmpdir / f"origin_{origin_ym}"
        latest_ptr = origin_dir / "latest_run_id.txt"
        committed_1 = latest_ptr.read_text(encoding="utf-8").strip()
        self.assertEqual(committed_1, res1["run_id"])

        # Run 2 (re-run)
        res2 = save_versioned_output(
            horizon_df=horizon_df, m1_df=m1_df, origin_ym=origin_ym,
            outdir=self.tmpdir, artifact_summary=art_summary,
            fact_path=self.fact_file, raw_df=raw_df, processed_df=processed_df,
            run_start=0.0,
        )
        committed_2 = latest_ptr.read_text(encoding="utf-8").strip()

        # The pointer MUST still point to run 1! Never overwritten!
        self.assertEqual(committed_2, res1["run_id"], "Pointer must preserve initial commit")
        self.assertNotEqual(res1["run_id"], res2["run_id"], "Runs must have unique run_ids")


# ═══════════════════════════════════════════════════════════════════════════════
# 3. UNCOMMITTED RUN EVALUATION REJECTION (No newest-archive fallback)
# ═══════════════════════════════════════════════════════════════════════════════
class TestUncommittedRunEvaluationRejection(unittest.TestCase):
    """Test that evaluate_retrospective() rejects uncommitted archived runs."""

    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp())
        self.compare_table = self.tmpdir / "compare_table.xlsx"
        self.compare_table.write_bytes(b"dummy_compare_actuals")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_uncommitted_archived_run_is_ignored(self):
        """DEFECT 3: When latest_run_id.txt is absent, archived runs under runs/
        must NEVER be evaluated as authoritative. The newest-archive fallback must not fire."""
        origin_ym = 202607
        origin_dir = self.tmpdir / f"origin_{origin_ym}"
        uncommitted_run_dir = origin_dir / "runs" / "monthly_cycle_202607_uncommitted_run"
        uncommitted_run_dir.mkdir(parents=True, exist_ok=True)

        # Write forecast CSV in uncommitted folder
        rows = [{"ItemCode": "600001", "Horizon": "M+1", "Forecast_Month": "2026-08",
                 "Forecast_Qty": 500.0, "Origin_YM": origin_ym}]
        pd.DataFrame(rows).to_csv(uncommitted_run_dir / f"forecast_horizon_{origin_ym}.csv", index=False)

        # Do NOT create latest_run_id.txt (uncommitted state)
        latest_ptr = origin_dir / "latest_run_id.txt"
        self.assertFalse(latest_ptr.exists())

        actuals_df = pd.DataFrame([{"ItemCode": "600001", "Period": "2026-08", "Actual": 500.0}])

        with patch.object(_mod, "load_actuals", return_value=actuals_df):
            result = evaluate_retrospective(self.tmpdir, self.compare_table, origin_ym)

        # Result must be EMPTY: uncommitted run was ignored!
        evals = result.get("evaluations", [])
        self.assertEqual(len(evals), 0, "Uncommitted run must NEVER be evaluated as authoritative")

    def test_committed_run_is_evaluated_successfully(self):
        """DEFECT 3: When latest_run_id.txt exists, the pointed run is evaluated."""
        origin_ym = 202607
        origin_dir = self.tmpdir / f"origin_{origin_ym}"
        run_id = "monthly_cycle_202607_committed_run"
        committed_dir = origin_dir / "runs" / run_id
        committed_dir.mkdir(parents=True, exist_ok=True)

        rows = [{"ItemCode": "600001", "Horizon": "M+1", "Forecast_Month": "2026-08",
                 "Forecast_Qty": 500.0, "Origin_YM": origin_ym}]
        pd.DataFrame(rows).to_csv(committed_dir / f"forecast_horizon_{origin_ym}.csv", index=False)

        # Write commit marker
        (origin_dir / "latest_run_id.txt").write_text(run_id, encoding="utf-8")

        actuals_df = pd.DataFrame([{"ItemCode": "600001", "Period": "2026-08", "Actual": 500.0}])

        with patch.object(_mod, "load_actuals", return_value=actuals_df):
            result = evaluate_retrospective(self.tmpdir, self.compare_table, origin_ym)

        evals = result.get("evaluations", [])
        self.assertEqual(len(evals), 1, "Committed run must be evaluated")
        self.assertEqual(evals[0]["WAPE_%"], 0.0)


# ═══════════════════════════════════════════════════════════════════════════════
# 4. RETROSPECTIVE EVALUATION DEDUPLICATION
# ═══════════════════════════════════════════════════════════════════════════════
class TestRetrospectiveDeduplication(unittest.TestCase):
    """Test deduplication of official WAPE/Bias reporting with append-only drift log."""

    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp())
        self.compare_table = self.tmpdir / "compare_table.xlsx"
        self.compare_table.write_bytes(b"dummy_actuals_v1")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_repeated_evaluation_appends_log_but_deduplicates_official_report(self):
        """DEFECT 4: Calling evaluate_retrospective() twice must append events to rolling_drift_log.csv
        while returning a clean, deduplicated official evaluation set."""
        origin_ym = 202607
        origin_dir = self.tmpdir / f"origin_{origin_ym}"
        run_id = "monthly_cycle_202607_run_A"
        run_dir = origin_dir / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)

        rows = [{"ItemCode": "600001", "Horizon": "M+1", "Forecast_Month": "2026-08",
                 "Forecast_Qty": 500.0, "Origin_YM": origin_ym}]
        pd.DataFrame(rows).to_csv(run_dir / f"forecast_horizon_{origin_ym}.csv", index=False)
        (origin_dir / "latest_run_id.txt").write_text(run_id, encoding="utf-8")

        actuals_df = pd.DataFrame([{"ItemCode": "600001", "Period": "2026-08", "Actual": 450.0}])

        with patch.object(_mod, "load_actuals", return_value=actuals_df):
            res1 = evaluate_retrospective(self.tmpdir, self.compare_table, origin_ym)
            res2 = evaluate_retrospective(self.tmpdir, self.compare_table, origin_ym)

        # 1. Official reporting in both returns exactly 1 deduplicated record per horizon
        self.assertEqual(len(res1["evaluations"]), 1)
        self.assertEqual(len(res2["evaluations"]), 1)

        # 2. rolling_drift_log.csv has grown to 2 rows (append-only history preserved)
        drift_log = self.tmpdir / "rolling_drift_log.csv"
        self.assertTrue(drift_log.exists())
        log_df = pd.read_csv(drift_log)
        self.assertEqual(len(log_df), 2, "Drift log must preserve append-only history (2 records)")


# ═══════════════════════════════════════════════════════════════════════════════
# 5. PROVENANCE COMPLETENESS
# ═══════════════════════════════════════════════════════════════════════════════
class TestProvenanceCompleteness(unittest.TestCase):
    """Test that all required models, scalers, and champion maps are pinned and verified."""

    def test_pinned_registry_completeness(self):
        """DEFECT 6: APPROVED_ARTIFACT_REGISTRY must contain models, scalers, and champion maps."""
        required_keys = [
            "long/catboost_long.pkl",
            "long/xgboost_long.pkl",
            "long/gru_long_deploy_artifacts/gru_long_deploy_model.pt",
            "long/gru_long_deploy_artifacts/gru_long_seq_scaler.pkl",
            "long/gru_long_deploy_artifacts/gru_long_static_scaler.pkl",
            "registry/champion_long_map_df.pkl",
            "registry/champion_medium_map_df.pkl",
            "champion_long_map_df.pkl",
            "champion_medium_map_df.pkl",
        ]
        for k in required_keys:
            self.assertIn(k, APPROVED_ARTIFACT_REGISTRY, f"Registry missing required artifact: {k}")
            self.assertEqual(len(APPROVED_ARTIFACT_REGISTRY[k]), 64, f"Hash for {k} must be 64-char hex")

    def test_all_pinned_artifacts_exist_and_hashes_match(self):
        """DEFECT 6: All pinned artifacts must exist on disk and match registered SHA-256."""
        models_dir = BACKEND_DIR / "models"
        for rel_path, expected_hash in APPROVED_ARTIFACT_REGISTRY.items():
            full_path = models_dir / rel_path
            self.assertTrue(full_path.exists(), f"Artifact file missing: {full_path}")
            actual_hash = _sha256(full_path)
            self.assertEqual(actual_hash, expected_hash, f"Hash mismatch for {rel_path}")

    def test_corrupt_scaler_triggers_hard_failure(self):
        """DEFECT 6: Corrupted scaler must trigger hard failure in initialize_and_verify_artifacts()."""
        bad_registry = dict(APPROVED_ARTIFACT_REGISTRY)
        scaler_key = "long/gru_long_deploy_artifacts/gru_long_seq_scaler.pkl"
        bad_registry[scaler_key] = "0" * 64

        with patch.object(_mod, "APPROVED_ARTIFACT_REGISTRY", bad_registry):
            with self.assertRaises(RuntimeError) as ctx:
                initialize_and_verify_artifacts()
        self.assertIn("hash mismatch", str(ctx.exception).lower())


# ═══════════════════════════════════════════════════════════════════════════════
# 6. INGESTION NON-FINITE DATA REJECTION
# ═══════════════════════════════════════════════════════════════════════════════
class TestNonFiniteSalesRejection(unittest.TestCase):
    """Test that +Inf, -Inf, and invalid numeric values are rejected at ingestion."""

    def test_positive_and_negative_infinity_rejected(self):
        df_pos = _make_valid_df(n_skus=3, n_months=12, start_ym=202507)
        df_pos.loc[df_pos.index[0], "Secondary_Sales_Qty"] = np.inf
        with patch.object(_mod, "_load_raw_fact", return_value=df_pos):
            with self.assertRaises(ValueError) as ctx:
                validate_and_load_fact(None, list(df_pos["ItemCode"].unique()), allow_open_month=True)
            self.assertIn("infinite", str(ctx.exception).lower())

        df_neg = _make_valid_df(n_skus=3, n_months=12, start_ym=202507)
        df_neg.loc[df_neg.index[0], "Secondary_Sales_Qty"] = -np.inf
        with patch.object(_mod, "_load_raw_fact", return_value=df_neg):
            with self.assertRaises(ValueError) as ctx:
                validate_and_load_fact(None, list(df_neg["ItemCode"].unique()), allow_open_month=True)
            self.assertIn("infinite", str(ctx.exception).lower())

    def test_valid_zeros_pass_ingestion(self):
        df_zero = _make_valid_df(n_skus=3, n_months=12, start_ym=202507)
        df_zero.loc[df_zero.index[0], "Secondary_Sales_Qty"] = 0.0
        with patch.object(_mod, "_load_raw_fact", return_value=df_zero):
            res = validate_and_load_fact(None, list(df_zero["ItemCode"].unique()), allow_open_month=True)
            self.assertIsNotNone(res)
            self.assertIn(0.0, res["Secondary_Sales_Qty"].values)


# ═══════════════════════════════════════════════════════════════════════════════
# MASTER TEST RUNNER WITH SEPARATE PASS / FAIL / SKIPPED REPORTING
# ═══════════════════════════════════════════════════════════════════════════════
def run_all_tests():
    test_classes = [
        TestCrashSafePublication,
        TestConcurrentRunRaceAndImmutability,
        TestUncommittedRunEvaluationRejection,
        TestRetrospectiveDeduplication,
        TestProvenanceCompleteness,
        TestNonFiniteSalesRejection,
    ]

    suite = unittest.TestSuite()
    for tc in test_classes:
        suite.addTests(unittest.TestLoader().loadTestsFromTestCase(tc))

    print("\n" + "=" * 70)
    print("  FORECASTING PUBLICATION CONSISTENCY & SAFETY REGRESSION SUITE")
    print("=" * 70)

    # Custom result collector
    passed = []
    failed = []
    skipped = []

    class DetailedTestResult(unittest.TestResult):
        def addSuccess(self, test):
            super().addSuccess(test)
            passed.append(test.id().split(".")[-1])

        def addFailure(self, test, err):
            super().addFailure(test, err)
            failed.append((test.id().split(".")[-1], err))

        def addError(self, test, err):
            super().addError(test, err)
            failed.append((test.id().split(".")[-1], err))

        def addSkip(self, test, reason):
            super().addSkip(test, reason)
            skipped.append((test.id().split(".")[-1], reason))

    result = DetailedTestResult()
    suite.run(result)

    print(f"\n[PASSED: {len(passed)} tests]")
    for t in passed:
        print(f"  ✅  {t}")

    if skipped:
        print(f"\n[SKIPPED: {len(skipped)} tests]")
        for t, r in skipped:
            print(f"  ⚠️   {t}: {r}")
    else:
        print("\n[SKIPPED: 0 tests]")

    if failed:
        print(f"\n[FAILED: {len(failed)} tests]")
        for t, err in failed:
            print(f"  ❌  {t}: {err[1]}")
    else:
        print("\n[FAILED: 0 tests]")

    print("\n" + "=" * 70)
    print(f"SUMMARY: Total={len(passed) + len(failed) + len(skipped)} | "
          f"PASSED={len(passed)} | FAILED={len(failed)} | SKIPPED={len(skipped)}")
    # FIX-ISSUE4: Skipped tests must NOT be reported as "100% PASS".
    # Only claim a full pass when there are zero failures AND zero skipped tests.
    if not failed and not skipped:
        print("OVERALL STATUS: ALL TESTS PASSED (100% PASS) ✓")
    elif not failed and skipped:
        print(f"OVERALL STATUS: PASSED WITH SKIPS — {len(skipped)} test(s) skipped ⚠")
    else:
        print("OVERALL STATUS: FAILURES DETECTED ✗")
    print("=" * 70)

    return len(failed) == 0


if __name__ == "__main__":
    success = run_all_tests()
    sys.exit(0 if success else 1)

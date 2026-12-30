"""Survival Analysis Face Validity & Positive Control Gate (Pure NumPy + DuckDB, zero Pandas)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb
import numpy as np


def _standardized_mean_diff(x_a: np.ndarray, x_b: np.ndarray) -> float:
    a = x_a[~np.isnan(x_a)]
    b = x_b[~np.isnan(x_b)]
    if len(a) == 0 or len(b) == 0:
        return 0.0
    var_a = float(np.var(a, ddof=1)) if len(a) > 1 else 0.0
    var_b = float(np.var(b, ddof=1)) if len(b) > 1 else 0.0
    pooled = float(np.sqrt((var_a + var_b) / 2.0))
    if pooled < 1e-12:
        return 0.0 if abs(float(np.mean(a) - np.mean(b))) < 1e-12 else float("inf")
    return abs(float(np.mean(a) - np.mean(b))) / pooled


def _kaplan_meier_at(durations: np.ndarray, events: np.ndarray, horizon: float) -> float:
    if len(durations) == 0:
        return float("nan")
    order = np.argsort(durations)
    t = durations[order]
    e = events[order]
    surv = 1.0
    for ut in np.unique(t[(e == 1) & (t <= horizon)]):
        at_risk = int(np.sum(t >= ut))
        d = int(np.sum((t == ut) & (e == 1)))
        if at_risk > 0:
            surv *= 1.0 - (d / at_risk)
    return float(surv)


def _incidence_rate_ratio(
    dur_a: np.ndarray, ev_a: np.ndarray, dur_b: np.ndarray, ev_b: np.ndarray
) -> float | None:
    pt_a = float(np.sum(np.maximum(dur_a, 0.5)))
    pt_b = float(np.sum(np.maximum(dur_b, 0.5)))
    if pt_a <= 0 or pt_b <= 0:
        return None
    rate_a = float(np.sum(ev_a)) / pt_a
    rate_b = float(np.sum(ev_b)) / pt_b
    if rate_b <= 0:
        return None
    return rate_a / rate_b


def evaluate_tte_face_validity(
    con: duckdb.DuckDBPyConnection,
    cohort_parquet: Path,
    positive_control_parquet: Path | None = None,
) -> dict[str, Any]:
    """Run Track B Face Validity & Positive Control checks on TTE outputs."""
    checks: list[dict[str, Any]] = []
    if not cohort_parquet.exists():
        return {
            "passed": False,
            "checks": [{"id": "cohort_exists", "passed": False, "severity": "error", "detail": "Missing cohort parquet"}],
        }

    data = con.execute(f"SELECT * FROM read_parquet('{cohort_parquet.as_posix()}')").fetchnumpy()
    n_rows = len(next(iter(data.values()))) if data else 0
    if n_rows == 0:
        return {
            "passed": False,
            "checks": [{"id": "non_empty", "passed": False, "severity": "error", "detail": "Empty cohort"}],
        }

    # 1. Baseline clone covariate balance (SMD == 0.000 at time_zero)
    if "clone_arm" in data:
        arms_arr = np.asarray(data["clone_arm"], dtype=str)
        arms = sorted(set(arms_arr.tolist()))
        if len(arms) == 2:
            mask_a = arms_arr == arms[0]
            mask_b = arms_arr == arms[1]
            cov_cols = [
                c for c, arr in data.items()
                if c.startswith("cov_") and np.issubdtype(np.asarray(arr).dtype, np.number)
            ]
            max_smd = 0.0
            for col in cov_cols:
                vals = np.asarray(data[col], dtype=float)
                max_smd = max(max_smd, _standardized_mean_diff(vals[mask_a], vals[mask_b]))
            checks.append(
                {
                    "id": "clone_baseline_smd_zero",
                    "passed": max_smd < 1e-6,
                    "severity": "error",
                    "detail": f"Max baseline SMD across {len(cov_cols)} cov_* cols = {max_smd:.6f} (expected 0.000)",
                }
            )

            # 2. CCW Grace-period immortal-time sanity check
            if "followup_days" in data and "outcome_flag" in data:
                dur = np.asarray(data["followup_days"], dtype=float)
                ev = np.asarray(data["outcome_flag"], dtype=int)
                s_a_180 = _kaplan_meier_at(dur[mask_a], ev[mask_a], 180.0)
                s_b_180 = _kaplan_meier_at(dur[mask_b], ev[mask_b], 180.0)
                any_early = int(np.sum((dur <= 180) & (ev == 1)))
                immortal_pinning = any_early > 10 and (s_a_180 > 0.9999 or s_b_180 > 0.9999)
                checks.append(
                    {
                        "id": "ccw_no_immortal_time_pinning",
                        "passed": not immortal_pinning,
                        "severity": "error",
                        "detail": f"KM S(180d): {arms[0]}={s_a_180:.4f}, {arms[1]}={s_b_180:.4f} (early_events={any_early})",
                    }
                )

                # 3. Directional check: DIVERSIFY_180D vs STAY_SINGLE
                if "DIVERSIFY_180D" in arms and "STAY_SINGLE" in arms:
                    m_div = arms_arr == "DIVERSIFY_180D"
                    m_sng = arms_arr == "STAY_SINGLE"
                    irr = _incidence_rate_ratio(dur[m_div], ev[m_div], dur[m_sng], ev[m_sng])
                    checks.append(
                        {
                            "id": "market_survival_direction",
                            "passed": irr is not None and irr < 1.05,
                            "severity": "warning",
                            "detail": f"DIVERSIFY_180D vs STAY_SINGLE IRR={irr:.4f}" if irr is not None else "IRR undefined",
                        }
                    )

    # 4. Size-tier monotonicity check (higher prior obligation -> higher survival)
    if {"cov_prior_oblig_180d", "followup_days", "outcome_flag"}.issubset(data):
        oblig = np.nan_to_num(np.asarray(data["cov_prior_oblig_180d"], dtype=float), nan=0.0)
        dur = np.asarray(data["followup_days"], dtype=float)
        ev = np.asarray(data["outcome_flag"], dtype=int)
        if len(oblig) >= 30:
            q33, q66 = np.quantile(oblig, [0.33, 0.66])
            low_m = oblig <= q33
            high_m = oblig >= q66
            s_low = _kaplan_meier_at(dur[low_m], ev[low_m], 365.0)
            s_high = _kaplan_meier_at(dur[high_m], ev[high_m], 365.0)
            checks.append(
                {
                    "id": "size_tier_survival_monotonicity",
                    "passed": s_high >= s_low - 0.03,
                    "severity": "warning",
                    "detail": f"KM S(365d): high_tier={s_high:.4f} vs low_tier={s_low:.4f}",
                }
            )

    # 5. Auxiliary Positive Control (Cost-Plus vs FFP +25% cost overrun IRR > 1.0)
    if positive_control_parquet is not None and positive_control_parquet.exists():
        pc = con.execute(f"SELECT * FROM read_parquet('{positive_control_parquet.as_posix()}')").fetchnumpy()
        if {"pricing_group", "followup_days", "overrun_flag"}.issubset(pc):
            pg = np.asarray(pc["pricing_group"], dtype=str)
            pdur = np.asarray(pc["followup_days"], dtype=float)
            pev = np.asarray(pc["overrun_flag"], dtype=int)
            m_cp = pg == "COST_PLUS"
            m_ffp = pg == "FFP"
            irr_pc = _incidence_rate_ratio(pdur[m_cp], pev[m_cp], pdur[m_ffp], pev[m_ffp])
            checks.append(
                {
                    "id": "positive_control_cost_plus_overrun",
                    "passed": irr_pc is not None and irr_pc > 1.0,
                    "severity": "error",
                    "detail": f"Cost-Plus vs FFP +25% overrun IRR={irr_pc:.4f} (expected > 1.0)"
                    if irr_pc is not None
                    else "Positive control IRR undefined",
                }
            )

    error_failures = [c for c in checks if not c["passed"] and c.get("severity") == "error"]
    return {"passed": len(error_failures) == 0, "checks": checks}

"""Read-only, estimated powerlifting total from Hevy working sets."""
from __future__ import annotations

import pandas as pd
import numpy as np

LBS_PER_KG = 2.2046226218487757
GOAL_KG = 1000 / LBS_PER_KG
LIFTS = ("Squat", "Bench press", "Deadlift")
TARGETS = dict(zip(LIFTS, (155, 115, 185)))
ALIASES = {
    "barbell squat": "Squat", "squat (barbell)": "Squat",
    "barbell bench press": "Bench press", "bench press (barbell)": "Bench press",
    "barbell deadlift": "Deadlift", "deadlift (barbell)": "Deadlift",
}
COLS = ["lift", "start_time", "workout_id", "weight_kg", "reps", "e1rm_kg"]


def eligible_sets(frame: pd.DataFrame, *, include_high_reps: bool = False) -> pd.DataFrame:
    required = {"exercise_title", "start_time", "workout_id", "weight_kg", "reps", "set_type"}
    if not required.issubset(frame.columns):
        return pd.DataFrame(columns=COLS)
    f = frame.copy()
    f["lift"] = f["exercise_title"].astype("string").str.strip().str.lower().map(ALIASES)
    f["start_time"] = pd.to_datetime(f["start_time"], errors="coerce", utc=True)
    for col in ("weight_kg", "reps"):
        f[col] = pd.to_numeric(f[col], errors="coerce")
    valid = (
        f["lift"].notna() & f["start_time"].notna()
        & f["workout_id"].notna() & f["workout_id"].astype(str).str.strip().ne("")
        & np.isfinite(f["weight_kg"]) & np.isfinite(f["reps"])
        & f["weight_kg"].gt(0) & f["reps"].ge(1)
        & (True if include_high_reps else f["reps"].le(10))
        & f["reps"].mod(1).eq(0)
        & f["set_type"].astype("string").str.strip().str.lower().eq("normal")
    )
    f = f.loc[valid.fillna(False)].copy()
    f["e1rm_kg"] = f["weight_kg"] * (1 + f["reps"] / 30)
    f.loc[f["reps"].eq(1), "e1rm_kg"] = f.loc[f["reps"].eq(1), "weight_kg"]
    f.loc[f["reps"].gt(10), "e1rm_kg"] = np.nan
    return f[COLS].reset_index(drop=True)


def session_bests(sets: pd.DataFrame) -> pd.DataFrame:
    sets = sets[sets["e1rm_kg"].notna()]
    if sets.empty:
        return sets.copy()
    return (sets.sort_values(["e1rm_kg", "start_time"], ascending=False)
            .drop_duplicates(["workout_id", "lift"])
            .sort_values("start_time").reset_index(drop=True))


def summarize(sets: pd.DataFrame, now=None) -> pd.DataFrame:
    now = pd.Timestamp.now(tz="UTC") if now is None else pd.to_datetime(now, utc=True)
    sessions = session_bests(sets)
    rows = []
    for lift in LIFTS:
        f = sessions[sessions["lift"].eq(lift)]
        latest = f.iloc[-1] if not f.empty else None
        best = f.sort_values(["e1rm_kg", "start_time"], ascending=False).iloc[0] if not f.empty else None
        recent = f[f["start_time"].between(now - pd.Timedelta(days=90), now)]
        all_lift = sets[sets["lift"].eq(lift)]
        singles = all_lift[all_lift["reps"].eq(1)]
        candidates = singles if not singles.empty else all_lift
        demonstrated = candidates.sort_values(["weight_kg", "start_time"], ascending=False)
        demonstrated = demonstrated.iloc[0] if not demonstrated.empty else None
        rows.append({
            "demonstrated_kg": demonstrated["weight_kg"] if demonstrated is not None else np.nan,
            "demonstrated_date": demonstrated["start_time"] if demonstrated is not None else pd.NaT,
            "demonstrated_set": f"{demonstrated['weight_kg']:g} × {demonstrated['reps']:g}" if demonstrated is not None else "—",
            "demonstrated_basis": ("Recorded single" if demonstrated["reps"] == 1 else "Heaviest recorded set (lower bound)") if demonstrated is not None else "No data",
            "lift": lift,
            "latest_kg": latest["e1rm_kg"] if latest is not None else np.nan,
            "latest_date": latest["start_time"] if latest is not None else pd.NaT,
            "best_kg": best["e1rm_kg"] if best is not None else np.nan,
            "best_date": best["start_time"] if best is not None else pd.NaT,
            "best_set": f"{best['weight_kg']:g} × {best['reps']:g}" if best is not None else "—",
            "recent_best_kg": recent["e1rm_kg"].max(),
            "target_kg": TARGETS[lift],
        })
    return pd.DataFrame(rows)


def combined(summary: pd.DataFrame, column: str) -> float:
    return float(summary[column].sum(min_count=len(LIFTS)))


def logged_single_totals(sets: pd.DataFrame) -> pd.DataFrame:
    singles = sets[sets["reps"].eq(1)]
    if singles.empty:
        return pd.DataFrame(columns=["workout_id", "total_kg"])
    by_lift = singles.groupby(["workout_id", "lift"])["weight_kg"].max().unstack()
    return (by_lift.reindex(columns=LIFTS).sum(axis=1, min_count=3)
            .dropna().rename("total_kg").reset_index()
            .sort_values("total_kg", ascending=False))


def training_priorities(summary: pd.DataFrame, now=None) -> pd.DataFrame:
    """Historical gaps rank development; recent evidence flags reassessment."""
    now = pd.Timestamp.now(tz="UTC") if now is None else pd.to_datetime(now, utc=True)
    rows = summary.copy()
    rows["gap_kg"] = (rows["target_kg"] - rows["best_kg"]).clip(lower=0)
    rows["relative_gap"] = rows["gap_kg"] / rows["target_kg"]
    rows["progress_pct"] = 100 * rows["best_kg"] / rows["target_kg"]
    rows["record_age_days"] = (now - pd.to_datetime(rows["best_date"], utc=True)).dt.days
    rows["priority"] = "Maintain / confirm"
    missing = rows["best_kg"].isna()
    rows.loc[missing, "priority"] = "Establish baseline"
    gaps = rows.loc[rows["gap_kg"].gt(0)].sort_values("relative_gap", ascending=False)
    for i, index in enumerate(gaps.index):
        rows.loc[index, "priority"] = "Primary development" if i == 0 else "Secondary development"
    needs_recheck = (rows["record_age_days"].gt(90) | rows["recent_best_kg"].isna() |
                     rows["recent_best_kg"].lt(rows["best_kg"] * 0.9))
    rows.loc[~missing & rows["gap_kg"].eq(0) & needs_recheck, "priority"] = "Recover / reassess"
    rows["evidence"] = np.where(missing, "No estimate",
                         np.where(needs_recheck, "Historical peak; reassess current ability", "Recent supporting performance"))
    return rows.sort_values("relative_gap", ascending=False, na_position="last")


def render_powerlifting_club(frame: pd.DataFrame, body: pd.DataFrame, source: str) -> None:
    import streamlit as st

    st.subheader("1,000 lb club")
    st.caption("453.59237 kg required · 455 kg practical target · Source: " + source)
    st.caption("Estimates use normal barbell working sets of 1–10 reps (Epley; singles use actual load). Historical records cover loaded Hevy history only, not necessarily every lifetime workout.")
    sets = eligible_sets(frame, include_high_reps=True)
    if sets.empty:
        st.info("No eligible barbell sets available for the tracker.")
        return
    summary = summarize(sets)
    now = pd.Timestamp.now(tz="UTC")
    latest = summary["latest_date"].max()
    if pd.notna(latest):
        st.caption("Latest eligible estimate: " + latest.tz_convert("Europe/Berlin").strftime("%d %b %Y"))
    if summary["latest_date"].isna().any() or (now - summary["latest_date"]).gt(pd.Timedelta(days=30)).any():
        st.warning("One or more lifts are missing or over 30 days old. These estimates may not represent current strength. Check Hevy and refresh cached data.")
    cols = st.columns(2)
    for col, key, title in zip(cols, ("demonstrated_kg", "best_kg"),
                               ("Demonstrated strength — all history", "Theoretical 1RM — all history")):
        total = combined(summary, key)
        if np.isfinite(total):
            col.metric(title, f"{total * LBS_PER_KG:,.0f} lb")
            col.progress(min(1.0, total / GOAL_KG))
            col.caption(f"{total:.1f} kg · {total / GOAL_KG:.1%} · {max(0, GOAL_KG - total):.1f} kg remaining")
        else:
            col.metric(title, "Incomplete")
    st.caption("Demonstrated: heaviest recorded single, or heaviest completed normal set if no single exists. A fallback is a lower bound, not a tested maximum. Theoretical: best Epley estimate (1–10 reps), across all loaded history. Both totals may combine different dates.")
    table = summary.copy()
    table["potential_difference_kg"] = table["best_kg"] - table["demonstrated_kg"]
    for col in ("latest_date", "best_date", "demonstrated_date"):
        table[col] = pd.to_datetime(table[col], utc=True).dt.tz_convert("Europe/Berlin").dt.strftime("%Y-%m-%d")
    table["gap_to_target_kg"] = (table["target_kg"] - table["best_kg"]).clip(lower=0)
    st.subheader("What to work on next")
    for _, row in training_priorities(summary, now).iterrows():
        st.markdown(f"**{row['lift']} — {row['priority']}**")
        if pd.notna(row["best_kg"]):
            st.progress(min(1.0, max(0.0, row["best_kg"] / row["target_kg"])))
            st.caption(f"{row['best_kg']:.1f} / {row['target_kg']:g} kg estimated · {row['gap_kg']:.1f} kg remaining · {row['evidence']}")
        else:
            st.caption("No eligible estimate; establish a comfortable baseline.")
    st.caption("Priorities are informational, ranked by relative estimated target gap. Historical achievements do not expire. Reassess stale or unsupported estimates; do not infer readiness for heavy attempts from this ranking.")
    with st.expander("Recent training context"):
        cols = st.columns(2)
        for col, key, title in zip(cols, ("latest_kg", "recent_best_kg"), ("Latest per lift", "90-day best")):
            total = combined(summary, key)
            col.metric(title, f"{total * LBS_PER_KG:,.0f} lb" if np.isfinite(total) else "Incomplete")
        st.caption("Recent estimates reflect training sets, not necessarily maximum strength.")
    if {"date", "weight_kg"}.issubset(body.columns):
        weights = body[["date", "weight_kg"]].copy()
        weights["weight_kg"] = pd.to_numeric(weights["weight_kg"], errors="coerce")
        weights["date"] = pd.to_datetime(weights["date"], errors="coerce", utc=True)
        weights = weights[weights["date"].notna() & np.isfinite(weights["weight_kg"]) & weights["weight_kg"].gt(0)].sort_values("date")
        if not weights.empty:
            weight = weights.iloc[-1]
            table["latest_x_bw"] = table["latest_kg"] / weight["weight_kg"]
            table["target_x_bw"] = table["target_kg"] / weight["weight_kg"]
            st.caption(f"Body-weight ratios use latest Withings weight: {weight['weight_kg']:.1f} kg ({weight['date']:%Y-%m-%d}); not historical body weight.")
    primary_columns = ["lift", "demonstrated_kg", "best_kg", "target_kg"]
    st.dataframe(table[primary_columns].round(2).rename(columns={
        "lift": "Lift", "demonstrated_kg": "Lifted (kg)",
        "best_kg": "Est. 1RM (kg)", "target_kg": "Goal (kg)"
    }), hide_index=True, use_container_width=True)
    with st.expander("Record dates and details"):
        details = table[["lift", "demonstrated_set", "demonstrated_date",
                         "demonstrated_basis", "best_set", "best_date",
                         "potential_difference_kg", "gap_to_target_kg"]].rename(columns={
            "lift": "Lift", "demonstrated_set": "Recorded set",
            "demonstrated_date": "Recorded date", "demonstrated_basis": "Evidence",
            "best_set": "Estimate source", "best_date": "Estimate date",
            "potential_difference_kg": "Difference (kg)", "gap_to_target_kg": "Remaining (kg)"
        })
        st.dataframe(details.round(2), hide_index=True, use_container_width=True)
    with st.expander("Detailed recent estimates and bodyweight ratios"):
        recent_columns = {
            "lift": "Lift", "latest_kg": "Latest e1RM (kg)", "latest_date": "Latest date",
            "recent_best_kg": "90-day best (kg)", "latest_x_bw": "Latest × BW",
            "target_x_bw": "Goal × BW"
        }
        st.dataframe(table[[k for k in recent_columns if k in table.columns]].rename(
            columns=recent_columns).round(2), hide_index=True, use_container_width=True)
    singles = logged_single_totals(sets)
    if singles.empty:
        st.info("No workout contains logged normal singles for all three lifts.")
    else:
        single_total = singles.iloc[0]["total_kg"]
        st.metric("Best logged same-workout singles total", f"{single_total * LBS_PER_KG:,.1f} lb")
        st.caption("Logged singles only; depth, technique and competition rules are not independently verified.")
        if single_total >= GOAL_KG:
            st.success("1,000 lb recorded in one workout.")
    with st.expander("Target combinations"):
        inputs = st.columns(3)
        targets = [col.number_input(lift + " (kg)", min_value=0.0, max_value=500.0,
                                    value=float(TARGETS[lift]), step=2.5,
                                    key="club_target_" + lift)
                   for col, lift in zip(inputs, LIFTS)]
        target = sum(targets)
        st.metric("Planned total", f"{target:.1f} kg / {target * LBS_PER_KG:,.1f} lb")
        st.caption("Target reached" if target >= GOAL_KG else f"{GOAL_KG - target:.1f} kg remaining")

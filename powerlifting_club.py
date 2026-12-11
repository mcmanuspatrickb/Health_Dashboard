"""Read-only, estimated powerlifting total from Hevy working sets."""
from __future__ import annotations

import pandas as pd
import numpy as np

LBS_PER_KG = 2.2046226218487757
GOAL_KG = 1000 / LBS_PER_KG
LIFTS = ("Squat", "Bench press", "Deadlift")
TARGETS = dict(zip(LIFTS, (165, 105, 185)))
ALIASES = {
    "barbell squat": "Squat", "squat (barbell)": "Squat",
    "barbell bench press": "Bench press", "bench press (barbell)": "Bench press",
    "barbell deadlift": "Deadlift", "deadlift (barbell)": "Deadlift",
}
COLS = ["lift", "start_time", "workout_id", "weight_kg", "reps", "e1rm_kg"]


def eligible_sets(frame: pd.DataFrame) -> pd.DataFrame:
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
        & f["weight_kg"].gt(0) & f["reps"].between(1, 10)
        & f["reps"].mod(1).eq(0)
        & f["set_type"].astype("string").str.strip().str.lower().eq("normal")
    )
    f = f.loc[valid.fillna(False)].copy()
    f["e1rm_kg"] = f["weight_kg"] * (1 + f["reps"] / 30)
    f.loc[f["reps"].eq(1), "e1rm_kg"] = f.loc[f["reps"].eq(1), "weight_kg"]
    return f[COLS].reset_index(drop=True)


def session_bests(sets: pd.DataFrame) -> pd.DataFrame:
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
        rows.append({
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


def render_powerlifting_club(frame: pd.DataFrame, body: pd.DataFrame, source: str) -> None:
    import streamlit as st
    import plotly.express as px

    st.subheader("1,000 lb club")
    st.caption("453.59237 kg required · 455 kg practical target · Source: " + source)
    st.caption("Estimates use normal barbell working sets of 1–10 reps (Epley; singles use actual load). Historical records cover loaded Hevy history only, not necessarily every lifetime workout.")
    sets = eligible_sets(frame)
    if sets.empty:
        st.info("No eligible barbell sets available for the tracker.")
        return
    summary = summarize(sets)
    now = pd.Timestamp.now(tz="UTC")
    latest = summary["latest_date"].max()
    st.caption("Latest eligible workout: " + latest.tz_convert("Europe/Berlin").strftime("%d %b %Y"))
    if summary["latest_date"].isna().any() or (now - summary["latest_date"]).gt(pd.Timedelta(days=30)).any():
        st.warning("One or more lifts are missing or over 30 days old. These estimates may not represent current strength. Check Hevy and refresh cached data.")
    cols = st.columns(3)
    for col, key, title in zip(cols, ("latest_kg", "recent_best_kg", "best_kg"),
                               ("Latest per lift", "90-day best", "Loaded-history best")):
        total = combined(summary, key)
        if np.isfinite(total):
            col.metric(title, f"{total * LBS_PER_KG:,.0f} lb")
            col.progress(min(1.0, total / GOAL_KG))
            col.caption(f"{total:.1f} kg · {max(0, GOAL_KG - total):.1f} kg remaining")
        else:
            col.metric(title, "Incomplete")
    st.caption("Combined estimates may come from different days. They are not verified competition totals.")
    table = summary.copy()
    for col in ("latest_date", "best_date"):
        table[col] = pd.to_datetime(table[col], utc=True).dt.tz_convert("Europe/Berlin").dt.strftime("%Y-%m-%d")
    table["gap_to_target_kg"] = (table["target_kg"] - table["latest_kg"]).clip(lower=0)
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
    st.dataframe(table.round(2), hide_index=True, use_container_width=True)
    history = session_bests(sets)
    fig = px.line(history, x="start_time", y="e1rm_kg", color="lift", markers=True,
                  labels={"start_time": "Workout", "e1rm_kg": "Estimated 1RM (kg)", "lift": "Lift"})
    st.plotly_chart(fig, use_container_width=True)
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

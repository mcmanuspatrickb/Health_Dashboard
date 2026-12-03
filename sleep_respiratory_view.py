"""Dedicated on-demand Streamlit sleep and respiratory view."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from google_health_client import GoogleHealthClient
from sleep_respiratory_data import load_history, load_night, oxygen_minutes, THRESHOLDS
from sleep_oxygen_history_view import render_oxygen_history


@st.cache_data(ttl=3600, show_spinner=False)
def history(start, end):
    return load_history(GoogleHealthClient(), start, end)


@st.cache_data(ttl=3600, show_spinner=False)
def night(start, end):
    return load_night(GoogleHealthClient(), start, end)


def fmt(value, digits=1, suffix=""):
    return "—" if value is None or pd.isna(value) else f"{value:.{digits}f}{suffix}"


def chart(frame, fields, title, unit):
    fields = [f for f in fields if f in frame and frame[f].notna().any()]
    if not fields:
        return
    fig = go.Figure()
    for field in fields:
        fig.add_scatter(x=frame["date"], y=frame[field], name=field,
                        mode="lines+markers", connectgaps=False)
    fig.update_layout(title=title, yaxis_title=unit, hovermode="x unified")
    st.plotly_chart(fig, use_container_width=True)


def render_sleep_respiratory():
    st.header("Sleep & Respiratory Health")
    from cpap_prisma import render_cpap
    cpap = render_cpap()
    from cpap_mask_review import render_mask_review
    render_mask_review(cpap)
    from external_oximetry import render_oximeter, render_matched
    external = render_oximeter(cpap)
    st.divider()
    from fitbit_intraday_view import render_intraday_history
    render_intraday_history()
    st.divider()
    st.caption("Google Health wearable data • historical review, not continuous monitoring or a medical alarm.")
    st.info("Fitbit estimates cannot diagnose apnea or confirm that oxygen stayed safe. Missing samples are unknown; consult your sleep clinician about repeated low readings. Do not change CPAP therapy based on this dashboard.")
    days = st.selectbox("History (wake dates)", [7, 14, 30, 60, 90], index=2,
                        key="sleep_resp_days")
    today = datetime.now(ZoneInfo("Europe/Berlin")).date()
    start = today - timedelta(days=days - 1)
    end = today + timedelta(days=1)
    try:
        with st.spinner("Loading daily wearable sleep metrics"):
            frame, sessions, errors = history(start, end)
    except Exception:
        st.warning("Google Health connection unavailable. Check existing authorization and synchronization.")
        return
    if errors:
        st.warning("Some sources could not be loaded. Other sources remain visible.")
        st.json(errors)
    if frame.drop(columns=["date"]).notna().any().any():
        st.subheader("Nightly history")
        chart(frame, ["SpO2 daily average (%)", "SpO2 confidence lower (%)", "SpO2 confidence upper (%)"],
              "Daily oxygen summary (bounds are confidence limits, not extrema)", "%")
        chart(frame, ["Breaths/min"], "Average sleeping respiratory rate", "breaths/min")
        chart(frame, ["HRV (ms)", "Deep HRV (ms)"], "Heart rate variability", "ms")
        chart(frame, ["Resting HR (bpm)", "Non-REM HR (bpm)"], "Daily resting and non-REM heart rate", "bpm")
        chart(frame, ["Skin deviation (C)"], "Skin temperature relative to baseline", "°C")
        chart(frame, ["asleep_min", "awake_min", "deep_min", "rem_min", "light_min"], "Sleep duration and stages", "minutes")
        st.dataframe(frame, use_container_width=True, hide_index=True)
    else:
        st.info("No daily measurements returned for this date range.")
    st.caption("Google’s daily oxygen confidence limits are statistical bounds, not the lowest or highest readings. Google does not document the precise confidence level. Use observed minute-level readings to assess threshold crossings.")
    from cpap_cross_source import render_comparison
    render_comparison(cpap, frame)
    render_oxygen_history()
    st.subheader("Selected night: observed samples")
    if not sessions:
        st.info("No main sleep session with a valid timestamp interval. Minute-level analysis requires a recorded sleep session.")
        return
    by_date = {s["date"]: s for s in sessions}
    day = st.selectbox("Wake date", sorted(by_date, reverse=True), key="sleep_resp_night")
    session = by_date[day]
    a, z = session["start"], session["end"]
    st.caption(f"Recorded sleep-session window (UTC): {a:%Y-%m-%d %H:%M} to {z:%Y-%m-%d %H:%M}. Includes awake periods within the session.")
    try:
        with st.spinner("Loading selected night"):
            data, errors = night(a, z)
    except Exception:
        st.warning("Could not retrieve selected-night data.")
        return
    if errors:
        st.warning("Some selected-night metrics could not be loaded.")
        st.json(errors)
    oxygen = data.get("oxygen-saturation")
    if oxygen is not None:
        values, stats = oxygen_minutes(oxygen, a, z)
        from cpap_detail_alignment import render_aligned
        render_aligned(values, a, z)
        if external is not None:
            render_matched(external, values, a, z)
        c = st.columns(4)
        c[0].metric("Observed average", fmt(stats["mean"], suffix="%"))
        c[1].metric("Observed minimum", fmt(stats["min"], suffix="%"))
        c[2].metric("Observed maximum", fmt(stats["max"], suffix="%"))
        c[3].metric("Minute coverage", fmt(100 * stats["coverage"] if stats["coverage"] is not None else None, 0, "%"))
        st.caption(f"{stats['observed']} of {stats['expected']} minute buckets contain a valid oxygen sample. No interpolation across missing buckets.")
        if stats["observed"]:
            fig = go.Figure(go.Scatter(x=values.index, y=values, mode="lines+markers", connectgaps=False, name="Observed SpO2"))
            for threshold in THRESHOLDS:
                fig.add_hline(y=threshold, line_dash="dot", annotation_text=f"{threshold}%")
            fig.update_layout(title="Overnight oxygen saturation", xaxis_title="UTC", yaxis_title="SpO2 (%)")
            st.plotly_chart(fig, use_container_width=True)
            cols = st.columns(len(THRESHOLDS))
            for col, threshold in zip(cols, THRESHOLDS):
                col.metric(f"Minutes sampled < {threshold}%", stats[f"below_{threshold}"])
            st.caption("Counts are distinct observed one-minute buckets, not verified durations of hypoxemia. Threshold counts overlap.")
            if stats["below_90"]:
                st.warning("At least one observed minute is below 90%. Review with a clinician if recurrent or concerning; confirm with reliable medical equipment.")
        else:
            st.info("No valid oxygen samples returned for this night; low-oxygen time is unknown.")
    else:
        st.info("Oxygen samples unavailable; no threshold counts can be calculated.")
    hr = data.get("heart-rate")
    if hr is not None and not hr.empty:
        c = st.columns(3)
        for col, name, value in zip(c, ["Observed mean HR", "Observed minimum HR", "Observed maximum HR"],
                                    [hr.value.mean(), hr.value.min(), hr.value.max()]):
            col.metric(name, fmt(value, 0, " bpm"))
        # Markers only avoid implying continuous monitoring through missing intervals.
        fig = go.Figure(go.Scatter(x=hr.time, y=hr.value, mode="markers", marker=dict(size=3), name="Heart rate"))
        fig.update_layout(title="Overnight heart rate", xaxis_title="UTC", yaxis_title="bpm")
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("No overnight heart-rate samples available.")
    breath = data.get("respiratory-rate-sleep-summary")
    if breath:
        cols = st.columns(4)
        for col, stage in zip(cols, ("full", "deep", "light", "rem")):
            col.metric(f"{stage.title()} sleep breathing", fmt(breath.get(stage), suffix=" /min"))
    else:
        st.caption("No unambiguous stage-level respiratory summary available for this night.")
    st.caption("The dashboard cannot derive a clinical AHI, detect every apnea or send real-time oxygen alarms.")

"""Opt-in historical oxygen review in the existing Streamlit sleep section."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from google_health_client import GoogleHealthClient
from sleep_respiratory_data import THRESHOLDS
from sleep_oxygen_history import load_oxygen_history, numeric, period_summary, rolling_summary


@st.cache_data(ttl=3600, show_spinner=False)
def history_oxygen(start, end):
    return load_oxygen_history(GoogleHealthClient(), start, end)


def display_number(value, digits=1, suffix=""):
    return "—" if value is None or pd.isna(value) else f"{value:.{digits}f}{suffix}"


def render_oxygen_history():
    st.subheader("Long-term oxygen & sleep tracking")
    st.caption("Night = recorded primary sleep session, indexed by its local wake date. Counts refer to validated one-minute buckets within that session, including any awake periods.")
    days = st.selectbox("Historical lookback", [30, 90, 180, 365, 730, 1095, 1825],
                        index=0, format_func=lambda n: f"{n:,} days",
                        key="oxygen_history_days")
    st.caption("Choose 365 days for one year, or a longer range if older records exist. Queries run in bounded batches only after you enable retrieval. Missing readings are never assumed normal.")
    enabled = st.checkbox("Load historical oxygen measurements", value=False, key="oxygen_history_enabled")
    if not enabled:
        return
    today = datetime.now(ZoneInfo("Europe/Berlin")).date()
    start = today - timedelta(days=days - 1)
    end = today + timedelta(days=1)
    if st.button("Refresh historical measurements", key="oxygen_history_refresh"):
        history_oxygen.clear()
    try:
        with st.spinner("Retrieving historical sleep and validated oxygen measurements…"):
            frame, errors = history_oxygen(start, end)
    except Exception:
        st.warning("Historical request unavailable. Check authorization and connection.")
        return
    frame = numeric(frame)
    st.caption(f"Requested wake dates: {start} to {today}. Data availability depends on your account and synchronization.")
    if errors:
        for message in errors:
            st.warning(message)
    observed = frame.loc[frame["status"].eq("observed")]
    recorded = frame.loc[frame["sleep_hours"].notna()]
    cols = st.columns(3)
    cols[0].metric("Earliest observed oxygen date", str(observed["date"].min()) if len(observed) else "—")
    cols[1].metric("Nights with valid oxygen", f"{len(observed):,}")
    cols[2].metric("Nights with sleep duration", f"{len(recorded):,}")
    st.caption("The earliest date is within the requested range, not necessarily your oldest record. Failed or unattempted nights remain explicitly unknown.")
    minimum = st.slider("Minimum oxygen coverage for trend averages (%)", 0, 100, 70, 5,
                        key="oxygen_history_min_coverage")
    st.caption("70% is an adjustable data-quality convention, not a medical cutoff. The nightly table always includes low-coverage nights; averages use only nights meeting this setting. Sleep duration is averaged independently over all recorded nights.")
    summary = period_summary(frame, minimum)
    cols = st.columns(3)
    cols[0].metric("Mean nightly sleep", display_number(summary["avg_sleep_hours"], 2, " h"))
    cols[1].metric("Eligible oxygen nights", f"{summary['eligible_nights']} / {len(observed)}")
    cols[2].metric("Eligible minute coverage", display_number(summary["eligible_coverage_pct"], 1, "%"))
    cols = st.columns(4)
    for col, threshold in zip(cols, THRESHOLDS):
        col.metric(f"Mean min/night < {threshold}%", display_number(summary[f"avg_below_{threshold}"], 1))
        col.caption(f"{display_number(summary[f'pct_below_{threshold}'], 2, '%')} of eligible measured minutes")
    st.caption("Thresholds overlap: a reading below 88% also counts below 90%, 92% and 94%. These are observed minute buckets, not proven durations of hypoxemia. No estimate is made for unobserved minutes.")
    periods = sorted(set([n for n in (7, 30, 90, 365) if n <= days] + [days]))
    summaries = []
    for n in periods:
        item = period_summary(frame.tail(n), minimum)
        row = {"Days": n, "Sleep nights": item["sleep_nights"], "Oxygen nights": item["oxygen_nights"],
               "Eligible nights": item["eligible_nights"], "Mean sleep (h)": item["avg_sleep_hours"],
               "Matched sleep (h)": item["avg_matched_sleep_hours"],
               "Coverage (%)": item["eligible_coverage_pct"]}
        for t in THRESHOLDS:
            row[f"Mean min < {t}%"] = item[f"avg_below_{t}"]
            row[f"Measured % < {t}%"] = item[f"pct_below_{t}"]
        summaries.append(row)
    st.markdown("**Period averages**")
    st.dataframe(pd.DataFrame(summaries).round(2), hide_index=True, use_container_width=True)
    if len(observed):
        fig = go.Figure()
        for t in THRESHOLDS:
            fig.add_scatter(x=frame["date"], y=frame[f"below_{t}"], name=f"< {t}%",
                            mode="markers", marker=dict(size=4), connectgaps=False)
        fig.update_layout(title="Observed minutes below each threshold — all measured nights",
                          yaxis_title="Observed minute buckets", hovermode="x unified")
        st.plotly_chart(fig, use_container_width=True)
    window = st.selectbox("Rolling trend window", [7, 30, 90] if days >= 90 else [7, 30],
                          index=1, format_func=lambda n: f"{n} days", key="oxygen_history_rolling")
    trend = rolling_summary(frame, window, minimum)
    st.caption(f"Rolling averages require at least {(window + 1)//2} recorded nights (coverage-eligible for oxygen) in each {window}-calendar-day window.")
    if len(observed):
        fig = go.Figure()
        for t in THRESHOLDS:
            fig.add_scatter(x=trend["date"], y=trend[f"avg_below_{t}"], name=f"< {t}%",
                            mode="lines", connectgaps=False)
        fig.update_layout(title=f"{window}-day average observed minutes below oxygen thresholds",
                          yaxis_title="Minutes per eligible night", hovermode="x unified")
        st.plotly_chart(fig, use_container_width=True)
    if len(recorded):
        fig = go.Figure()
        fig.add_scatter(x=frame["date"], y=frame["sleep_hours"], name="Recorded sleep",
                        mode="markers", marker=dict(size=4))
        fig.add_scatter(x=trend["date"], y=trend["avg_sleep_hours"], name=f"{window}-day average",
                        mode="lines", connectgaps=False)
        fig.update_layout(title="Sleep duration", yaxis_title="Hours asleep", hovermode="x unified")
        st.plotly_chart(fig, use_container_width=True)
    st.markdown("**Night-by-night data**")
    labels = {"date": "Wake date", "sleep_hours": "Sleep (h)", "window_minutes": "Session minutes",
              "valid_minutes": "Valid oxygen minutes", "missing_minutes": "Missing minutes",
              "coverage_pct": "Coverage (%)", "observed_mean": "Observed average (%)",
              "observed_min": "Observed minimum (%)", "observed_max": "Observed maximum (%)",
              **{f"below_{t}": f"Minutes < {t}%" for t in THRESHOLDS}, "status": "Retrieval status"}
    table = frame.rename(columns=labels).sort_values("Wake date", ascending=False)
    st.dataframe(table.round(2), hide_index=True, use_container_width=True)
    st.download_button("Download nightly summary CSV", table.to_csv(index=False).encode("utf-8"),
                       file_name=f"sleep_oxygen_{start}_{today}.csv", mime="text/csv",
                       key="oxygen_history_export")

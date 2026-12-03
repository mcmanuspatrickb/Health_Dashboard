"""Session-only independent oximeter import and matched-minute comparison.

Canonical CSV: timestamp (ISO 8601 with explicit UTC offset), spo2 (percent),
optional pulse (bpm). Original vendor formats require separate validation.
"""
import io
import re
import pandas as pd

THRESHOLDS = (94, 92, 90, 88)
MAX_BYTES = 20 * 1024 * 1024
OFFSET = re.compile(r"(?:Z|[+-]\d{2}:\d{2})$", re.I)


def read_oximetry(raw):
    if len(raw) > MAX_BYTES:
        raise ValueError("CSV exceeds 20 MB")
    frame = pd.read_csv(io.BytesIO(raw), dtype={"timestamp": str})
    if not {"timestamp", "spo2"}.issubset(frame.columns) or frame.empty:
        raise ValueError("Expected timestamp and spo2 columns")
    stamp = frame["timestamp"].astype(str).str.strip()
    if not stamp.str.contains(OFFSET).all():
        raise ValueError("Timestamps must include Z or a UTC offset")
    time = pd.to_datetime(stamp, format="mixed", utc=True, errors="coerce")
    if time.isna().any():
        raise ValueError("Unparseable timestamp")
    spo2 = pd.to_numeric(frame["spo2"], errors="coerce")
    spo2 = spo2.where(spo2.between(1, 100))
    pulse = pd.to_numeric(frame["pulse"], errors="coerce") if "pulse" in frame else pd.Series(index=frame.index, dtype=float)
    pulse = pulse.where(pulse.between(1, 300))
    out = pd.DataFrame({"time": time, "spo2": spo2, "pulse": pulse})
    # Conflicting same-timestamp values are ambiguous rather than averaged.
    if out.groupby("time")[["spo2", "pulse"]].nunique().gt(1).any().any():
        raise ValueError("Conflicting duplicate timestamps")
    out = out.groupby("time", as_index=False).first().sort_values("time")
    if not out["spo2"].notna().any():
        raise ValueError("No valid oxygen readings")
    if out["time"].max() - out["time"].min() > pd.Timedelta(hours=36):
        raise ValueError("Import one recording at a time (maximum 36 hours)")
    return out


def minute_summary(samples, start=None, end=None):
    if start is None:
        start = samples["time"].min()
    if end is None:
        end = samples["time"].max() + pd.Timedelta(microseconds=1)
    if end <= start or end - start > pd.Timedelta(hours=36):
        raise ValueError("Invalid comparison window")
    grid = pd.date_range(start.floor("min"), end.ceil("min"), freq="min", inclusive="left")
    subset = samples.loc[(samples["time"] >= start) & (samples["time"] < end)]
    values = subset.groupby(subset["time"].dt.floor("min"))["spo2"].median().reindex(grid)
    obs = values.dropna()
    stats = {"observed": len(obs), "expected": len(grid),
             "coverage": len(obs) / len(grid) if len(grid) else None,
             "mean": obs.mean() if len(obs) else None,
             "sample_min": subset["spo2"].min() if len(obs) else None}
    for t in THRESHOLDS:
        stats[f"below_{t}"] = int((obs < t).sum()) if len(obs) else None
    return values, stats


def matched_minutes(external, fitbit):
    matched = pd.concat([external.rename("External oximeter"), fitbit.rename("Fitbit")], axis=1).dropna()
    if matched.empty:
        return matched, None, None
    diff = matched["External oximeter"] - matched["Fitbit"]
    return matched, diff.mean(), diff.abs().mean()


def render_oximeter(cpap=None):
    import streamlit as st
    import plotly.graph_objects as go
    st.subheader("Independent continuous oximeter")
    st.caption("Upload only your own recording in an access-controlled dashboard. Data remain session-only. This is a retrospective measurement comparison, not a medical alarm or a diagnostic test.")
    file = st.file_uploader("Canonical CSV: timestamp, spo2, optional pulse",
                            type=["csv"], key="external_ox_csv")
    if file is None:
        return None
    try:
        samples = read_oximetry(file.getvalue())
        minutes, stats = minute_summary(samples)
    except (ValueError, TypeError, UnicodeError, pd.errors.ParserError):
        st.error("Could not validate this CSV. Check timestamp offsets, percentage units and column names.")
        return None
    context = st.selectbox("Recorded therapy context (self-reported)",
        ["Unknown", "Prescribed CPAP used", "Partial CPAP use", "Clinician-directed recording without CPAP"],
        key="external_ox_context")
    st.caption("Therapy context is a label, not a treatment recommendation. A missing CPAP record never establishes non-use.")
    c = st.columns(3)
    c[0].metric("Mean minute SpO2", f"{stats['mean']:.1f}%")
    c[1].metric("Lowest valid sample", f"{stats['sample_min']:.1f}%")
    c[2].metric("Observed minute coverage", f"{stats['coverage']:.1%}")
    c = st.columns(4)
    for col, t in zip(c, THRESHOLDS):
        col.metric(f"Minute buckets < {t}%", stats[f"below_{t}"])
    st.caption("Counts use the median within each observed minute; they are not exact durations of low oxygen. Missing minutes remain unknown. Minimum can include artifact; review device signal quality.")
    fig = go.Figure(go.Scatter(x=minutes.index, y=minutes, mode="lines+markers", connectgaps=False))
    fig.update_layout(title="Independent oximeter — minute medians (UTC)", yaxis_title="SpO2 (%)")
    st.plotly_chart(fig, use_container_width=True)
    if cpap is not None and not cpap.empty:
        wake = samples["time"].max().tz_convert("Europe/Berlin").date()
        same = cpap.loc[cpap["date"].dt.date.eq(wake)]
        st.caption("Candidate CPAP daily record by local recording-end date; not proof of overlapping therapy timestamps.")
        if not same.empty:
            st.dataframe(same[["date", "therapy_hours", "AHI (derived)", "Pressure demand P90 (cmH2O)", "Leak P95 (L/min)"]], hide_index=True)
    return samples


def render_matched(samples, fitbit_minutes, start, end):
    import streamlit as st
    import plotly.graph_objects as go
    external, _ = minute_summary(samples, start, end)
    frame, bias, error = matched_minutes(external, fitbit_minutes)
    st.markdown("**Independent oximeter vs Fitbit: same UTC minute**")
    if frame.empty:
        st.info("No overlapping valid minute readings for the selected sleep session.")
        return
    st.write(f"{len(frame)} matched minutes; mean signed difference {bias:+.2f} percentage points; mean absolute difference {error:.2f} percentage points.")
    fig = go.Figure()
    for field in frame:
        # Keep all minute positions, with missing values left as gaps.
        y = frame[field].reindex(external.index)
        fig.add_scatter(x=y.index, y=y, name=field, mode="markers")
    fig.update_layout(yaxis_title="SpO2 (%)", xaxis_title="UTC")
    st.plotly_chart(fig, use_container_width=True)
    st.caption("Agreement does not establish accuracy: neither source is assumed to be a clinical reference.")

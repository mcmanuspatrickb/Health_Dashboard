"""Read-only local-date comparisons; no extrapolation or coaching effects."""
import pandas as pd


def normalized_days(frame):
    result = frame.copy()
    result["date"] = pd.to_datetime(result["date"], errors="coerce").dt.normalize()
    return result.dropna(subset=["date"])


def join_sources(cpap, wearable, scale=None):
    joined = normalized_days(cpap)
    if wearable is not None and not wearable.empty:
        fields = ["date", "SpO2 daily average (%)", "Breaths/min", "HRV (ms)", "asleep_min"]
        w = normalized_days(wearable[[f for f in fields if f in wearable]])
        joined = joined.merge(w, on="date", how="left", validate="one_to_one")
    if scale is not None and not scale.empty and "weight_kg" in scale:
        w = normalized_days(scale[["date", "weight_kg"]])
        w["weight_kg"] = pd.to_numeric(w["weight_kg"], errors="coerce")
        w = w[w["weight_kg"].gt(0)].groupby("date", as_index=False)["weight_kg"].median()
        joined = joined.merge(w, on="date", how="left", validate="one_to_one")
    return joined


def render_comparison(cpap, wearable):
    import streamlit as st
    import plotly.express as px
    if cpap is None or cpap.empty:
        return
    st.subheader("Cross-source respiratory trends")
    st.caption("CPAP noon-to-noon end-date labels and Fitbit wake dates are joined by local date only; timing overlap is not established. Weight uses the same local calendar day's median, with no interpolation. Associations do not demonstrate causality.")
    scale = None
    if st.checkbox("Include Withings weight for imported dates", key="cpap_join_weight"):
        from withings_bridge import load_withings_dashboard_measurements, build_withings_scale_sessions
        from datetime import datetime
        from zoneinfo import ZoneInfo
        days = max(1, (datetime.now(ZoneInfo("Europe/Berlin")).date() - cpap["date"].min().date()).days + 2)
        if days > 1825:
            st.caption("Weight lookback limited to 1,825 days.")
        try:
            scale = build_withings_scale_sessions(load_withings_dashboard_measurements(days=min(days, 1825)))
        except Exception:
            st.warning("Withings data unavailable; CPAP and Fitbit remain visible.")
    try:
        combined = join_sources(cpap, wearable, scale)
    except ValueError:
        st.warning("Date alignment is ambiguous; no cross-source comparison shown.")
        return
    for x, y in [("weight_kg", "AHI (derived)"),
                 ("weight_kg", "Pressure demand P90 (cmH2O)"),
                 ("SpO2 daily average (%)", "AHI (derived)"),
                 ("asleep_min", "therapy_hours")]:
        if not {x, y}.issubset(combined.columns):
            continue
        paired = combined[["date", x, y]].dropna()
        st.caption(f"{len(paired)} date-matched observations: {x} vs {y}.")
        if len(paired) >= 2:
            st.plotly_chart(px.scatter(paired, x=x, y=y, hover_data=["date"]), use_container_width=True)
    st.dataframe(combined.sort_values("date", ascending=False).round(2), hide_index=True)
    st.download_button("Download date-matched CPAP and wearable summary", combined.to_csv(index=False).encode(),
                       file_name="cpap_cross_source.csv", mime="text/csv", key="cpap_cross_source_export")

"""Session-only CPAP mask intervention and Fitbit nightly export comparisons."""
import io
import pandas as pd

THRESHOLDS = (94, 92, 90, 88)
COUNTS = [f"Minutes < {t}%" for t in THRESHOLDS]


def read_nightly(raw):
    if len(raw) > 5_000_000:
        raise ValueError("CSV exceeds limit")
    f = pd.read_csv(io.BytesIO(raw))
    cols = ["Wake date", "Session minutes", "Valid oxygen minutes", "Coverage (%)", *COUNTS]
    if not set(cols).issubset(f.columns) or f.empty:
        raise ValueError("Use nightly summary CSV, not period averages")
    f = f[cols].rename(columns={"Wake date": "date"})
    f["date"] = pd.to_datetime(f["date"], format="%Y-%m-%d", errors="raise")
    if f["date"].duplicated().any():
        raise ValueError("Duplicate wake dates")
    for col in cols[1:]:
        f[col] = pd.to_numeric(f[col], errors="raise")
    observed = f["Valid oxygen minutes"].gt(0)
    n = f.loc[observed, "Valid oxygen minutes"]
    expected = f.loc[observed, "Session minutes"]
    counts = f.loc[observed, COUNTS]
    if (expected < n).any() or (n % 1 != 0).any() or (expected % 1 != 0).any():
        raise ValueError("Invalid minute coverage")
    if counts.isna().any().any() or counts.lt(0).any().any() or counts.gt(n, axis=0).any().any() or (counts % 1 != 0).any().any():
        raise ValueError("Invalid threshold counts")
    if (counts.diff(axis=1).iloc[:, 1:] > 0).any().any():
        raise ValueError("Threshold counts must be nested")
    coverage = 100 * n / expected
    if ((coverage - f.loc[observed, "Coverage (%)"]).abs() > .02).any():
        raise ValueError("Coverage does not match valid minutes")
    f.loc[~observed, COUNTS] = float("nan")
    return f


def compare_periods(cpap, oxygen, change, window=28, minimum=50):
    if not 1 <= window <= 90 or not 0 <= minimum <= 100:
        raise ValueError("Invalid comparison parameters")
    change = pd.Timestamp(change).normalize()
    f = cpap.copy()
    f["date"] = pd.to_datetime(f["date"]).dt.normalize()
    if oxygen is not None:
        f = f.merge(oxygen, how="left", on="date", validate="one_to_one")
    rows = []
    for label, a, z in [("Before", change - pd.Timedelta(days=window), change),
                        ("After", change, change + pd.Timedelta(days=window))]:
        s = f.loc[f["date"].ge(a) & f["date"].lt(z)]
        used = s.loc[s["therapy_hours"].gt(0)]
        hours = used["therapy_hours"].sum()
        row = {"Period": label, "Start": a.date(), "End": (z-pd.Timedelta(days=1)).date(),
               "CPAP therapy days": len(used), "Mean therapy hours": used["therapy_hours"].mean(),
               "AHI (derived)": used["ahi_events"].sum()/hours if hours else None,
               "Mean high-leak share (%)": used["High leak histogram (%)"].mean(),
               "Median nightly P95 leak": used["Leak P95 (L/min)"].median()}
        if oxygen is not None:
            e = used.loc[used["Coverage (%)"].ge(minimum) & used["Valid oxygen minutes"].gt(0)]
            valid = e["Valid oxygen minutes"].sum()
            row["Eligible oxygen nights"] = len(e)
            row["Observed oxygen minutes"] = valid
            for t, col in zip(THRESHOLDS, COUNTS):
                row[f"Observed % < {t}%"] = 100*e[col].sum()/valid if valid else None
        rows.append(row)
    return pd.DataFrame(rows)


def render_mask_review(cpap):
    import streamlit as st
    import plotly.graph_objects as go
    st.subheader("Mask fit and oxygen: before/after review")
    if cpap is None or cpap.empty:
        st.caption("Import CPAP records above to enable this review.")
        return
    st.caption("Enter the first wake date after a mask refit, new cushion or mask replacement. This is observational, not a treatment experiment. Continue prescribed CPAP; do not change therapy settings here.")
    file = st.file_uploader("Optional Fitbit nightly summary CSV", type=["csv"], key="mask_nightly_csv")
    oxygen = None
    if file is not None:
        try:
            oxygen = read_nightly(file.getvalue())
        except (ValueError, TypeError, UnicodeError, pd.errors.ParserError):
            st.error("Invalid nightly summary. CPAP-only comparison remains available.")
    change = st.date_input("First wake date with revised mask", value=None, key="mask_change_date")
    notes = st.text_input("Mask model, size, cushion or fitting change (session only)", key="mask_change_note")
    window = st.selectbox("Calendar days either side", [7, 14, 28, 60, 90], index=2, key="mask_compare_window")
    coverage = st.slider("Minimum Fitbit coverage (%)", 0, 100, 50, 10, key="mask_compare_coverage")
    if change is None:
        return
    result = compare_periods(cpap, oxygen, change, window, coverage)
    st.dataframe(result.round(2), hide_index=True)
    st.caption("After period can be incomplete. Compare sample counts and coverage. Oxygen percentages use only observed minute buckets on eligible CPAP dates, not all sleep minutes. Date matches do not prove simultaneous use.")
    f = cpap.sort_values("date")
    fig = go.Figure(go.Scatter(x=f["date"], y=f["High leak histogram (%)"], mode="markers", name="High-leak share"))
    fig.add_vline(x=pd.Timestamp(change).timestamp()*1000, line_dash="dash")
    fig.update_layout(yaxis_title="High-leak histogram share (%)", title="Mask intervention timeline")
    st.plotly_chart(fig, use_container_width=True)
    st.download_button("Download mask comparison", result.to_csv(index=False).encode(), file_name="mask_comparison.csv", key="mask_compare_export")
    st.caption("Mask notes and CSV remain session-only; do not upload to a public or shared dashboard.")

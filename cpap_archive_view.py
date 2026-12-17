"""CPAP archive preview. No persistence or clinical interpretation."""
import io
import pandas as pd
import streamlit as st
from cpap_archive import inspect_archive

def render_cpap_archive():
    st.subheader("CPAP archive preview")
    st.caption("Read-only session inventory. Recording folder dates are not verified wake dates. No clinical metrics are calculated.")
    uploaded = st.file_uploader("CPAP SD card ZIP", type=["zip"], key="cpap_archive_zip")
    if uploaded is None:
        return
    if uploaded.size > 64 * 1024 * 1024:
        st.warning("Compressed archive exceeds 64 MiB preview limit.")
        return
    if not st.button("Inspect archive", key="cpap_inspect"):
        return
    try:
        rows = inspect_archive(io.BytesIO(uploaded.getvalue()))
    except Exception:
        st.warning("Archive could not be safely inspected.")
        return
    if not rows:
        st.info("No recognized session files.")
        return
    frame = pd.DataFrame(rows)
    st.metric("Paired recordings", int(frame.complete.sum()))
    st.metric("Recording dates", frame.recording_date.nunique())
    st.dataframe(frame[["recording_date", "session", "complete"]], hide_index=True)
    st.caption("Incomplete pairs are not treated as zero events. AHI, pressure and leakage remain unavailable pending validation.")

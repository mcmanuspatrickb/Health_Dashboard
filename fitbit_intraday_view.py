"""Owner-gated historical Fitbit export and opt-in private persistence."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import io
import zipfile

import streamlit as st
from cpap_private_storage import secret, owner_config
from fitbit_intraday_history import collect_history

KEY = "fitbit_intraday_result_v1"


def verified_owner():
    sub, issuer = secret("CPAP_OWNER_SUB"), secret("CPAP_OWNER_ISSUER")
    try:
        return bool(sub and issuer and st.user.is_logged_in
                    and st.user.get("sub") == sub and st.user.get("iss") == issuer)
    except Exception:
        return False


def export_zip(nights, points):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("fitbit_sleep_nights.csv", nights.to_csv(index=False))
        z.writestr("fitbit_timestamped_samples.csv", points.to_csv(index=False))
        z.writestr("README.txt", "All sample timestamps are UTC. Values are API estimates, not optical sensor signals. Nightly threshold counts use observed minute medians; missing data are not normal readings. Main sleep session only. Stage totals are not timestamped stage intervals.")
    return buffer.getvalue()


def render_intraday_history():
    st.subheader("Historical Fitbit timestamp export")
    st.caption("Separate from nightly summary: export original validated API timestamps and values for SpO2 and optional heart rate. No shared cache; retrieval is read-only.")
    if not verified_owner():
        st.session_state.pop(KEY, None)
        st.info("Timestamp export requires configured and verified owner authentication. The existing nightly oxygen summary remains available.")
        return
    today = datetime.now(ZoneInfo("Europe/Berlin")).date()
    dates = st.date_input("Wake-date range (inclusive, max 31 days)",
                          value=(today - timedelta(days=30), today - timedelta(days=1)),
                          max_value=today, key="fitbit_intraday_dates")
    include_hr = st.checkbox("Include timestamped heart-rate samples", value=False,
                             key="fitbit_intraday_hr")
    if st.button("Retrieve selected historical period", key="fitbit_intraday_fetch"):
        st.session_state.pop(KEY, None)
        if not isinstance(dates, (tuple, list)) or len(dates) != 2 or not 1 <= (dates[1] - dates[0]).days + 1 <= 31:
            st.error("Choose a complete range of 1–31 calendar days.")
            return
        from google_health_client import GoogleHealthClient
        try:
            with st.spinner("Retrieving historical sleep and timestamped samples in weekly batches"):
                nights, points, errors = collect_history(GoogleHealthClient(), dates[0], dates[1] + timedelta(days=1), include_hr)
            st.session_state[KEY] = (nights, points, errors, dates[0], dates[1])
        except Exception:
            st.error("Retrieval failed. Check Google Health authorization and retry a shorter range.")
            return
    result = st.session_state.get(KEY)
    if result is None:
        return
    nights, points, errors, start, end = result
    st.caption(f"Retrieved wake dates: {start} through {end}. Change the dates and retrieve again for another period.")
    if errors:
        for error in errors:
            st.warning(error)
    a, b, c = st.columns(3)
    a.metric("Nights with oxygen samples", int(nights["spo2_status"].eq("observed").sum()))
    b.metric("Oxygen timestamps", int(points["metric"].eq("spo2").sum()))
    c.metric("Heart-rate timestamps", int(points["metric"].eq("heart_rate").sum()))
    st.dataframe(nights, hide_index=True, use_container_width=True)
    st.download_button("Download timestamped Fitbit data (ZIP)", export_zip(nights, points),
                       file_name=f"fitbit_intraday_{start}_{end}.zip", mime="application/zip",
                       key="fitbit_intraday_download")
    if owner_config():
        if st.button("Save retrieved samples to private database", key="fitbit_intraday_save"):
            from fitbit_private_storage import save_history
            try:
                n, m = save_history(nights, points)
                st.success(f"Processed {n} sample keys and {m} nightly section keys. Repeated keys are updated only if values change.")
            except Exception:
                st.error("Private save failed; no successful import confirmed.")
    else:
        st.caption("Private storage is disabled. Download the ZIP to retain your data.")
    if st.button("Clear retrieved session data", key="fitbit_intraday_clear"):
        st.session_state.pop(KEY, None)
        st.rerun()

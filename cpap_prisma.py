"""Read-only prisma SMART (psstat v1.2.0) daily import; no server persistence.

Mapping cross-referenced against public format notes:
https://github.com/axt/prisma-smart-utils
https://github.com/ZacSadan/oscar-js
Rates are unrounded, device-derived event counts / therapy hours; not PSG AHI.
"""
import io
import json
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath

import pandas as pd

MAX_ARCHIVE = 100 * 1024 * 1024
MAX_STATS = 5 * 1024 * 1024
FIELDS = ("6", "16", "17", "18", "37", "38")


def integer(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("Invalid nonnegative statistic")
    return value


LEAK_BINS = (0, 2.5, 5, 7.5, 10, 12.5, 15, 17.5, 20, 25, 30, 35, 40, 45, 50, 60, 70, 80, 90, 100)
PRESSURE_BINS = tuple(4 + i * 0.5 for i in range(33))


def histogram_percentile(hist, bins, fraction):
    if not isinstance(hist, list) or len(hist) != len(bins):
        return None
    try:
        counts = [integer(v) for v in hist]
    except ValueError:
        return None
    total = sum(counts)
    if not total:
        return None
    cumulative = 0
    for value, count in zip(bins, counts):
        cumulative += count
        if cumulative >= total * fraction:
            return value


def histogram_metrics(day):
    leak, pressure = day.get("10"), day.get("21")
    # Binned estimates, independently documented by prisma-smart-utils.
    lp50 = histogram_percentile(leak, LEAK_BINS, .5)
    high = 100 * sum(leak[14:]) / sum(leak) if lp50 is not None else None
    return {
        "Leak P50 (L/min)": lp50,
        "Leak P95 (L/min)": histogram_percentile(leak, LEAK_BINS, .95),
        "High leak histogram (%)": high,
        "Pressure demand P50 (cmH2O)": histogram_percentile(pressure, PRESSURE_BINS, .5),
        "Pressure demand P90 (cmH2O)": histogram_percentile(pressure, PRESSURE_BINS, .9),
        "Pressure demand P95 (cmH2O)": histogram_percentile(pressure, PRESSURE_BINS, .95),
    }


def read_prisma(data):
    """Return one snapshot. Never extract archives or execute bundled files."""
    if len(data) > MAX_ARCHIVE:
        raise ValueError("Archive exceeds 100 MB")
    if data.startswith(b"PK"):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = [x for x in archive.infolist() if not x.is_dir()
                       and PurePosixPath(x.filename).name.lower() == "statistic.psstat"]
            if len(members) != 1 or members[0].file_size > MAX_STATS:
                raise ValueError("Expected one bounded statistic.psstat file")
            with archive.open(members[0]) as source:
                data = source.read(MAX_STATS + 1)
    if len(data) > MAX_STATS:
        raise ValueError("Statistics file too large")
    doc = json.loads(data)
    if doc.get("version") != "1.2.0" or doc.get("dev", {}).get("devid") != "0x92":
        raise ValueError("Unsupported statistics version or device")
    device = doc["dev"].get("sn")
    if not isinstance(device, str) or not device:
        raise ValueError("Missing device identity")
    snapshot = (int(doc["date"]), int(doc["hash"]))
    rows = {}
    for wrapper in doc["days"]:
        d = wrapper["day"]
        # Device timestamps are local wall-clock seconds; noon boundary.
        start = datetime.fromtimestamp(integer(d["5"]), tz=timezone.utc)
        therapy_day = (start - timedelta(hours=12)).date()
        if therapy_day in rows:
            raise ValueError("Duplicate therapy date inside snapshot")
        minutes, oa_total, ca_total, rera, oa, ca = (integer(d[k]) for k in FIELDS)
        if minutes > 1500 or oa > oa_total or ca > ca_total:
            raise ValueError("Inconsistent daily counts or therapy minutes")
        rows[therapy_day] = {
            "date": therapy_day + timedelta(days=1),
            "therapy_minutes": minutes,
            "obstructive_apneas": oa,
            "central_apneas": ca,
            "obstructive_hypopneas": oa_total - oa,
            "central_hypopneas": ca_total - ca,
            "rera": rera,
            "unclassified_apneas": integer(d.get("41", 0)),
            **histogram_metrics(d),
        }
    if not rows:
        raise ValueError("No therapy records")
    return device, snapshot, rows


def combine_snapshots(snapshots):
    """Newest snapshot wins for overlap; identical repeats are harmless."""
    if not snapshots:
        return pd.DataFrame()
    if len({s[0] for s in snapshots}) != 1:
        raise ValueError("Upload records from only one CPAP machine")
    combined = {}
    for _, stamp, rows in sorted(snapshots, key=lambda x: x[1]):
        for day, row in rows.items():
            previous = combined.get(day)
            if previous is not None and previous[0] == stamp and previous[1] != row:
                raise ValueError("Conflicting records with identical snapshot timestamp")
            combined[day] = (stamp, row)
    frame = pd.DataFrame([combined[d][1] for d in sorted(combined)])
    frame["date"] = pd.to_datetime(frame["date"])
    frame["therapy_hours"] = frame["therapy_minutes"] / 60
    frame["apnea_events"] = frame["obstructive_apneas"] + frame["central_apneas"] + frame["unclassified_apneas"]
    frame["hypopnea_events"] = frame["obstructive_hypopneas"] + frame["central_hypopneas"]
    frame["ahi_events"] = frame["apnea_events"] + frame["hypopnea_events"]
    hours = frame["therapy_hours"].where(frame["therapy_hours"] > 0)
    for count, rate in [("ahi_events", "AHI (derived)"), ("obstructive_apneas", "OAI"),
                        ("central_apneas", "CAI"), ("hypopnea_events", "HI"),
                        ("rera", "RERA index")]:
        frame[rate] = frame[count] / hours
    return frame


def period_summary(frame):
    used = frame.loc[frame["therapy_minutes"] > 0]
    hours = used["therapy_hours"].sum()
    return {
        "Recorded nights": len(frame),
        "Therapy nights": len(used),
        "Mean therapy hours": used["therapy_hours"].mean(),
        "AHI (derived)": used["ahi_events"].sum() / hours if hours else None,
        "OAI": used["obstructive_apneas"].sum() / hours if hours else None,
        "CAI": used["central_apneas"].sum() / hours if hours else None,
        "HI": used["hypopnea_events"].sum() / hours if hours else None,
        "Mean nightly P90 demand (cmH2O)": used["Pressure demand P90 (cmH2O)"].mean(),
        "Median nightly P95 leak (L/min)": used["Leak P95 (L/min)"].median(),
        "Mean nightly high leak bin share (%)": used["High leak histogram (%)"].mean(),
    }


def render_cpap():
    import streamlit as st
    import plotly.graph_objects as go

    st.subheader("CPAP therapy — SD card import")
    st.caption("Löwenstein prisma SMART daily summaries. Wake-date label = end of the device noon-to-noon therapy day, not measured sleep end. Rates use therapy time, not measured sleep time.")
    st.warning("Only upload medical data if you are using your own access-controlled dashboard. Uploads remain in your session unless you explicitly save daily summaries to configured owner-gated private storage. No records are written to the repository or shared cache. Keep your original ZIP backups.")
    files = st.file_uploader("Upload one or more dated CPAP ZIP backups or statistic.psstat files",
                             accept_multiple_files=True, key="prisma_cpap_upload")
    from cpap_private_storage import owner_config, load_saved, save_snapshots, pseudonymize
    cfg = owner_config()
    if not cfg:
        st.caption("Permanent storage is disabled until private database and verified owner authentication are configured.")
    load = st.checkbox("Include previously saved CPAP days", key="cpap_load_private") if cfg else False
    if len(files) > 60:
        st.warning("Select at most 60 archives per review.")
        return
    try:
        uploaded = [read_prisma(f.getvalue()) for f in files]
        if uploaded:
            combine_snapshots(uploaded)
    except (ValueError, KeyError, TypeError, OverflowError, OSError, zipfile.BadZipFile):
        st.error("Could not validate the uploaded snapshots. Use unmodified prisma SMART statistics or ZIP backups from one device.")
        return
    if cfg and uploaded and st.button("Save validated daily records to private database", key="cpap_save_private"):
        try:
            changed = save_snapshots(uploaded)
            st.success(f"Saved or updated {changed} therapy-day records. Identical and older records were skipped.")
        except Exception:
            st.error("Private save failed. No successful import was confirmed. Check private database configuration.")
    try:
        snapshots = uploaded
        if load:
            snapshots = pseudonymize(uploaded, cfg[1]) + load_saved()
        if not snapshots:
            return
        frame = combine_snapshots(snapshots)
    except Exception:
        st.error("Could not combine the selected records. Check storage configuration and use only one device.")
        return
    st.caption("Overlapping therapy days are deduplicated; the latest snapshot wins. Missing dates are unknown, not zero usage. These estimates are not a diagnostic sleep study or a reason to change prescribed pressure.")
    first, last = frame["date"].min(), frame["date"].max()
    c = st.columns(3)
    c[0].metric("Recorded nights", len(frame))
    c[1].metric("First wake-date label", first.strftime("%Y-%m-%d"))
    c[2].metric("Last wake-date label", last.strftime("%Y-%m-%d"))
    summaries = []
    for days in (7, 30, 90, 365):
        sub = frame[frame["date"] > last - pd.Timedelta(days=days)]
        summaries.append({"Calendar days": days, **period_summary(sub)})
    st.dataframe(pd.DataFrame(summaries).round(2), hide_index=True)
    st.caption("Periods end at the latest imported day. Rates are weighted by therapy hours; average usage is over recorded therapy nights. No missing day is imputed.")
    trend = frame.set_index("date").reindex(pd.date_range(first, last, freq="D"))
    window = st.selectbox("CPAP rolling trend", [7, 30, 90], index=1,
                          key="prisma_cpap_window")
    valid = trend["therapy_hours"].where(trend["therapy_hours"] > 0)
    denominator = valid.rolling(window, min_periods=(window + 1)//2).sum()
    trend["Rolling AHI (derived)"] = trend["ahi_events"].where(valid.notna()).rolling(
        window, min_periods=(window + 1)//2).sum() / denominator
    for fields, title, unit in [
        (["therapy_hours"], "CPAP use", "hours"),
        (["AHI (derived)", "Rolling AHI (derived)", "OAI", "CAI", "HI"], "Respiratory event indices", "events / therapy hour"),
        (["RERA index"], "Respiratory effort-related arousals", "events / therapy hour"),
        (["Pressure demand P50 (cmH2O)", "Pressure demand P90 (cmH2O)", "Pressure demand P95 (cmH2O)"], "Binned pressure demand estimates", "cmH2O"),
        (["Leak P50 (L/min)", "Leak P95 (L/min)"], "Binned leak estimates", "L/min"),
        (["High leak histogram (%)"], "Share of leak histogram in high bins", "%"),
    ]:
        fig = go.Figure()
        for field in fields:
            fig.add_scatter(x=trend.index, y=trend[field], name=field, mode="lines" if field.startswith("Rolling") else "markers", connectgaps=False)
        fig.update_layout(title=title, yaxis_title=unit, hovermode="x unified")
        st.plotly_chart(fig, use_container_width=True)
    st.dataframe(frame.sort_values("date", ascending=False).round(2), hide_index=True)
    st.download_button("Download CPAP daily summary (CSV)", frame.to_csv(index=False).encode(),
                       file_name="cpap_daily_summary.csv", mime="text/csv", key="prisma_cpap_export")
    st.caption("Pressure demand and leak percentiles are histogram-bin estimates, not exact measured percentiles. High leak is the device-format bin share (bins 14–19), not a universal clinical threshold. Detailed waveforms remain in the original ZIP backups.")
    return frame

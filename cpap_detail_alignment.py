"""Read-only detailed prisma session alignment, with explicit device-clock confirmation.

Public format reference: https://github.com/ZacSadan/oscar-js
No archive extraction, no clinical event re-scoring, no interpolation.
"""
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import PurePosixPath
import numpy as np
import pandas as pd

EVENTS = {101:"Obstructive apnea",102:"Central apnea",111:"Obstructive hypopnea",
          112:"Central hypopnea",121:"RERA",161:"Critical leak",330:"Large leak",
          306:"Mask off",307:"Mask on"}
LIMIT = 100 * 1024 * 1024


def waveform(raw, zone):
    if len(raw) < 256:
        raise ValueError("Incomplete waveform header")
    n = int(raw[252:256])
    header = int(raw[184:192])
    if not 1 <= n <= 64 or header != 256*(n+1) or len(raw) < header:
        raise ValueError("Invalid signal header")
    if float(raw[244:252]) != 1:
        raise ValueError("Unsupported record interval")
    wall = datetime.strptime(raw[168:184].decode(), "%d.%m.%y%H.%M.%S")
    start = pd.Timestamp(wall).tz_localize(zone, ambiguous="raise", nonexistent="raise").tz_convert("UTC")
    fields, pos = {}, 256
    for name, width in [("label",16),("transducer",80),("unit",8),("pmin",8),("pmax",8),
                        ("dmin",8),("dmax",8),("filter",80),("samples",8),("reserved",32)]:
        fields[name] = [raw[pos+i*width:pos+(i+1)*width].decode().strip() for i in range(n)]
        pos += n*width
    counts = [int(x) for x in fields["samples"]]
    widths = [{"#1":1,"#2":2}[x] for x in fields["reserved"]]
    if any(not 1 <= x <= 1000 for x in counts):
        raise ValueError("Invalid sample count")
    stride = sum(a*b for a,b in zip(counts,widths))
    size = len(raw)-header
    if not size or size%stride:
        raise ValueError("Incomplete waveform records")
    records = size//stride
    if records > 86400:
        raise ValueError("Unsupported recording length")
    output = {"time": pd.date_range(start, periods=records, freq="s")}
    offset = 0
    for i, label in enumerate(fields["label"]):
        width, count = widths[i], counts[i]
        if label in ("LeakFlowBreath","PressureMeasured"):
            lo, hi = int(fields["dmin"][i]), int(fields["dmax"][i])
            pmin, pmax = float(fields["pmin"][i]), float(fields["pmax"][i])
            expected = "l/min" if label == "LeakFlowBreath" else "hPa"
            if fields["unit"][i] != expected or hi <= lo:
                raise ValueError("Unsupported units or scale")
            dt = np.dtype(("<i" if lo < 0 else "<u")+str(width))
            data = np.ndarray((records,count), dtype=dt, buffer=raw, offset=header+offset,
                              strides=(stride,width)).astype(float)
            data[(data<lo)|(data>hi)] = np.nan
            values = np.median(data,axis=1)
            output[label] = pmin+(values-lo)*(pmax-pmin)/(hi-lo)
        offset += width*count
    if not {"LeakFlowBreath","PressureMeasured"}.issubset(output):
        raise ValueError("Required channels missing")
    return wall, start, records, pd.DataFrame(output)


def event_rows(raw, wall, start, records):
    if len(raw)>2_000_000 or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("Unsupported XML")
    marker = re.search(rb"<!-- started (\d+) -->",raw)
    if not marker:
        raise ValueError("Missing clock marker")
    marker_time = datetime.utcfromtimestamp(int(marker[1]))
    delta = (wall-marker_time).total_seconds()
    # Known device encodings: wall clock or wall clock shifted by 12 hours.
    if min(abs(delta),abs(delta-43200))>2:
        raise ValueError("Waveform/event clock discrepancy")
    result=[]
    for item in ET.fromstring(raw).findall("RespEvent"):
        ident=int(item.attrib["RespEventID"])
        if ident not in EVENTS:
            continue
        end, duration = int(item.attrib["EndTime"])/10, int(item.attrib["Duration"])/10
        if not 0 <= end <= records+2 or not 0 <= duration <= records+2:
            raise ValueError("Event outside session")
        result.append({"time":start+pd.Timedelta(seconds=end),
                       "event":EVENTS[ident],"duration_seconds":duration})
    return result


def read_details(data, zone="Europe/Berlin"):
    if len(data)>LIMIT:
        raise ValueError("Archive exceeds limit")
    waves, events, skipped=[],[],0
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names=z.namelist()
        if len(set(names))!=len(names):
            raise ValueError("Duplicate archive members")
        xmls=[n for n in names if re.fullmatch(r"event_\d+\.xml",PurePosixPath(n).name)]
        if len(xmls)>200:
            raise ValueError("Too many sessions")
        total=0
        for name in xmls:
            signal=str(PurePosixPath(name).with_name(PurePosixPath(name).name.replace("event_","signal_").replace(".xml",".wmedf")))
            try:
                sizes=[z.getinfo(n).file_size for n in (name,signal)]
                total+=sum(sizes)
                if total>LIMIT or sizes[0]>2_000_000 or sizes[1]>20_000_000:
                    raise ValueError("Archive expanded limit")
                wall,start,records,frame=waveform(z.read(signal),zone)
                found=event_rows(z.read(name),wall,start,records)
                waves.append(frame)
                events.extend(found)
            except Exception:
                skipped+=1
    w=pd.concat(waves,ignore_index=True) if waves else pd.DataFrame(columns=["time","LeakFlowBreath","PressureMeasured"])
    e=pd.DataFrame(events,columns=["time","event","duration_seconds"])
    return w,e,skipped,len(waves)


def render_aligned(fitbit, begin, end):
    import streamlit as st
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots
    st.subheader("Detailed CPAP and Fitbit timeline")
    st.caption("Provisional alignment. Confirm the machine clock was set to local German time on the recording dates. Do not interpret events if clocks were wrong or shifted during travel.")
    if not st.checkbox("Confirm CPAP clock was set to Europe/Berlin for these recordings",key="detail_clock"):
        return
    file=st.file_uploader("CPAP ZIP with detailed waveform and event files",type=["zip"],key="detail_cpap_zip")
    if file is None:
        return
    try:
        w,e,skipped,accepted=read_details(file.getvalue())
    except (ValueError,OSError,zipfile.BadZipFile):
        st.error("Detailed archive could not be validated.")
        return
    st.caption(f"{accepted} accepted sessions; {skipped} skipped (incomplete or unsupported).")
    w=w.loc[(w.time>=begin)&(w.time<end)] if not w.empty else w
    e=e.loc[(e.time>=begin)&(e.time<end)] if not e.empty else e
    if w.empty:
        st.info("No validated CPAP waveform overlaps this Fitbit sleep session.")
        return
    # Plot observed minute medians only. Duplicate/overlapping seconds are not additional coverage.
    w=w.groupby("time",as_index=False)[["LeakFlowBreath","PressureMeasured"]].median()
    minute=w.groupby(w.time.dt.floor("min"))[["LeakFlowBreath","PressureMeasured"]].median().reindex(fitbit.index)
    fig=make_subplots(rows=3,cols=1,shared_xaxes=True,vertical_spacing=.07)
    fig.add_trace(go.Scatter(x=fitbit.index,y=fitbit,mode="markers",name="Fitbit SpO2"),row=1,col=1)
    fig.add_trace(go.Scatter(x=minute.index,y=minute.LeakFlowBreath,mode="markers",name="Device leak signal"),row=2,col=1)
    fig.add_trace(go.Scatter(x=minute.index,y=minute.PressureMeasured,mode="markers",name="Measured pressure"),row=3,col=1)
    for name,g in e.groupby("event"):
        if name in ("Critical leak","Large leak","Obstructive apnea","Central apnea","Obstructive hypopnea","Central hypopnea","RERA"):
            fig.add_trace(go.Scatter(x=g.time,y=[0]*len(g),mode="markers",name=name,
                                    marker={"symbol":"line-ns-open","size":12}),row=2,col=1)
    fig.update_yaxes(title_text="SpO2 %",row=1,col=1)
    fig.update_yaxes(title_text="Leak (device scale)",row=2,col=1)
    fig.update_yaxes(title_text="Pressure hPa",row=3,col=1)
    fig.update_layout(height=720,hovermode="x unified")
    st.plotly_chart(fig,use_container_width=True)
    st.caption("Event markers indicate logged event end times. Leak signal scale has not been clinically calibrated. No interpolation or causal attribution. Fitbit readings are estimates; missing samples are unknown.")
    st.dataframe(e,hide_index=True)

#!/usr/bin/env python3
"""
K4 Beacon Sweep — a propagation snapshot from your own antennas.

Tunes your Elecraft K4/K4D VFO A to each beacon frequency in turn (correct
mode per beacon), records the peak S-meter reading over a dwell period
(default 45 s), then presents the sweep as a graph: peak S-meter per beacon,
grouped by band. Receive only — this program never transmits, and it puts
VFO A back exactly where it found it when it finishes (even if you stop it
with Ctrl+C).

Beacon list (researched 7 Dec 2026):
  * NCDXF/IARU International Beacon Project — 18 beacons worldwide rotating
    in 10 s slots on a 3-minute cycle (CW): 14.100, 18.110, 21.150,
    24.930, 28.200 MHz. A 45 s dwell hears 4–5 of the 18; use --full-ncdxf
    for a full 180 s cycle on those five frequencies.
  * Regional CW beacons receivable in the UK (10 m and 6 m clusters,
    GB3MCB/GB3RAL, DL0IGI, OY6BEC, LA5TEN, OH9TEN, PI7SIX, GB3MBA…).
  * DK0WCY on 3.579 MHz (CW, DARC; 80 m service 07:20–09:00 and
    16:00–19:00 German local time).
  * FT8 and WSPR watering holes on 80/40 m (and every other band) as
    activity indicators — IARU does not support beacons below 14 MHz, so
    on 80 m and 40 m these are the honest propagation yardsticks.
    Use --beacons-only to skip them.

Modes: CW beacons are measured in CW mode (400 Hz bandwidth); FT8/WSPR
indicators in DATA A (2.8 kHz). S-meter values are the K4's high-resolution
dBm reading (SMH); S9 = −73 dBm, 6 dB per S-unit.

Usage (Windows):
    py k4_beacon_sweep.py --host 192.168.1.50
    py k4_beacon_sweep.py --host 192.168.1.50 --dwell 45 --heading 240
    py k4_beacon_sweep.py --demo            (simulated radio preview)

Options:
    --host HOST     K4 IP address on your LAN (required unless --demo)
    --port PORT     9200 plain CAT (default) or 9205 remote (asks password)
    --dwell SEC     seconds per beacon (default 45)
    --full-ncdxf    180 s dwell on the five NCDXF frequencies (full cycle)
    --bands LIST    comma list, e.g. --bands 10,6,20 (default: all)
    --beacons-only  skip FT8/WSPR activity indicators
    --heading DEG   Yagi heading to record in the report
    --limit N       only sweep the first N entries (for a quick test)
    --demo          simulated K4D, no radio needed

Results are saved in the results folder as an HTML graph report plus CSV
and JSON, and the report opens in your browser. Requires Python 3.10+,
no third-party packages.
"""

import argparse
import csv
import getpass
import hashlib
import json
import math
import os
import random
import socket
import statistics
import struct
import sys
import time
import webbrowser

# --------------------------------------------------------------------------
# Beacon list: (band, freq MHz, mode, label, note, locator or None)
# mode: "CW" or "DATA" (FT8/WSPR indicator). Locator None = worldwide
# activity indicator (no single heading). Regional locators marked ~ are
# approximate to the town/region — plenty for Yagi headings.
# --------------------------------------------------------------------------

BEACONS = [
    ("80m", 3.5730, "DATA", "FT8 activity", "80 m FT8 watering hole", None),
    ("80m", 3.5790, "CW", "DK0WCY", "DARC beacon, Kiel — 80 m 07:20–09:00 & 16:00–19:00 DE local", "JO44VQ"),
    ("80m", 3.5926, "DATA", "WSPR activity", "80 m WSPR", None),
    ("40m", 7.0386, "DATA", "WSPR activity", "40 m WSPR", None),
    ("40m", 7.0740, "DATA", "FT8 activity", "40 m FT8 watering hole", None),
    ("20m", 14.0740, "DATA", "FT8 activity", "20 m FT8 watering hole", None),
    ("20m", 14.0956, "DATA", "WSPR activity", "20 m WSPR", None),
    ("20m", 14.1000, "CW", "NCDXF IBP", "18 world beacons rotating, 3-min cycle", "NCDXF"),
    ("17m", 18.1000, "DATA", "FT8 activity", "17 m FT8 watering hole", None),
    ("17m", 18.1046, "DATA", "WSPR activity", "17 m WSPR", None),
    ("17m", 18.1100, "CW", "NCDXF IBP", "18 world beacons rotating, 3-min cycle", "NCDXF"),
    ("15m", 21.0740, "DATA", "FT8 activity", "15 m FT8 watering hole", None),
    ("15m", 21.0946, "DATA", "WSPR activity", "15 m WSPR", None),
    ("15m", 21.1500, "CW", "NCDXF IBP", "18 world beacons rotating, 3-min cycle", "NCDXF"),
    ("12m", 24.9150, "DATA", "FT8 activity", "12 m FT8 watering hole", None),
    ("12m", 24.9246, "DATA", "WSPR activity", "12 m WSPR", None),
    ("12m", 24.9300, "CW", "NCDXF IBP", "18 world beacons rotating, 3-min cycle", "NCDXF"),
    ("10m", 28.0740, "DATA", "FT8 activity", "10 m FT8 watering hole", None),
    ("10m", 28.1246, "DATA", "WSPR activity", "10 m WSPR", None),
    ("10m", 28.2000, "CW", "NCDXF IBP", "18 world beacons rotating, 3-min cycle", "NCDXF"),
    ("10m", 28.2040, "CW", "DL0IGI", "Germany (DARC), ~50 W", "JN57"),
    ("10m", 28.2150, "CW", "GB3MCB / GB3RAL", "Cornwall / RAL Oxfordshire", "IO70OJ"),
    ("10m", 28.2200, "CW", "5B4CY", "Cyprus", "KM64PT"),
    ("10m", 28.2350, "CW", "OY6BEC", "Faroe Islands", "IP62MB"),
    ("10m", 28.2370, "CW", "LA5TEN", "Oslo, Norway", "JO59"),
    ("10m", 28.2490, "CW", "OK1AR", "Czechia", "JO70"),
    ("10m", 28.2650, "CW", "OH9TEN", "Finland", "KP36"),
    ("6m", 50.0020, "CW", "GB3RMK", "Scotland (SBP, timed minutes, CW/PI4)", "IO77RM"),
    ("6m", 50.0040, "CW", "GB3NGI", "Northern Ireland (SBP, timed minutes, CW/PI4)", "IO65VB"),
    ("6m", 50.0050, "CW", "GB3MCB", "Cornwall (SBP, timed minutes, CW/PI4)", "IO70OJ"),
    ("6m", 50.0160, "CW", "GB3BAA", "England", "IO91PS"),
    ("6m", 50.0500, "CW", "GB3RAL", "RAL Oxfordshire", "IO91"),
    ("6m", 50.2930, "DATA", "WSPR activity", "6 m WSPR", None),
    ("6m", 50.3130, "DATA", "FT8 activity", "6 m FT8 watering hole", None),
    ("6m", 50.4080, "CW", "GB3MBA", "UK meteor beacon, ~80 W CW", "IO93JC"),
    ("6m", 50.4250, "CW", "PI7SIX", "Rotterdam, Netherlands", "JO21FV"),
    ("6m", 50.4430, "CW", "GB3MCB SBP2", "Cornwall SBP second frequency (CW/PI4)", "IO70OJ"),
]

# The 18 NCDXF/IARU beacons: callsign, site, grid square (NCDXF, Jan 2024).
NCDXF_BEACONS = [
    ("4U1UN", "New York City", "FN30AS"), ("VE8AT", "Inuvik, Canada", "CP38GH"),
    ("W6WX", "California", "CM97BD"), ("KH6RS", "Maui, Hawaii", "BL10TS"),
    ("ZL6B", "Masterton, NZ", "RE78TW"), ("VK6RBP", "Perth, Australia", "OF87AV"),
    ("JA2IGY", "Mt Asama, Japan", "PM84JK"), ("RR9O", "Novosibirsk", "NO14KX"),
    ("VR2B", "Hong Kong", "OL72BG"), ("4S7B", "Colombo, Sri Lanka", "MJ96WV"),
    ("ZS6DN", "Pretoria", "KG44DC"), ("5Z4B", "Nairobi, Kenya", "KI88KS"),
    ("4X6TU", "Tel Aviv", "KM72JB"), ("OH2B", "Lohja, Finland", "KP20EH"),
    ("CS3B", "Madeira", "IM12OR"), ("LU4AA", "Buenos Aires", "GF05TJ"),
    ("OA4B", "Lima, Peru", "FH17MW"), ("YV5B", "Caracas", "FJ69CC"),
]

# Heading sectors used by --guided / --sector (degrees true).
SECTORS = [("NE", 20, 120), ("S", 120, 200), ("SW", 200, 275), ("NW", 275, 380)]


def locator_to_latlon(loc):
    loc = loc.strip().upper()
    lon = (ord(loc[0]) - 65) * 20 - 180 + int(loc[2]) * 2
    lat = (ord(loc[1]) - 65) * 10 - 90 + int(loc[3]) * 1
    if len(loc) >= 6:
        lon += (ord(loc[4]) - 65) * (5 / 60) + 2.5 / 60
        lat += (ord(loc[5]) - 65) * (2.5 / 60) + 1.25 / 60
    else:
        lon += 1
        lat += 0.5
    return lat, lon


def bearing_distance(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    brg = (math.degrees(math.atan2(y, x)) + 360) % 360
    cosc = math.sin(p1) * math.sin(p2) + math.cos(p1) * math.cos(p2) * math.cos(dl)
    dist = 6371 * math.acos(max(-1, min(1, cosc)))
    return brg, dist


def sector_of(brg):
    b = brg % 360
    for name, lo, hi in SECTORS:
        if lo <= (b if b >= 20 else b + 360) < hi or (name == "NW" and b < 20):
            return name
    return "NW"


def entry_bearing(entry, home):
    """(bearing, distance_km, sector) for a beacon entry, or (None,None,'omni')."""
    loc = entry[5]
    if loc is None:
        return None, None, "omni"
    if loc == "NCDXF":
        return None, None, "ncdxf"
    lat, lon = locator_to_latlon(loc)
    brg, dist = bearing_distance(home[0], home[1], lat, lon)
    return brg, dist, sector_of(brg)


def ncdxf_clusters(home):
    """Group the 18 NCDXF beacons into heading sectors with a beam heading each."""
    groups = {}
    for call, site, grid in NCDXF_BEACONS:
        lat, lon = locator_to_latlon(grid)
        brg, dist = bearing_distance(home[0], home[1], lat, lon)
        groups.setdefault(sector_of(brg), []).append((call, site, brg, dist))
    out = {}
    for sec, items in groups.items():
        brgs = sorted(i[2] for i in items)
        mid = brgs[len(brgs) // 2]
        out[sec] = {"heading": round(mid), "beacons": items}
    return out

S9_DBM = -73.0


def s_text(dbm):
    if dbm is None:
        return "—"
    s = 9 + (dbm - S9_DBM) / 6.0
    if s >= 9:
        return f"S9+{dbm - S9_DBM:.0f}"
    return f"S{max(0, round(s))}"


# --------------------------------------------------------------------------
# K4 link (plain CAT 9200 or framed remote 9205)
# --------------------------------------------------------------------------

class K4:
    def __init__(self, host, port, password=None):
        self.host, self.port = host, port
        self.framed = port == 9205
        self.password = password
        self.sock = None
        self.buf = b""
        self.cat_buf = b""
        self.resps = []

    def connect(self):
        self.sock = socket.create_connection((self.host, self.port), timeout=6)
        if self.framed:
            digest = hashlib.sha384(self.password.encode("utf-8")).hexdigest().encode()
            self.sock.sendall(digest)
            self.sock.settimeout(5)
            deadline = time.time() + 5
            authed = False
            while time.time() < deadline and not authed:
                data = self.sock.recv(4096)
                if not data:
                    break
                frames, self.buf = self._read_frames(self.buf + data)
                if frames:
                    authed = True
            if not authed:
                raise ConnectionError("K4 did not accept the password")
            for c in ("RDY", "K41", "ER1"):
                self.send(c)
                time.sleep(0.05)
        else:
            self.send("K41")
            time.sleep(0.05)
        self.sock.settimeout(0.3)

    def _frame(self, payload: bytes) -> bytes:
        body = b"\x00\x00\x00" + payload
        return b"\xfe\xfd\xfc\xfb" + struct.pack(">I", len(body)) + body + b"\xfb\xfc\xfd\xfe"

    def _read_frames(self, buf):
        out = []
        while True:
            i = buf.find(b"\xfe\xfd\xfc\xfb")
            if i < 0 or len(buf) < i + 8:
                return out, buf
            ln = struct.unpack(">I", buf[i + 4:i + 8])[0]
            if len(buf) < i + 8 + ln + 4:
                return out, buf
            payload = buf[i + 8:i + 8 + ln]
            buf = buf[i + 8 + ln + 4:]
            out.append(payload[3:] if len(payload) >= 4 and payload[0] == 0 else b"")

    def send(self, cmd):
        data = (cmd + ";").encode()
        self.sock.sendall(self._frame(data) if self.framed else data)

    def _pump(self):
        try:
            data = self.sock.recv(8192)
        except socket.timeout:
            return
        if not data:
            raise ConnectionError("K4 closed the connection")
        if self.framed:
            frames, self.buf = self._read_frames(self.buf + data)
            for f in frames:
                if f:
                    self.cat_buf += f
        else:
            self.cat_buf += data
        while b";" in self.cat_buf:
            chunk, self.cat_buf = self.cat_buf.split(b";", 1)
            self.resps.append(chunk.decode("ascii", "ignore").strip())

    def query(self, cmd, timeout=2.0):
        """Send a GET, return its RESP payload (without prefix) or None."""
        prefix = cmd.rstrip(";")
        self.send(prefix)
        deadline = time.time() + timeout
        while time.time() < deadline:
            for i, r in enumerate(self.resps):
                if r.startswith(prefix) and not r.endswith("?"):
                    del self.resps[i]
                    return r[len(prefix):]
            self._pump()
        return None

    def smh(self):
        v = self.query("SMH", timeout=0.6)
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    def transmitting(self):
        return self.query("TQ", timeout=1.0) == "1"

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass

    def reconnect(self):
        """Re-establish the connection after a drop (same host/port/password)."""
        self.close()
        self.buf = b""
        self.cat_buf = b""
        self.resps = []
        time.sleep(2)
        self.connect()


# --------------------------------------------------------------------------
# Sweep
# --------------------------------------------------------------------------

def measure_entry(k4, hz, mode, dwell_s):
    """Tune and sample one entry; on a dropped connection, reconnect and
    retry the entry once. Raises ConnectionError if the retry also fails."""
    for attempt in (1, 2):
        try:
            wait = 0
            while k4.transmitting() and wait < 30:
                print("  radio is transmitting — waiting…")
                time.sleep(2)
                wait += 2
            k4.send(f"FA{hz:011d}")
            if mode == "CW":
                k4.send("MD3")
                k4.send("BW0040")   # 400 Hz
            else:
                k4.send("MD6")
                k4.send("DT0")
                k4.send("BW0280")   # 2.8 kHz
            time.sleep(1.5)
            samples = []
            end = time.time() + dwell_s
            shown = -1
            while time.time() < end:
                v = k4.smh()
                if v is not None:
                    samples.append(v)
                left = int(end - time.time())
                if left != shown and left % 10 == 0:
                    shown = left
                    print(f"  …{left}s left, peak so far {s_text(max(samples)) if samples else '—'}", end="\r")
                time.sleep(0.15)
            print()
            return samples
        except ConnectionError:
            if attempt == 2:
                raise
            print("  connection dropped — reconnecting and retrying this entry…")
            k4.reconnect()


def sweep(k4, entries, dwell, full_ncdxf, home, guided=False, demo=False,
          assume_heading=False, rotator=None):
    """entries: list of dicts {entry, bearing, dist, sector, heading, label_override}"""
    results = []
    total = len(entries)
    current_heading = None
    for idx, item in enumerate(entries, 1):
        band, mhz, mode, label, note, loc = item["entry"]
        label = item.get("label_override", label)
        hz = int(round(mhz * 1e6))
        this_dwell = 180 if (full_ncdxf and item["entry"][5] == "NCDXF") else dwell
        head = item.get("heading")
        print(f"\n[{idx}/{total}] {band}  {mhz:.4f} MHz  {label}  ({mode}, {this_dwell}s)"
              + (f"  · beam {head:.0f}°" if head is not None else ""))
        if guided and head is not None and (current_heading is None or abs((head - current_heading + 180) % 360 - 180) > 15):
            if rotator is not None:
                if not demo and k4 is not None:
                    while k4.transmitting():
                        print("  radio is transmitting — waiting before turning…")
                        time.sleep(2)
                try:
                    current_heading = rotator.goto(head)
                    item["heading"] = current_heading
                    head = current_heading
                except Exception as e:
                    print(f"  rotator turn failed ({e}) — continuing at current heading")
                    current_heading = head
            elif not assume_heading:
                input(f"  >>> Turn the Yagi to {head:.0f}° for {label}, then press Enter…")
                current_heading = head
            else:
                current_heading = head
        if demo:
            samples = demo_samples(band, label, this_dwell)
        else:
            try:
                samples = measure_entry(k4, hz, mode, this_dwell)
            except ConnectionError as e:
                print(f"  connection lost twice ({e}) — stopping sweep, "
                      f"keeping {len(results)} completed measurements.")
                return results
        if samples:
            peak = max(samples)
            noise = sorted(samples)[max(0, len(samples) // 10)]
            med = statistics.median(samples)
            heard = peak >= noise + 6
        else:
            peak = noise = med = None
            heard = False
        r = {"band": band, "freq_mhz": mhz, "mode": mode, "label": label,
             "note": note, "dwell_s": this_dwell, "samples": len(samples),
             "peak_dbm": peak, "peak_s": s_text(peak),
             "median_dbm": med, "noise_dbm": noise, "heard": heard,
             "bearing_deg": (round(item["bearing"]) if item.get("bearing") is not None else None),
             "distance_km": (round(item["dist"]) if item.get("dist") else None),
             "heading_deg": (round(head) if head is not None else None),
             "utc": time.strftime("%H:%M:%S", time.gmtime())}
        results.append(r)
        print(f"  peak {s_text(peak)} ({peak} dBm) · median {med} dBm · noise ~{noise} dBm"
              + (" · HEARD" if heard else " · not heard"))
    return results


def build_plan(entries, home, guided, sector_filter):
    """Expand beacon entries into a sweep plan with bearings/headings.
    Guided mode: NCDXF frequencies are measured once per heading sector
    (the 18 beacons cluster into NE/S/SW/NW from the UK); regional beacons
    get their own bearing; indicators are measured in the NW pass."""
    clusters = ncdxf_clusters(home)
    plan = []
    for e in entries:
        brg, dist, sec = entry_bearing(e, home)
        if e[5] == "NCDXF" and guided:
            for sname, c in clusters.items():
                calls = ", ".join(i[0] for i in c["beacons"])
                plan.append({"entry": e, "bearing": None, "dist": None,
                             "sector": sname, "heading": c["heading"],
                             "label_override": f"NCDXF IBP ({sname}: {calls})"})
        elif e[5] == "NCDXF":
            plan.append({"entry": e, "bearing": None, "dist": None,
                         "sector": "ncdxf", "heading": None})
        elif sec == "omni":
            plan.append({"entry": e, "bearing": None, "dist": None,
                         "sector": "NW" if guided else "omni",
                         "heading": clusters.get("NW", {}).get("heading") if guided else None})
        else:
            # Guided sector runs hold ONE beam heading per sector (the
            # sector cluster heading); the beacon's own bearing stays in
            # "bearing" for the report. Recording the per-beacon bearing
            # as the heading would mislabel measurements taken at the
            # sector heading (e.g. GB3MBA at 13° in the 315° NW pass).
            head = clusters.get(sec, {}).get("heading", brg) if guided else brg
            plan.append({"entry": e, "bearing": brg, "dist": dist,
                         "sector": sec, "heading": head})
    if guided:
        order = {"NW": 0, "SW": 1, "S": 2, "NE": 3}
        plan.sort(key=lambda p: (order.get(p["sector"], 9),
                                 p["heading"] if p["heading"] is not None else 0,
                                 p["entry"][1]))
    if sector_filter:
        plan = [p for p in plan if p["sector"] == sector_filter]
    return plan


def demo_samples(band, label, dwell):
    base = {"80m": -88, "40m": -84, "20m": -90, "17m": -96, "15m": -100,
            "12m": -104, "10m": -102, "6m": -112}[band]
    boost = 26 if label == "NCDXF IBP" and band in ("20m", "17m") else \
        18 if "FT8" in label or "WSPR" in label else 10
    n = max(10, int(dwell * 3))
    return [int(base + boost * (0.4 + 0.6 * random.random()) + random.uniform(-5, 5))
            for _ in range(n)]


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------

BAND_COLOURS = {"80m": "#f472b6", "40m": "#fb923c", "20m": "#facc15",
                "17m": "#a3e635", "15m": "#34d399", "12m": "#2dd4bf",
                "10m": "#38bdf8", "6m": "#a78bfa"}


def write_report(results, meta, outdir):
    stamp = time.strftime("%Y%m%d_%H%M", time.gmtime())
    base = os.path.join(outdir, f"beacon_sweep_{stamp}")
    lo, hi = -127.0, -43.0  # S0 .. S9+30

    def pct(dbm):
        return max(0.0, min(100.0, (dbm - lo) / (hi - lo) * 100))

    rows = ""
    cur_band = None
    for r in results:
        if r["band"] != cur_band:
            cur_band = r["band"]
            rows += f'<div class="band" style="color:{BAND_COLOURS[cur_band]}">{cur_band}</div>'
        peak = r["peak_dbm"]
        bar = (f'<div class="bar" style="width:{pct(peak):.1f}%;background:{BAND_COLOURS[r["band"]]}"></div>'
               if peak is not None else "")
        tick = (f'<div class="tick" style="left:{pct(r["median_dbm"]):.1f}%"></div>'
                if r["median_dbm"] is not None else "")
        rows += (f'<div class="row"><div class="lab">{r["freq_mhz"]:.4f} · {r["label"]}'
                 f'<span>{r["mode"]} · {r["utc"]} UTC</span></div>'
                 f'<div class="track">{bar}{tick}</div>'
                 f'<div class="val">{r["peak_s"]}<span>{peak if peak is not None else "—"} dBm</span></div></div>')
    axis = "".join(
        f'<span style="left:{pct(-127 + 6 * i):.1f}%">S{i}</span>' for i in range(0, 10))
    axis += f'<span style="left:{pct(-63):.1f}%">S9+10</span><span style="left:{pct(-53):.1f}%">S9+20</span>'
    table = "".join(
        f'<tr><td>{r["band"]}</td><td>{r["freq_mhz"]:.4f}</td><td>{r["label"]}</td>'
        f'<td>{r["mode"]}</td><td>{r["peak_s"]}</td><td>{r["peak_dbm"]}</td>'
        f'<td>{r["median_dbm"]}</td><td>{r["noise_dbm"]}</td>'
        f'<td>{(str(r["bearing_deg"]) + "°") if r.get("bearing_deg") is not None else "—"}</td>'
        f'<td>{(str(r["heading_deg"]) + "°") if r.get("heading_deg") is not None else "—"}</td>'
        f'<td>{"yes" if r["heard"] else "no"}</td><td>{r["note"]}</td></tr>'
        for r in results)
    html = f"""<!DOCTYPE html><html lang="en-GB"><head><meta charset="utf-8">
<title>Beacon sweep {meta['started']}</title><style>
body{{background:#0b1220;color:#e8eef7;font-family:"Segoe UI",system-ui,sans-serif;margin:0;padding:24px}}
h1{{font-size:22px}}h1 span{{color:#38bdf8}}.mut{{color:#8fa3c0;font-size:13px}}
.band{{font-weight:700;margin:18px 0 6px;font-size:15px}}
.row{{display:flex;align-items:center;gap:12px;margin:5px 0}}
.lab{{width:300px;font-size:13px}}.lab span{{display:block;color:#8fa3c0;font-size:11px}}
.track{{flex:1;height:18px;background:#0a1424;border:1px solid #24365a;border-radius:6px;position:relative}}
.bar{{height:100%;border-radius:6px;opacity:.9}}
.tick{{position:absolute;top:-2px;width:3px;height:22px;background:#fff;border-radius:2px}}
.val{{width:120px;font-weight:700}}.val span{{display:block;color:#8fa3c0;font-size:11px;font-weight:400}}
.axis{{position:relative;height:18px;margin:8px 312px 0 312px;font-size:11px;color:#8fa3c0}}
.axis span{{position:absolute;transform:translateX(-50%)}}
table{{border-collapse:collapse;margin-top:26px;font-size:13px;width:100%}}
td,th{{border-bottom:1px solid #1b2a47;padding:5px 8px;text-align:left}}th{{color:#8fa3c0}}
</style></head><body>
<h1><span>Beacon sweep</span> — propagation snapshot</h1>
<div class="mut">Started {meta['started']} UTC · finished {meta['finished']} UTC · dwell {meta['dwell']} s per beacon
{('· Yagi heading ' + meta['heading'] + '°') if meta.get('heading') else ''} · radio {meta.get('radio','')}
<br>Bars show peak S-meter per beacon (white tick = median). Scale S0 (left) to S9+30 (right); S9 = −73 dBm.
NCDXF frequencies carry 18 rotating beacons — the peak is the strongest heard in the dwell.</div>
{rows}
<div class="axis">{axis}</div>
<table><tr><th>Band</th><th>MHz</th><th>Beacon</th><th>Mode</th><th>Peak</th><th>dBm</th><th>Median</th><th>Noise</th><th>Bearing</th><th>Beam</th><th>Heard</th><th>Notes</th></tr>{table}</table>
<div class="mut" style="margin-top:14px">Receive-only sweep by K4 Beacon Sweep. FT8/WSPR entries are activity indicators, not beacons (IARU does not support beacons below 14 MHz).</div>
</body></html>"""
    with open(base + ".html", "w", encoding="utf-8") as f:
        f.write(html)
    with open(base + ".json", "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "results": results}, f, indent=1)
    with open(base + ".csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(results[0].keys()))
        w.writeheader()
        w.writerows(results)
    return base + ".html"


# --------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="K4 Beacon Sweep (receive only)")
    ap.add_argument("--host", default="")
    ap.add_argument("--port", type=int, default=9200)
    ap.add_argument("--dwell", type=int, default=45)
    ap.add_argument("--full-ncdxf", action="store_true")
    ap.add_argument("--bands", default="")
    ap.add_argument("--beacons-only", action="store_true")
    ap.add_argument("--heading", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--skip", type=int, default=0,
                    help="skip the first N plan entries (resume an interrupted run)")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--locator", default="", help="your Maidenhead locator, e.g. IO92GL (saved in sweep_config.json after first use)")
    ap.add_argument("--guided", action="store_true",
                    help="prompt for Yagi turns: regional beacons at their own bearing, "
                         "NCDXF frequencies once per heading sector (NW/SW/S/NE)")
    ap.add_argument("--sector", default="", choices=["", "NW", "SW", "S", "NE"],
                    help="with --guided, run only this heading sector")
    ap.add_argument("--list-headings", action="store_true",
                    help="print beacon bearings from your locator and exit")
    ap.add_argument("--assume-heading", action="store_true",
                    help="with --guided: record planned headings without prompting "
                         "(beam already turned, e.g. Muse coordinating by chat)")
    ap.add_argument("--auto-rotator", default="", choices=["", "yagi", "loop"],
                    help="with --guided: turn this rotator automatically "
                         "(see rotator_control.py; run --setup there first)")
    args = ap.parse_args()

    cfg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sweep_config.json")
    cfg = {}
    if os.path.exists(cfg_path):
        try:
            cfg = json.load(open(cfg_path, encoding="utf-8"))
        except Exception:
            cfg = {}
    if not args.locator:
        args.locator = cfg.get("locator", "")
    if not args.locator:
        args.locator = input("Your Maidenhead locator (e.g. IO92GL): ").strip().upper()
        if not args.locator:
            ap.error("a Maidenhead locator is needed for bearing calculations")
    if cfg.get("locator") != args.locator:
        cfg["locator"] = args.locator
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=1)
        print(f"Saved locator {args.locator} to sweep_config.json")
    home = locator_to_latlon(args.locator)
    if args.list_headings:
        print(f"Beacon bearings from {args.locator.upper()} "
              f"({home[0]:.2f}°, {home[1]:.2f}°):\n")
        for e in BEACONS:
            brg, dist, sec = entry_bearing(e, home)
            if e[5] == "NCDXF":
                print(f"{e[0]:>3} {e[1]:8.4f}  NCDXF IBP — 18 rotating beacons:")
                for sname, c in ncdxf_clusters(home).items():
                    items = ", ".join(f"{i[0]} {i[2]:.0f}°/{i[3]:.0f}km" for i in c["beacons"])
                    print(f"      {sname} sector, beam {c['heading']}°: {items}")
            elif brg is None:
                print(f"{e[0]:>3} {e[1]:8.4f}  {e[3]} — worldwide activity, any heading")
            else:
                print(f"{e[0]:>3} {e[1]:8.4f}  {e[3]} — {brg:.0f}°, {dist:.0f} km ({sec})")
        return

    entries = BEACONS
    if args.bands:
        want = {b.strip() + "m" if not b.strip().endswith("m") else b.strip()
                for b in args.bands.split(",")}
        entries = [e for e in entries if e[0] in want]
    if args.beacons_only:
        entries = [e for e in entries if e[2] == "CW"]
    plan = build_plan(entries, home, args.guided, args.sector)
    if args.skip:
        plan = plan[args.skip:]
    if args.limit:
        plan = plan[:args.limit]
    est = sum(180 if (args.full_ncdxf and p["entry"][5] == "NCDXF") else args.dwell
              for p in plan) + len(plan) * 2
    print(f"Beacon sweep: {len(plan)} measurements, about {est // 60} min {est % 60} s. Receive only.")
    if args.guided:
        heads = sorted({round(p["heading"]) for p in plan if p.get("heading") is not None})
        print(f"Guided headings from {args.locator.upper()}: {heads} — "
              f"you'll be prompted to turn the Yagi between sectors.")

    meta = {"started": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()),
            "dwell": args.dwell, "heading": args.heading, "radio": "demo" if args.demo else ""}
    k4 = None
    saved = None
    rotator = None
    results = []
    try:
        if not args.demo:
            if not args.host:
                ap.error("--host is required (your K4's IP address), or use --demo")
            pw = None
            if args.port == 9205:
                try:
                    pw = getpass.getpass("K4 Server Settings password (not stored): ")
                except Exception:
                    pw = input("K4 Server Settings password (not stored): ").strip()
            k4 = K4(args.host, args.port, pw)
            k4.connect()
            print(f"Connected to K4 at {args.host}:{args.port}")
            saved = {"FA": k4.query("FA"), "MD": k4.query("MD"),
                     "DT": k4.query("DT"), "BW": k4.query("BW")}
            rid = k4.query("ID") or ""
            meta["radio"] = f"{rid} (VFO A will be restored afterwards)"
            print(f"Saved current VFO A settings; they will be restored at the end.")
            print(f"  (FA={saved['FA']} MD={saved['MD']} DT={saved['DT']} BW={saved['BW']})")
        if args.auto_rotator:
            import rotator_control
            rcfg = rotator_control.load_config()[args.auto_rotator]
            if not rcfg["port"]:
                ap.error(f"rotator '{args.auto_rotator}' has no COM port — "
                         f"run: py rotator_control.py --setup")
            rotator = rotator_control.Rotator(args.auto_rotator, rcfg)
            print(f"Auto-rotator '{args.auto_rotator}' on {rcfg['port']} "
                  f"({rcfg['protocol']}); current heading {rotator.heading()}°")
        results = sweep(k4, plan, args.dwell, args.full_ncdxf, home,
                        guided=args.guided, demo=args.demo,
                        assume_heading=args.assume_heading, rotator=rotator)
    except KeyboardInterrupt:
        print("\nStopped by user — restoring VFO A and reporting what was gathered.")
    finally:
        if rotator:
            rotator.close()
        if k4 and saved:
            try:
                if k4.query("FA", timeout=1.0) is None:
                    k4.reconnect()
                if saved["FA"]:
                    k4.send(f"FA{int(saved['FA']):011d}")
                if saved["MD"]:
                    k4.send(f"MD{saved['MD']}")
                if saved["DT"]:
                    k4.send(f"DT{saved['DT']}")
                if saved["BW"]:
                    k4.send(f"BW{int(saved['BW']):04d}")
                print("VFO A restored to its original frequency, mode and bandwidth.")
            except Exception as e:
                print(f"Warning: could not restore VFO A ({e}) — please check the radio.")
        if k4:
            k4.close()
    meta["finished"] = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
    if results:
        outdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
        os.makedirs(outdir, exist_ok=True)
        report = write_report(results, meta, outdir)
        print(f"\nReport: {report}")
        webbrowser.open("file://" + report)
    else:
        print("No results gathered.")


if __name__ == "__main__":
    main()

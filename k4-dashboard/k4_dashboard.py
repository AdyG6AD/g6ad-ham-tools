#!/usr/bin/env python3
"""
K4 K4D Dashboard — a read-only Elecraft K4/K4D monitor for Windows (or any OS).

Connects to the K4 over your home network and serves a polished dashboard at
http://localhost:8765 showing VFOs, mode, S-meters, TX metering (power, SWR,
ALC, compression), system telemetry (supply voltage/current and module
temperatures from the K4's AI4 system reports), and the radio's live settings.

READ-ONLY by design: this program only sends GET queries plus the K4's
display-delivery enables (K41 meta mode, AI4 auto-info, TM1/SM1 meter
delivery, SI system reports). It never keys the transmitter, never tunes,
and never changes an operating setting.

Usage (Windows):
    py k4_dashboard.py --host 192.168.1.50
    py k4_dashboard.py --demo            (simulated radio, no K4 needed)

Options:
    --host HOST     K4 IP address or hostname on your LAN (required unless --demo)
    --port PORT     9200 = plain CAT on the LAN (default, no password)
                    9205 = remote-app protocol (asks for the K4 Server
                           Settings password; used transiently, never stored)
    --webport PORT  dashboard web port (default 8765)
    --demo          run with a simulated K4D so you can preview the look

Requires Python 3.10+ (python.org). No third-party packages.
"""

import argparse
import getpass
import hashlib
import json
import math
import random
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# --------------------------------------------------------------------------
# Shared state
# --------------------------------------------------------------------------

state = {
    "connected": False,
    "demo": False,
    "host": "",
    "port": 0,
    "radio_id": "",
    "serial": "",
    "firmware": "",
    "utc": "",
    "vfo_a_hz": 0,
    "vfo_b_hz": 0,
    "mode_a": "",
    "mode_b": "",
    "data_a": "",
    "data_b": "",
    "band_a": "",
    "band_b": "",
    "split": False,
    "tx": False,
    "power_set_w": None,
    "smeter_a_bars": None,
    "smeter_b_bars": None,
    "smeter_a_dbm": None,
    "smeter_b_dbm": None,
    "tx_power_w": None,
    "tx_swr": None,
    "tx_alc": None,
    "tx_cmp_db": None,
    "preamp_a": "",
    "preamp_b": "",
    "atten_a": "",
    "atten_b": "",
    "nb_a": "",
    "nb_b": "",
    "nr_a": "",
    "nr_b": "",
    "bw_a_hz": None,
    "bw_b_hz": None,
    "agc": "",
    "af_gain_a": None,
    "rf_gain_a": None,
    "tx_antenna": "",
    "rx_antenna_a": "",
    "rx_antenna_b": "",
    "atu": "",
    "sub_rx": False,
    "rit": False,
    "xit": False,
    "cw_speed_wpm": None,
    "supply_v": None,
    "supply_a": None,
    "pa_temp_c": None,
    "pa_current_a": None,
    "fp_temp_c": None,
    "dap_temp_c": None,
    "cpu_temp_c": None,
    "lpf_temp_c": None,
    "system_reports": {},
    "smeter_history": [],
    "log": [],
    "last_update": 0,
}

lock = threading.Lock()
MODES = {"1": "LSB", "2": "USB", "3": "CW", "4": "FM", "5": "AM",
         "6": "DATA", "7": "CW REV", "9": "DATA REV"}
DATA_SUB = {"0": "DATA A", "1": "AFSK A", "2": "FSK D", "3": "PSK D"}
BANDS = {"0": "160 m", "1": "80 m", "2": "60 m", "3": "40 m", "4": "30 m",
         "5": "20 m", "6": "17 m", "7": "15 m", "8": "12 m", "9": "10 m",
         "10": "6 m"}


def log_event(text):
    with lock:
        state["log"].append({"t": time.strftime("%H:%M:%S"), "msg": text})
        state["log"] = state["log"][-40:]


def band_from_hz(hz):
    if not hz:
        return ""
    mhz = hz / 1e6
    table = [(1.8, 2.0, "160 m"), (3.5, 4.0, "80 m"), (5.3, 5.41, "60 m"),
             (7.0, 7.3, "40 m"), (10.1, 10.15, "30 m"), (14.0, 14.35, "20 m"),
             (18.068, 18.168, "17 m"), (21.0, 21.45, "15 m"),
             (24.89, 24.99, "12 m"), (28.0, 29.7, "10 m"), (50, 54, "6 m")]
    for lo, hi, name in table:
        if lo <= mhz <= hi:
            return name
    return f"{mhz:.3f} MHz"


def mode_name(code, data_code):
    name = MODES.get(code, code or "")
    if name.startswith("DATA") and data_code in DATA_SUB:
        return f"{name} · {DATA_SUB[data_code]}"
    return name


# --------------------------------------------------------------------------
# K4 response parsing
# --------------------------------------------------------------------------

def parse_resp(resp):
    """resp is one command response without the trailing semicolon."""
    if not resp or resp.endswith("?"):
        return
    with lock:
        state["last_update"] = time.time()
        if resp.startswith("FA"):
            state["vfo_a_hz"] = int(resp[2:]) if resp[2:].isdigit() else state["vfo_a_hz"]
        elif resp.startswith("FB"):
            state["vfo_b_hz"] = int(resp[2:]) if resp[2:].isdigit() else state["vfo_b_hz"]
        elif resp.startswith("MD$"):
            state["mode_b"] = resp[3:4]
        elif resp.startswith("MD"):
            state["mode_a"] = resp[2:3]
        elif resp.startswith("DT$"):
            state["data_b"] = resp[3:4]
        elif resp.startswith("DT"):
            state["data_a"] = resp[2:3]
        elif resp.startswith("BN$"):
            state["band_b"] = BANDS.get(str(int(resp[3:])), resp[3:]) if resp[3:].isdigit() else resp[3:]
        elif resp.startswith("BN"):
            state["band_a"] = BANDS.get(str(int(resp[2:])), resp[2:]) if resp[2:].isdigit() else resp[2:]
        elif resp.startswith("FT"):
            state["split"] = resp[2:3] == "1"  # R40: FT1 = split on
        elif resp.startswith("TQ"):
            state["tx"] = resp[2:3] == "1"
        elif resp.startswith("PC"):
            try:
                state["power_set_w"] = int(resp[2:5])
            except ValueError:
                pass
        elif resp.startswith("SMH$"):
            try:
                v = int(resp[4:])
                state["smeter_b_dbm"] = v if v != 0 else None  # 0 = sub RX off
            except ValueError:
                pass
        elif resp.startswith("SMH"):
            try:
                state["smeter_a_dbm"] = int(resp[3:])
                state["smeter_history"].append(state["smeter_a_dbm"])
                state["smeter_history"] = state["smeter_history"][-120:]
            except ValueError:
                pass
        elif resp.startswith("SM$"):
            try:
                state["smeter_b_bars"] = int(resp[3:])
            except ValueError:
                pass
        elif resp.startswith("SM"):
            try:
                state["smeter_a_bars"] = int(resp[2:])
            except ValueError:
                pass
        elif resp.startswith("TM") and len(resp) >= 14:
            try:
                state["tx_alc"] = int(resp[2:5])
                state["tx_cmp_db"] = int(resp[5:8])
                state["tx_power_w"] = int(resp[8:11])
                state["tx_swr"] = int(resp[11:14]) / 10.0
            except ValueError:
                pass
        elif resp.startswith("PA$"):
            state["preamp_b"] = resp[3:]
        elif resp.startswith("PA"):
            state["preamp_a"] = resp[2:]
        elif resp.startswith("RA$"):
            state["atten_b"] = resp[3:]
        elif resp.startswith("RA"):
            state["atten_a"] = resp[2:]
        elif resp.startswith("NB$"):
            state["nb_b"] = resp[3:]
        elif resp.startswith("NB"):
            state["nb_a"] = resp[2:]
        elif resp.startswith("NR$"):
            state["nr_b"] = resp[3:]
        elif resp.startswith("NR"):
            state["nr_a"] = resp[2:]
        elif resp.startswith("BW$"):
            try:
                state["bw_b_hz"] = int(resp[3:]) * 10  # BW is in 10 Hz units
            except ValueError:
                pass
        elif resp.startswith("BW"):
            try:
                state["bw_a_hz"] = int(resp[2:]) * 10
            except ValueError:
                pass
        elif resp.startswith("AG$"):
            pass
        elif resp.startswith("AG"):
            try:
                state["af_gain_a"] = int(resp[2:])
            except ValueError:
                pass
        elif resp.startswith("RG$"):
            pass
        elif resp.startswith("RG"):
            try:
                state["rf_gain_a"] = int(resp[2:])
            except ValueError:
                pass
        elif resp.startswith("AN"):
            state["tx_antenna"] = resp[2:]
        elif resp.startswith("AR$"):
            state["rx_antenna_b"] = resp[3:]
        elif resp.startswith("AR"):
            state["rx_antenna_a"] = resp[2:]
        elif resp.startswith("AT"):
            state["atu"] = resp[2:3]
        elif resp.startswith("SB"):
            state["sub_rx"] = resp[2:3] == "1"
        elif resp.startswith("RT"):
            state["rit"] = resp[2:3] == "1"
        elif resp.startswith("XT"):
            state["xit"] = resp[2:3] == "1"
        elif resp.startswith("KS"):
            try:
                state["cw_speed_wpm"] = int(resp[2:])
            except ValueError:
                pass
        elif resp.startswith("GT"):
            state["agc"] = resp[2:]
        elif resp.startswith("ID"):
            state["radio_id"] = resp[2:]
        elif resp.startswith("SN"):
            state["serial"] = resp[2:]
        elif resp.startswith("RV"):
            fw = resp[2:].lstrip(".")
            state["firmware"] = fw[2:] if fw.startswith("R-") else fw
        elif resp.startswith("UT"):
            try:
                state["utc"] = time.strftime("%H:%M:%S UTC", time.gmtime(int(resp[2:])))
            except ValueError:
                pass
        elif resp.startswith("SI") or resp.startswith("DA") or resp.startswith("DD") \
                or resp.startswith("DU") or resp.startswith("FP") or resp.startswith("RF"):
            # AI4 system / voltage reports: keep raw, mine numbers best-effort.
            state["system_reports"][resp[:4]] = resp
            mine_telemetry(resp)


def mine_telemetry(resp):
    """Parse K4 AI4 system reports (KEY:VALUE pairs), verified live 7 Dec 2026.

    SIFP (front panel): VS = supply volts, IS = supply amps, TF = FP temp.
    SIRF (RF board):    PT = PA temperature, PA = PA current (A), LT = LPF temp.
    SIDA (DAP):         T  = DAP temperature.
    SICP (CPU):         T1/T2/T4 = CPU temperatures.
    """
    body = resp[4:] if resp.startswith("SI") else resp
    pairs = {}
    for part in body.split(","):
        if ":" in part:
            k, v = part.split(":", 1)
            try:
                pairs[k.strip()] = float(v)
            except ValueError:
                pass
    if not pairs:
        return
    if resp.startswith("SIFP"):
        if "VS" in pairs:
            state["supply_v"] = pairs["VS"]
        if "IS" in pairs:
            state["supply_a"] = pairs["IS"]
        if "TF" in pairs:
            state["fp_temp_c"] = pairs["TF"]
    elif resp.startswith("SIRF"):
        if "PT" in pairs:
            state["pa_temp_c"] = pairs["PT"]
        if "PA" in pairs:
            state["pa_current_a"] = pairs["PA"]
        if "LT" in pairs:
            state["lpf_temp_c"] = pairs["LT"]
    elif resp.startswith("SIDA"):
        if "T" in pairs:
            state["dap_temp_c"] = pairs["T"]
    elif resp.startswith("SICP"):
        temps = [pairs[k] for k in ("T1", "T2", "T4") if k in pairs]
        if temps:
            state["cpu_temp_c"] = max(temps)


# --------------------------------------------------------------------------
# K4 connections
# --------------------------------------------------------------------------

POLL_FAST = ["FA", "FB", "TQ", "SMH", "SMH$", "SM", "SM$"]
POLL_SLOW = ["MD", "MD$", "DT", "DT$", "FT", "BN", "BN$", "PC", "PA", "PA$",
             "RA", "RA$", "NB", "NB$", "NR", "NR$", "BW", "BW$", "AG", "RG",
             "AN", "AR", "AR$", "AT", "SB", "RT", "XT", "KS", "GT", "UT"]
ENABLES = ["K41", "AI4", "TM1", "SM1", "SMH1", "SIDA1", "SIDD1", "SIDU1",
           "SIFP1", "SIRF1", "ID", "SN", "RV"]


def feed_buffer(buf):
    while b";" in buf:
        chunk, buf = buf.split(b";", 1)
        try:
            parse_resp(chunk.decode("ascii", "ignore").strip())
        except Exception:
            pass
    return buf


def plain_cat_loop(host, port):
    while True:
        try:
            with socket.create_connection((host, port), timeout=5) as s:
                with lock:
                    state["connected"] = True
                log_event(f"Connected to K4 at {host}:{port}")
                for c in ENABLES:
                    s.sendall((c + ";").encode())
                    time.sleep(0.05)
                buf = b""
                slow_i = 0
                last_fast = 0.0
                while True:
                    now = time.time()
                    if now - last_fast >= 0.25:
                        for c in POLL_FAST:
                            s.sendall((c + ";").encode())
                        s.sendall((POLL_SLOW[slow_i % len(POLL_SLOW)] + ";").encode())
                        slow_i += 1
                        last_fast = now
                    s.settimeout(0.2)
                    try:
                        data = s.recv(4096)
                    except socket.timeout:
                        continue
                    if not data:
                        raise ConnectionError("K4 closed the connection")
                    buf = feed_buffer(buf + data)
        except Exception as e:
            with lock:
                state["connected"] = False
            log_event(f"Connection lost ({e}); retrying in 5 s")
            time.sleep(5)


def framed_cat_loop(host, port, password):
    """K4 remote-app protocol (port 9205): SHA-384 auth, then framed CAT."""
    def frame(payload: bytes) -> bytes:
        body = b"\x00\x00\x00" + payload
        return b"\xfe\xfd\xfc\xfb" + struct.pack(">I", len(body)) + body + b"\xfb\xfc\xfd\xfe"

    def read_frames(buf):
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
            if len(payload) >= 4 and payload[0] == 0:
                out.append(payload[3:])
            else:
                out.append(b"")  # non-CAT frame (audio etc.) — counts as auth success

    while True:
        try:
            with socket.create_connection((host, port), timeout=5) as s:
                digest = hashlib.sha384(password.encode("utf-8")).hexdigest().encode()
                s.sendall(digest)
                buf = b""
                s.settimeout(5)
                authed = False
                deadline = time.time() + 5
                while time.time() < deadline and not authed:
                    data = s.recv(4096)
                    if not data:
                        break
                    frames, buf = read_frames(buf + data)
                    if frames:
                        authed = True
                if not authed:
                    raise ConnectionError("K4 did not accept the password (waiting before retry)")
                with lock:
                    state["connected"] = True
                log_event(f"Connected to K4 at {host}:{port} (remote protocol)")
                for c in ["RDY", "K41", "ER1"] + ENABLES[1:]:
                    s.sendall(frame((c + ";").encode()))
                    time.sleep(0.05)
                slow_i = 0
                last_fast = 0.0
                cat_buf = b""
                while True:
                    now = time.time()
                    if now - last_fast >= 0.25:
                        for c in POLL_FAST:
                            s.sendall(frame((c + ";").encode()))
                        s.sendall(frame((POLL_SLOW[slow_i % len(POLL_SLOW)] + ";").encode()))
                        slow_i += 1
                        last_fast = now
                    s.settimeout(0.2)
                    try:
                        data = s.recv(8192)
                    except socket.timeout:
                        continue
                    if not data:
                        raise ConnectionError("K4 closed the connection")
                    frames, buf = read_frames(buf + data)
                    for f in frames:
                        if f:
                            cat_buf = feed_buffer(cat_buf + f)
        except Exception as e:
            with lock:
                state["connected"] = False
            log_event(f"Connection lost ({e}); retrying in 15 s")
            time.sleep(15)


def demo_loop():
    with lock:
        state.update({"connected": True, "demo": True, "radio_id": "K4 (demo)",
                      "serial": "01234", "firmware": "R40",
                      "vfo_a_hz": 28495000, "vfo_b_hz": 28495000,
                      "mode_a": "2", "mode_b": "3", "power_set_w": 100,
                      "tx_antenna": "1", "atu": "2", "sub_rx": True,
                      "cw_speed_wpm": 28, "supply_v": 13.8})
    log_event("Demo mode — simulated K4D")
    t0 = time.time()
    while True:
        t = time.time() - t0
        with lock:
            state["last_update"] = time.time()
            state["utc"] = time.strftime("%H:%M:%S UTC", time.gmtime())
            state["vfo_a_hz"] = 28495000 + int(4000 * math.sin(t / 25))
            dbm = -92 + 18 * (0.5 + 0.5 * math.sin(t / 3.1)) + random.uniform(-4, 4)
            state["smeter_a_dbm"] = int(dbm)
            state["smeter_b_dbm"] = int(dbm - 9)
            state["smeter_a_bars"] = max(0, min(42, int((dbm + 127) / 2.2)))
            state["smeter_b_bars"] = max(0, min(42, int((dbm + 118) / 2.2)))
            state["smeter_history"].append(int(dbm))
            state["smeter_history"] = state["smeter_history"][-120:]
            tx = (t % 24) > 17
            state["tx"] = tx
            if tx:
                state["tx_power_w"] = int(92 + random.uniform(-6, 6))
                state["tx_swr"] = round(1.2 + random.uniform(0, 0.25), 2)
                state["tx_alc"] = int(random.uniform(4, 8))
                state["tx_cmp_db"] = int(random.uniform(6, 12))
                state["supply_a"] = round(19.5 + random.uniform(-1, 1), 1)
                state["pa_temp_c"] = round(46 + 3 * math.sin(t / 40), 1)
            else:
                state["supply_a"] = round(1.8 + random.uniform(-0.1, 0.1), 1)
                state["pa_temp_c"] = round(38 + 2 * math.sin(t / 40), 1)
            state["bw_a_hz"] = 2700
            state["bw_b_hz"] = 400
            state["preamp_a"] = "1 1"
            state["agc"] = "1"
            state["af_gain_a"] = 24
            state["rf_gain_a"] = 60
        time.sleep(0.25)


# --------------------------------------------------------------------------
# Web dashboard
# --------------------------------------------------------------------------

PAGE = r"""<!DOCTYPE html>
<html lang="en-GB"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>K4 · K4D Dashboard</title>
<style>
:root{--bg:#0b1220;--panel:#111c30;--panel2:#16233c;--line:#24365a;--txt:#e8eef7;--mut:#8fa3c0;--acc:#38bdf8;--grn:#34d399;--amb:#f59e0b;--red:#ef4444}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--txt);font-family:"Segoe UI",system-ui,sans-serif}
#txframe{position:fixed;inset:0;border:4px solid transparent;pointer-events:none;transition:border-color .2s;z-index:9}
#txframe.on{border-color:var(--red);box-shadow:inset 0 0 40px rgba(239,68,68,.35)}
header{display:flex;align-items:center;gap:16px;padding:14px 20px;background:linear-gradient(180deg,#13203a,#0d1728);border-bottom:1px solid var(--line)}
h1{font-size:20px;margin:0;letter-spacing:.5px}h1 span{color:var(--acc)}
.dot{width:11px;height:11px;border-radius:50%;background:var(--red);display:inline-block}.dot.ok{background:var(--grn)}
.mut{color:var(--mut);font-size:13px}.sp{flex:1}
main{display:grid;grid-template-columns:1fr 1fr;gap:14px;padding:16px;max-width:1400px;margin:auto}
.card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px;box-shadow:0 6px 24px rgba(0,0,0,.35)}
.card h2{margin:0 0 12px;font-size:13px;text-transform:uppercase;letter-spacing:1.5px;color:var(--mut)}
.vfo{font-family:"Consolas","SF Mono",monospace;font-size:52px;font-weight:700;color:#fff;text-shadow:0 0 18px rgba(56,189,248,.45);line-height:1}
.vfo small{font-size:20px;color:var(--acc)}
.chip{display:inline-block;padding:3px 10px;border:1px solid var(--line);border-radius:999px;font-size:12px;margin:8px 6px 0 0;background:var(--panel2)}
.chip.hot{border-color:var(--amb);color:var(--amb)}
.meter{height:16px;background:#0a1424;border:1px solid var(--line);border-radius:8px;overflow:hidden;margin-top:6px}
.meter>div{height:100%;background:linear-gradient(90deg,#2563eb,#38bdf8 55%,#34d399 75%,#f59e0b 92%,#ef4444);transition:width .25s}
.meter.pwr>div{background:linear-gradient(90deg,#0ea5e9,#34d399 70%,#f59e0b)}
.meter.swr>div{background:linear-gradient(90deg,#34d399,#f59e0b 60%,#ef4444)}
.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}
.tile{background:var(--panel2);border:1px solid var(--line);border-radius:10px;padding:10px;text-align:center}
.tile .v{font-size:26px;font-weight:700}.tile .l{font-size:11px;color:var(--mut);text-transform:uppercase;letter-spacing:1px}
table{width:100%;border-collapse:collapse;font-size:14px}td{padding:5px 4px;border-bottom:1px solid #1b2a47}td:first-child{color:var(--mut)}
#log{font-family:Consolas,monospace;font-size:12px;color:var(--mut);height:120px;overflow:auto}
#spark{width:100%;height:70px;background:#0a1424;border:1px solid var(--line);border-radius:8px}
.txbig{font-size:30px;font-weight:800;color:var(--mut)}.txbig.on{color:var(--red)}
@media(max-width:900px){main{grid-template-columns:1fr}.vfo{font-size:40px}.grid{grid-template-columns:repeat(2,1fr)}}
</style></head><body>
<div id="txframe"></div>
<header><h1>K4 <span>K4D</span> Dashboard</h1><span class="dot" id="dot"></span><span class="mut" id="conn">connecting…</span><span class="sp"></span><span class="mut" id="utc"></span><span class="mut" id="fw"></span></header>
<main>
<section class="card"><h2>VFO A · Main RX</h2><div class="vfo" id="fa">—.———<small> MHz</small></div><div id="chipsa"></div>
<div class="mut" style="margin-top:10px">S-meter <b id="sa" style="color:var(--txt)"></b></div><div class="meter"><div id="sma" style="width:0%"></div></div>
<canvas id="spark" width="600" height="70" style="margin-top:12px"></canvas><div class="mut">Main RX signal history (dBm)</div></section>
<section class="card"><h2>VFO B · Sub RX</h2><div class="vfo" id="fb">—.———<small> MHz</small></div><div id="chipsb"></div>
<div class="mut" style="margin-top:10px">S-meter <b id="sb" style="color:var(--txt)"></b></div><div class="meter"><div id="smb" style="width:0%"></div></div>
<div style="margin-top:14px"><span class="txbig" id="txstate">RX</span> <span class="mut" id="splitinfo"></span></div></section>
<section class="card"><h2>Transmit metering</h2>
<div class="mut">Forward power <b id="pw" style="color:var(--txt)"></b></div><div class="meter pwr"><div id="pwb" style="width:0%"></div></div>
<div class="mut" style="margin-top:10px">SWR <b id="swr" style="color:var(--txt)"></b></div><div class="meter swr"><div id="swrb" style="width:0%"></div></div>
<div class="grid" style="margin-top:12px"><div class="tile"><div class="v" id="alc">–</div><div class="l">ALC bars</div></div>
<div class="tile"><div class="v" id="cmp">–</div><div class="l">Compression dB</div></div>
<div class="tile"><div class="v" id="pset">–</div><div class="l">Power set W</div></div>
<div class="tile"><div class="v" id="ant">–</div><div class="l">TX antenna</div></div></div></section>
<section class="card"><h2>Power &amp; temperatures</h2><div class="grid">
<div class="tile"><div class="v" id="volt">–</div><div class="l">Supply V</div></div>
<div class="tile"><div class="v" id="amp">–</div><div class="l">Current A</div></div>
<div class="tile"><div class="v" id="temp">–</div><div class="l">PA temp °C</div></div>
<div class="tile"><div class="v" id="watts">–</div><div class="l">DC input W</div></div></div>
<div class="mut" style="margin-top:10px" id="sysrep">System reports appear here once the K4 sends them.</div></section>
<section class="card"><h2>Receiver &amp; radio settings</h2><table id="settings"></table></section>
<section class="card"><h2>Event log</h2><div id="log"></div><div class="mut" style="margin-top:8px">Read-only monitor — this dashboard never keys, tunes or changes a setting.</div></section>
</main>
<script>
const $=id=>document.getElementById(id);
function fmt(hz){if(!hz)return'—.———';return (hz/1e6).toFixed(6).replace(/(\d+)\.(\d{3})(\d{3})/,'$1.$2.$3')}
function sunit(dbm){if(dbm==null)return'–';const s=(dbm+127)/6;return s>=9?'S9+'+Math.round(dbm+73):'S'+Math.max(0,Math.round(s))}
function chips(el,mode,band,bw,extra){el.innerHTML=[mode,band,bw?('BW '+(bw>=1000?(bw/1000)+' kHz':bw+' Hz')):''].filter(Boolean).map(c=>'<span class="chip">'+c+'</span>').join('')+(extra||'')}
async function tick(){try{const r=await fetch('/api/state');const s=await r.json();
$('dot').className='dot'+(s.connected?' ok':'');$('conn').textContent=s.connected?('connected · '+s.host+':'+s.port+(s.demo?' · DEMO':'')):'not connected';
$('utc').textContent=s.utc||'';$('fw').textContent=(s.radio_id?s.radio_id+' · ':'')+(s.firmware||'');
$('fa').innerHTML=fmt(s.vfo_a_hz)+'<small> MHz</small>';$('fb').innerHTML=fmt(s.vfo_b_hz)+'<small> MHz</small>';
chips($('chipsa'),s.mode_a_name,s.band_a_name,s.bw_a_hz,s.split?'<span class="chip hot">SPLIT</span>':'');
chips($('chipsb'),s.mode_b_name,s.band_b_name,s.bw_b_hz,s.sub_rx?'<span class="chip hot">SUB RX ON</span>':'');
$('sa').textContent=sunit(s.smeter_a_dbm)+(s.smeter_a_dbm!=null?' · '+s.smeter_a_dbm+' dBm':'');
$('sb').textContent=sunit(s.smeter_b_dbm)+(s.smeter_b_dbm!=null?' · '+s.smeter_b_dbm+' dBm':'');
$('sma').style.width=(s.smeter_a_bars!=null?s.smeter_a_bars/42*100:0)+'%';$('smb').style.width=(s.smeter_b_bars!=null?s.smeter_b_bars/42*100:0)+'%';
$('txstate').textContent=s.tx?'● TX':'RX';$('txstate').className='txbig'+(s.tx?' on':'');$('txframe').className=s.tx?'on':'';
$('splitinfo').textContent=s.split?'split — TX on VFO B':'simplex';
$('pw').textContent=s.tx_power_w!=null?s.tx_power_w+' W':'–';$('pwb').style.width=Math.min(100,(s.tx_power_w||0))+'%';
$('swr').textContent=s.tx_swr!=null?s.tx_swr.toFixed(2)+' : 1':'–';$('swrb').style.width=Math.min(100,((s.tx_swr||1)-1)/2*100)+'%';
$('alc').textContent=s.tx_alc??'–';$('cmp').textContent=s.tx_cmp_db??'–';$('pset').textContent=s.power_set_w??'–';$('ant').textContent=s.tx_antenna?('ANT '+s.tx_antenna):'–';
$('volt').textContent=s.supply_v!=null?s.supply_v.toFixed(1):'–';$('amp').textContent=s.supply_a!=null?s.supply_a.toFixed(1):'–';
$('temp').textContent=s.pa_temp_c!=null?s.pa_temp_c.toFixed(0):'–';
$('watts').textContent=(s.supply_v!=null&&s.supply_a!=null)?Math.round(s.supply_v*s.supply_a):'–';
const reps=Object.values(s.system_reports||{});if(reps.length)$('sysrep').textContent='Latest system reports: '+reps.join('  ·  ');
function preamp(v){if(!v)return'–';const d=v.replace(/[^0-9]/g,'');if(d[0]=='0'||d[1]=='0')return'off';return d[0]=='1'?'10 dB':'18 dB/LNA'}
function onoff(v){if(!v)return'–';return v[0]!='0'?('on · '+v.slice(1).replace(/^0+/,'')||'on'):'off'}
function rxant(v){return {'0':'disconnected','1':'XVTR IN','2':'TX antenna','3':'int. XVTR','4':'RX ANT IN1 (Wellbrook)','5':'ATU ANT1','6':'ATU ANT2','7':'ATU ANT3'}[v]||v||'–'}
function atu(v){return {'0':'not fitted','1':'bypass','2':'auto'}[v]||v||'–'}
const rows=[['Preamp A / B',preamp(s.preamp_a)+' / '+preamp(s.preamp_b)],['Attenuator A / B',(parseInt(s.atten_a)||0)+' dB / '+(parseInt(s.atten_b)||0)+' dB'],['Noise blanker A / B',onoff(s.nb_a)+' / '+onoff(s.nb_b)],['Noise reduction A / B',onoff(s.nr_a)+' / '+onoff(s.nr_b)],['AGC code',s.agc],['AF gain (main)',s.af_gain_a],['RF gain (main)',s.rf_gain_a],['RX antenna A / B',rxant(s.rx_antenna_a)+' / '+rxant(s.rx_antenna_b)],['ATU',atu(s.atu)],['RIT / XIT',(s.rit?'RIT ':'')+(s.xit?'XIT':'')||'off'],['CW speed',s.cw_speed_wpm?s.cw_speed_wpm+' WPM':'–'],['PA current',s.pa_current_a!=null?s.pa_current_a.toFixed(1)+' A':'–'],['FP / DAP / CPU temp',[s.fp_temp_c,s.dap_temp_c,s.cpu_temp_c].map(x=>x!=null?x.toFixed(0)+'°':'–').join(' / ')],['Serial',s.serial||'–']];
$('settings').innerHTML=rows.map(r=>'<tr><td>'+r[0]+'</td><td>'+(r[1]??'–')+'</td></tr>').join('');
$('log').innerHTML=(s.log||[]).slice().reverse().map(e=>e.t+'  '+e.msg).join('<br>');
const cv=$('spark'),ctx=cv.getContext('2d');ctx.clearRect(0,0,cv.width,cv.height);const h=s.smeter_history||[];
if(h.length>1){ctx.beginPath();ctx.strokeStyle='#38bdf8';ctx.lineWidth=2;h.forEach((v,i)=>{const x=i/(h.length-1)*cv.width;const y=cv.height-((v+130)/70)*cv.height;i?ctx.lineTo(x,y):ctx.moveTo(x,y)});ctx.stroke()}
}catch(e){$('conn').textContent='dashboard offline'}}
setInterval(tick,300);tick();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/api/state":
            with lock:
                out = dict(state)
            out["mode_a_name"] = mode_name(out["mode_a"], out["data_a"])
            out["mode_b_name"] = mode_name(out["mode_b"], out["data_b"])
            out["band_a_name"] = out["band_a"] or band_from_hz(out["vfo_a_hz"])
            out["band_b_name"] = out["band_b"] or band_from_hz(out["vfo_b_hz"])
            body = json.dumps(out).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)


def main():
    ap = argparse.ArgumentParser(description="K4 K4D Dashboard (read-only)")
    ap.add_argument("--host", default="", help="K4 IP address or hostname on your LAN")
    ap.add_argument("--port", type=int, default=9200, help="9200 plain CAT (default) or 9205 remote protocol")
    ap.add_argument("--webport", type=int, default=8765)
    ap.add_argument("--demo", action="store_true", help="simulated K4D preview")
    args = ap.parse_args()

    if args.demo:
        threading.Thread(target=demo_loop, daemon=True).start()
        with lock:
            state["host"] = "demo"
            state["port"] = 0
    else:
        if not args.host:
            ap.error("--host is required (your K4's IP address), or use --demo")
        with lock:
            state["host"] = args.host
            state["port"] = args.port
        if args.port == 9205:
            try:
                pw = getpass.getpass("K4 Server Settings password (not stored): ")
            except Exception:
                pw = input("K4 Server Settings password (not stored): ").strip()
            threading.Thread(target=framed_cat_loop, args=(args.host, args.port, pw), daemon=True).start()
        else:
            threading.Thread(target=plain_cat_loop, args=(args.host, args.port), daemon=True).start()

    server = ThreadingHTTPServer(("127.0.0.1", args.webport), Handler)
    print(f"K4 K4D Dashboard running — open http://localhost:{args.webport} in your browser")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()

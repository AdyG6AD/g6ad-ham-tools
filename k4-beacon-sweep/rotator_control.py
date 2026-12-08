#!/usr/bin/env python3
"""
Rotator control — MDS RC-1 (Hy-Gain DCU-1 protocol) and
CG Antenna RTC-200 (Yaesu GS-232B protocol).

Drives Adrian's two rotators from the PC over their USB serial ports:

  * "yagi" — Yaesu G-1000DXC (XR7 Yagi + Delta C-140) via RTC-200.
    The RTC-200 speaks Yaesu GS-232B over its FT232 USB serial port
    (Adrian's PC: COM5, 9600 baud):
        Mnnn<CR>  rotate to azimuth nnn
        C2<CR>    inquire -> "AZ=nnn EL=nnn"
        S<CR>     stop
  * "loop" — Yaesu G-450 (Wellbrook RX loop) via MDS RC-1.
    The RC-1 speaks the Hy-Gain DCU-1 protocol at 4800 baud 8N1
    (Adrian's PC: COM16):
        AP1nnn;   preset azimuth nnn (000-450)
        AM1;      start moving to the preset
        AI1;      inquire -> reply ";nnn"
        ;         stop (bare semicolon)

Configuration lives in rotators.json next to this file (COM ports are
machine-specific; run --setup to fill them in interactively).

Standalone use:
    py rotator_control.py --setup
    py rotator_control.py yagi heading
    py rotator_control.py yagi goto 240
    py rotator_control.py loop goto 90
    py rotator_control.py yagi stop

The beacon sweep imports this module for --auto-rotator. Safety: goto()
waits until the reported heading settles within tolerance, and stops the
rotator if it has not arrived within the timeout (default 240 s, plenty
for a full 450-degree swing). Requires pyserial (pip install pyserial);
the setup batch file installs it.
"""

import argparse
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "rotators.json")

DEFAULT_CONFIG = {
    "yagi": {"label": "XR7 Yagi + Delta C-140 (G-1000DXC via RTC-200)",
             "protocol": "gs232", "port": "", "baud": 9600, "max_deg": 450},
    "loop": {"label": "Wellbrook RX loop (G-450 via MDS RC-1)",
             "protocol": "dcu1", "port": "", "baud": 4800, "max_deg": 450},
}


def load_config():
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
        for k, v in DEFAULT_CONFIG.items():
            cfg.setdefault(k, v)
        return cfg
    return json.loads(json.dumps(DEFAULT_CONFIG))


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=1)


def open_serial(port, baud):
    try:
        import serial
    except ImportError:
        raise SystemExit("pyserial is not installed. Run:  py -m pip install pyserial")
    return serial.Serial(port, baud, bytesize=8, parity="N", stopbits=1,
                         timeout=0.5, write_timeout=2)


class Rotator:
    def __init__(self, name, cfg, ser=None):
        self.name = name
        self.cfg = cfg
        self.ser = ser if ser is not None else open_serial(cfg["port"], cfg["baud"])

    # -- low level ------------------------------------------------------
    def _send(self, text):
        self.ser.write(text.encode("ascii"))
        self.ser.flush()

    def _read_available(self, wait=1.2):
        data = b""
        end = time.time() + wait
        while time.time() < end:
            chunk = self.ser.read(256)
            if chunk:
                data += chunk
                end = time.time() + 0.3
        return data.decode("ascii", "ignore")

    # -- protocol -------------------------------------------------------
    def heading(self):
        """Current azimuth in degrees (0-450 scale), or None."""
        if self.cfg["protocol"] == "dcu1":
            self._send("AI1;")
            m = re.search(r";(\d{3})", self._read_available())
            return int(m.group(1)) if m else None
        self._send("C2\r")
        text = self._read_available()
        m = re.search(r"AZ=(\d{1,3})", text) or re.search(r"\+0(\d{3})", text)
        if m:
            return int(m.group(1))
        self._send("C\r")
        text = self._read_available()
        m = re.search(r"AZ=(\d{1,3})", text) or re.search(r"\+0(\d{3})", text) \
            or re.search(r"\b(\d{3})\b", text)
        return int(m.group(1)) if m else None

    def goto_command(self, deg):
        deg = int(round(deg)) % 360
        if self.cfg["protocol"] == "dcu1":
            self._send(f"AP1{deg:03d};")
            time.sleep(0.2)
            self._send("AM1;")
        else:
            self._send(f"M{deg:03d}\r")

    def stop(self):
        self._send(";" if self.cfg["protocol"] == "dcu1" else "S\r")

    # -- high level -----------------------------------------------------
    def goto(self, deg, tolerance=2, timeout=240, poll=1.0, log=print):
        """Turn to deg and wait until settled. Returns final heading."""
        target = int(round(deg)) % 360
        now = self.heading()
        log(f"[{self.name}] at {now}°, turning to {target}°")
        self.goto_command(target)
        start = time.time()
        settled_since = None
        last = now
        while time.time() - start < timeout:
            time.sleep(poll)
            h = self.heading()
            if h is None:
                continue
            last = h
            diff = abs((h - target + 180) % 360 - 180)
            if diff <= tolerance:
                if settled_since is None:
                    settled_since = time.time()
                elif time.time() - settled_since >= 3:
                    log(f"[{self.name}] settled at {h}° (target {target}°)")
                    return h
            else:
                settled_since = None
        self.stop()
        raise TimeoutError(f"[{self.name}] did not reach {target}° within "
                           f"{timeout}s (last heading {last}°); rotator stopped")

    def close(self):
        try:
            self.ser.close()
        except Exception:
            pass


def setup():
    cfg = load_config()
    try:
        from serial.tools import list_ports
        ports = list(list_ports.comports())
    except Exception:
        ports = []
    if ports:
        print("Serial ports found:")
        for p in ports:
            print(f"  {p.device}: {p.description}")
    else:
        print("No serial ports listed (pyserial missing or none connected).")
    for name in ("yagi", "loop"):
        c = cfg[name]
        print(f"\n{c['label']} — protocol {c['protocol']}, baud {c['baud']}")
        port = input(f"  COM port [{c['port'] or 'e.g. COM5'}]: ").strip().upper()
        if port:
            c["port"] = port
    save_config(cfg)
    print(f"\nSaved {CONFIG_PATH}")
    for name in ("yagi", "loop"):
        c = cfg[name]
        if not c["port"]:
            continue
        try:
            r = Rotator(name, c)
            print(f"[{name}] {c['port']}: heading reads {r.heading()}°")
            r.close()
        except Exception as e:
            print(f"[{name}] {c['port']}: could not read heading ({e})")


def main():
    ap = argparse.ArgumentParser(description="Rotator control")
    ap.add_argument("--setup", action="store_true")
    ap.add_argument("rotator", nargs="?", choices=["yagi", "loop"])
    ap.add_argument("action", nargs="?", choices=["heading", "goto", "stop"])
    ap.add_argument("degrees", nargs="?", type=float)
    args = ap.parse_args()
    if args.setup:
        setup()
        return
    if not args.rotator or not args.action:
        ap.error("give a rotator and action, e.g.:  py rotator_control.py yagi goto 240")
    cfg = load_config()
    c = cfg[args.rotator]
    if not c["port"]:
        raise SystemExit(f"No COM port configured for '{args.rotator}' — run --setup first.")
    r = Rotator(args.rotator, c)
    try:
        if args.action == "heading":
            print(f"{args.rotator}: {r.heading()}°")
        elif args.action == "stop":
            r.stop()
            print(f"{args.rotator}: stop sent")
        else:
            if args.degrees is None:
                ap.error("goto needs a heading in degrees")
            r.goto(args.degrees)
    finally:
        r.close()


if __name__ == "__main__":
    main()

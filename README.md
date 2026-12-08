# Ham radio tools by G6AD

Free Windows tools for Elecraft K4/K4D stations, built by Adrian, G6AD
(Bedworth, IO92GL) with his AI assistant Muse, and shared for any amateur
to use with their own callsign, locator and equipment. Python 3.10+,
no installation beyond Python itself (one small serial library for the
rotator tool).

## The tools

### 1. K4 Beacon Sweep — `k4-beacon-sweep/`
A receive-only propagation snapshot from your own antennas. It tunes
your K4/K4D VFO A through 37 beacon and indicator frequencies on
80–6 m (NCDXF/IARU beacons, regional CW beacons, FT8/WSPR watering
holes), in the correct mode for each, records the peak S-meter reading
over 45 seconds per beacon, restores your VFO afterwards, and produces
an HTML bar-graph report (peak S per beacon, S0–S9+30 scale) with CSV
and JSON data.

Guided mode computes great-circle bearings from **your** Maidenhead
locator (asked once, then saved) and groups the sweep into four beam
sectors — NW/SW/S/NE — prompting you to turn your beam between sectors,
or turning it for you with the rotator tool below. A full guided sweep
is 52 measurements, about an hour.

    py k4_beacon_sweep.py --host 192.168.1.50 --guided
    py k4_beacon_sweep.py --list-headings        (bearings from your locator)
    py k4_beacon_sweep.py --demo                 (simulated radio preview)

Works over the LAN CAT port (9200) or the remote port (9205, password
asked each run, never stored).

### 2. K4 Dashboard — `k4-dashboard/`
A read-only web dashboard for the K4/K4D: VFOs, mode and bandwidth,
S-meters with history, TX metering (power, SWR, ALC, compression),
supply volts/amps, PA temperature and a full settings grid, with a red
frame while transmitting. Opens at http://localhost:8765.

    py k4_dashboard.py --host 192.168.1.50
    py k4_dashboard.py --demo

### 3. Rotator Control — `rotator-control/`
Drives two rotators over USB serial: Hy-Gain **DCU-1** protocol
(e.g. MDS RC-1, 4800 baud) and Yaesu **GS-232B** (e.g. CG Antenna
RTC-200, 9600 baud). One-time setup asks for your COM ports; after
that, `goto` turns the beam and waits until it settles, with a safety
stop if a turn takes too long. The beacon sweep can use it
(`--auto-rotator yagi`) to turn the beam itself between sectors.

    py rotator_control.py --setup
    py rotator_control.py yagi goto 240
    py rotator_control.py loop heading

## Safety notes

- The beacon sweep and dashboard are **receive-only**: they never key
  the transmitter. The sweep pauses if the radio is transmitting and
  restores VFO A frequency, mode and bandwidth when it finishes, even
  if stopped with Ctrl+C.
- Rotator `goto` stops the rotator if the target is not reached within
  4 minutes. Check your rotator's end stops and cable wrap before
  unattended use.
- The K4 remote password is asked at run time and never stored.
- No warranty — check the code, test with `--demo` first, and watch
  the first live run.

## Licence

MIT — free to use, copy and modify. A credit to G6AD is appreciated.
73 and good DX!

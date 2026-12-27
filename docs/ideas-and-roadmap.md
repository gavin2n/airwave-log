# Airwave Log — Ideas, Roadmap & Dual-RTL2832U Brainstorm

Two RTL2832U dongles cover roughly **24 MHz – 1.7 GHz** simultaneously (up to ~2.4–3.2 MSPS each), which opens up far more than voice scanning and ADS-B. Below is a curated brainstorm tailored to **UK + Europe + North Africa**, split between high-impact **Airwave Log upgrades** and fun **extra tuner uses**.

---

## 1. High-Value Features to Add Next (Airwave Log v2+)

### A. Overland & Camp Safety Intelligence
- **Active Convoy / Camp Watch Alerts (Push + TTS):** Turn `camp-diff` and `follower` analytics from pull endpoints into live background alerts ("New TPMS ID seen at 3 consecutive waypoints over 45 km" or "New 446 MHz / 433 MHz transmitter appeared within camp perimeter").
- **Coverage & Dead-Zone Heatmaps:** Plot where repeater pings, airband towers, coastal marine stations, and cellular/ISM noise actually reach along your GPX route so you build your own empirical RF coverage map of Morocco/Europe/UK.
- **Radio Watchlist & Smart Silence:** Maintain named callsign/MMSI/ICAO/TPMS watchlists (e.g., ferry operator, overland mates' rig sensors, local rescue aircraft, Coastguard stations) that bypass squelch/ducking and raise urgency automatically.
- **Automatic "Morning Camp Briefing":** One button (or Android Auto prompt) that plays a 60-second TTS summary of overnight activity — closest ships/planes, any new 433 MHz/PMR hits, weather sat pass times today, and noise-floor anomalies.
- **RFI Regression Tracking Over Time:** Compare current vehicle RFI scans against your stored baseline so you instantly spot a failing alternator diode, noisy new LED lightbar, or cheap USB cable introducing spurs.

### B. Smarter AI & Transcription
- **On-Device Whisper Quantised Model Pack:** Wire a real `whisper.cpp` (`tiny.en` / `base` multilingual for FR/ES/AR/EN in Gibraltar & North Africa) + `rnnoise` backend behind the existing `AudioBackends.kt` interfaces as an optional downloadable model pack.
- **Aviation & Marine Phraseology Prompting:** Dynamically feed region + band + active nearby ADS-B callsigns / AIS vessel names into Whisper's `initial_prompt` so callsigns like *KLM1023*, *Solent Coastguard*, or *Tangier Med* transcribe dramatically more accurately.
- **LLM Post-Processing on the Home Hub:** Optional local Ollama sidecar to summarise multi-hour trips, cluster related calls into "incidents" (e.g., a Channel Mayday relay or desert trail recovery), and extract structured `{who, frequency, location, heading, urgency}` entities.
- **Speaker / Rig Voice Fingerprinting:** Group repeated transmissions by pitch/spectral profile and channel so you can follow a single operator across a messy multi-channel scan without knowing their callsign.

### C. Tighter Dual-Tuner & Hardware Ergonomics
- **Direct USB-OTG Toggle + Bias-Tee Control:** Finish wiring `ENABLE_LIBRTLSDR=ON` in CMake for tablet-direct operation, plus per-dongle **bias-tee** (for filtered LNAs) and **gain/PPM auto-calibration** (lock PPM against a known strong reference or GSM/DAB pilot tone automatically).
- **Dynamic Role Swapping:** Automatically hand Dongle #2 from ADS-B to Close Call when you drop below a speed threshold or leave urban geofences, or to **Meteor-M LRPT** weather-sat pass capture when a predicted satellite rises above 20° elevation.
- **Hardware PTT/Button Controller:** Support a cheap Bluetooth steering-wheel media fob or ESP32 rotary encoder on the dash to change profiles, lock out a spur, or drop a manual map pin without touching the screen.

### D. Web Hub & Interoperability
- **Live Waterfall Streaming in Web UI:** Optional compressed WebSocket waterfall preview from the home Pi so you can inspect the band from any laptop on the LAN.
- **TAK / ATAK / Meshtastic Integration:** Export/stream ADS-B, AIS, APRS, and Close Call hits as Cursor-on-Target (`CoT`) XML so Airwave Log plots alongside **Meshtastic** overland team nodes and ATAK offline maps.
- **Multi-Site Home Sync:** Merge logs from a permanent home attic station + your overland 4×4 tablet into one unified SQLite/PostgreSQL archive with source badges.
- **Retention & Archive Policies:** Auto-prune low-value empty squelch breaks after 30 days while preserving starred, urgent, ADS-B-correlated, and voice-containing clips forever (and transcoding WAV → Opus to shrink storage ~10×).

---

## 2. Cool Extra Things You Can Do With Dual RTL2832U Tuners

Because your two sticks share one dipole splitter (or can run independent antennas at home), here's what else works well in **UK + Europe + North Africa**:

### Aviation & Space
1. **Live Weather Satellite Imagery (`137 MHz`):** Decode **Meteor-M2-3 / M2-4 LRPT** digital cloud and storm imagery straight off the air with zero internet — genuinely awesome overlanding across Morocco/Sahara when you want real cloud cover and sandstorm visibility. *(Best with a V-dipole or QFH antenna at camp; note that legacy NOAA-15/-18/-19 APT satellites were permanently decommissioned in summer 2025.)*
2. **ACARS / VDL2 (`131–136 MHz`):** Text messages between airliners and dispatch — turbulence reports, diversions, gate updates, weather. Already supported on the hub via `sidecar_bridge.py` + `dumpvdl2` / `acarsdec`.
3. **FLARM / OGN Glider & Drone Tracking (`868 MHz` EU):** Very active across the UK, Alps, and southern Europe — great for spotting low-flying gliders/paragliders near mountain passes.
4. **Inmarsat L-Band (`1545 MHz` with patch antenna + LNA):** Inmarsat Aero/STD-C safety & maritime broadcasts reach right across Europe and North Africa far beyond VHF range *(note: `978 MHz` UAT is US-only, so stick to `1090 MHz` ADS-B / `868 MHz` FLARM here)*.
5. **RS41 / M10 Weather Balloons / Radiosondes (`400–406 MHz`):** Twice-daily launches across the UK and Europe transmit live GPS, altitude, wind, and temperature — fun weekend fox-hunt target with real telemetry.

### Maritime & Coastal (UK Channel, Med, Gibraltar Strait)
6. **NAVTEX / Marine Weather Fax (with HF upconverter):** Coastal storm warnings, gale alerts, and synoptic charts across the Channel, Biscay, and Mediterranean. *(Note: standard RTL2832U covers down to ~24 MHz; HF requires an upconverter or direct-sampling mode.)*
7. **EPIRB / PLB Beacon Check-Range Awareness (`121.5 / 406 MHz`):** Monitor aviation guard `121.5 MHz` passively for nearby distress sweeps while crossing remote coastlines or desert pistes.
8. **Marine VHF + AIS Cross-Correlation:** Automatically match a voice transmission on Ch 16/12/14 with the closest vessel transmitting AIS at the exact same timestamp and plot both on the map.

### Digital Voice & Overland Utility
9. **Digital Voice Sidecar (`DMR / dPMR446 / NXDN / P25`):** Feed raw IQ/audio from Stick #2 into `dsd-neo` to decode unencrypted digital PMR/amateur/commercial voice alongside talkgroup and radio IDs (strictly receive-only, respect local encryption/listening laws).
10. **POCSAG / FLEX Paging (`153 MHz` UK):** Legacy wide-area paging (note local UK/EU privacy laws before storing/sharing personal content).
11. **Trunked Radio / Airport Ground Control:** Use Stick #1 on the control channel and Stick #2 as the hopping voice receiver — a classic reason owning *two* RTL2832U sticks is a game-changer.
12. **LoRa / Meshtastic RF Survey (`868 MHz` EU / `433 MHz`):** Use the FFT/waterfall to spot local interference or verify your own Meshtastic antenna SWR/range while travelling.

### Home Automation, Sensors & Everyday Curiosity
13. **Home Weather Stations & Utility Meters (`433.92 / 868 MHz`):** Log outdoor temperature, wind, rainfall, oil-tank levels, fridge sensors, and door chimes straight into Home Assistant or Airwave Log via `rtl_433`.
14. **Your Own 4×4 Tire & Trailer Telemetry (`433.92 MHz` TPMS):** Track live tire pressures & temperatures (plus slow-leak trend alerts!) while airing down/up for sand and tarmac.
15. **Spectrum Time-Lapse / Noise-Floor Logger:** Record 24-hour band occupancy waterfalls at home or camp to pick the quietest campsite, detect noisy neighbours/solar inverters, or spot tropospheric ducting openings across the English Channel or Gibraltar Strait.
16. **Radio Astronomy (Hydrogen Line `1420.4 MHz`):** With a small dish/cantena and filtered LNA, an RTL2832U can literally detect the Milky Way's 21 cm neutral hydrogen line from dark desert skies!
17. **DAB / Broadcast FM Signal Mapping:** Log DAB (`174–240 MHz`) and FM quality while driving (plus RDS station/TMC traffic metadata) as an RF propagation benchmark.

---

## 3. Suggested Next Build Milestone ("v1.1" After First Hardware Test)

Once you've run [`docs/v1-field-test-checklist.md`](v1-field-test-checklist.md) with real dongles, the highest-ROI order to tackle next is:

1. **Tune thresholds from real captures:** Record `.cu8` clips in UK city/coast and adjust squelch, pre-roll, overload step-down, and Close Call delta against real RF noise floors.
2. **Automate `rtl_tcp` → `sidecar_bridge.py`:** One companion Docker/Pi profile that runs `rtl_433`, `AIS-catcher`, and `dumpvdl2` when Stick #2 isn't busy.
3. **Live Camp Watch & TPMS Tire Card:** Surface `followers` and `camp-diff` inside the Android **Car Dash** tab with TTS alerts and your own 4×4 tire pressure readout.
4. **Optional `whisper.cpp` model pack + Opus compression:** Drop storage use ~10× on long overland trips and deliver multilingual EN/FR/ES/AR transcription offline.
5. **TAK / CoT & Home Assistant MQTT output:** Plug Airwave Log directly into existing overland mapping and smart-home setups.

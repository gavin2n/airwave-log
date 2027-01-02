# Hardware Setup, Vehicle RFI & Regional Compliance

## 1. Dual Knockoff RTL2832U Wiring (1 Dipole → 2 Sticks)

For generic RTL2832U sticks (`SMA-Female`), an `SMA-KE` Broadcast FM bandstop filter (88–108 MHz), and a 50 Ω 2-way `SMA-Female` RF power splitter:

```text
[Dipole Coax] ──► (SMA-F) [FM Bandstop] (SMA-F) ──► [RG-316 SMA-M/M] ──► (SMA-F) [2-Way Splitter]
  (SMA-Male)                                                                      (SMA-F)  (SMA-F)
                                                                                     │        │
                                                                           [RG-316 SMA-M/M] [RG-316 SMA-M/M]
                                                                                     │        │
                                                                                     ▼        ▼
                                                                                 (SMA-F)    (SMA-F)
                                                                                [Stick 1]  [Stick 2]
                                                                                     │        │
                                                                            [USB-A Ext+Ferr] [USB-A Ext+Ferr]
                                                                                     └───┬────┘
                                                                                         ▼
                                                               [45W+ PD Power] ──► [USB PD Hub] ──► [Tablet]
```

* Use standard **SMA** (male has outer nut + center pin; female has outer thread + pinhole). **Do not** mix with RP-SMA Wi-Fi connectors.
* Insulate bare PCB `SMA-KE` filters/splitters with heat-shrink tubing or electrical tape to prevent shorts in a vehicle cabin.
* Clip **Mix 31 / Mix 43 ferrite cores** onto both USB extension leads and the PD power lead.
* Budget RTL2832U sticks often share EEPROM serial `00000001`. `DualDongleManager` automatically falls back to USB hub port path when serials collide, and stores per-dongle PPM frequency correction.

## 2. Android Auto USB-OTG Rule

A single USB-C port **cannot** run wired Android Auto (USB Peripheral) and RTL2832U SDR dongles (USB Host/OTG) simultaneously. Choose one of three layouts:

1. **Dash-Mounted Tablet (Recommended Overland):** Dongles → PD Hub → Tablet; audio to car stereo via Bluetooth/AUX.
2. **Phone + Wireless Android Auto:** Car head unit uses wireless AA (built-in or AAWireless dongle), leaving the phone's USB-C port free for the PD Hub + dongles.
3. **Glovebox `rtl_tcp` Pi Box:** Raspberry Pi Zero 2W / Pi 4 runs `rtl_tcp` over local car Wi-Fi (`:1234` / `:1235`), letting both a dash tablet and wired/wireless Android Auto phone connect cleanly with zero fragile dash cables.

## 3. 4x4 Vehicle RFI Calibration Checklist

Park in a quiet rural spot, tune an empty VHF frequency, and switch items ON **one by one** to identify noise culprits before running **Calibrate RFI** in the app:

1. 12V-to-USB-C PD charger *(cheap chargers are the #1 noise source)*
2. Ignition ON
3. Engine idling (alternator whine)
4. 12V compressor fridge
5. Solar MPPT / DC-DC charger
6. 230V inverter
7. LED lightbars / rock lights

Then run **Calibrate RFI** with your normal driving accessories ON so permanent spurs are stored in the `RfiSpurMask` and ignored by the desert Close Call detector.

## 4. Regional Bands & Practical Notes (UK / EU / North Africa)

* **UK:** Aviation `118–137 MHz` AM, Marine VHF `156–162 MHz` NFM (Ch 16/67), PMR446 `446.0–446.2 MHz`, CEPT CB `27 MHz`, 2m/70cm Ham, EU APRS `144.800 MHz`, TPMS `433.92 MHz`, ADS-B `1090 MHz`. UK emergency services use encrypted **TETRA** (`380–400 MHz`), skipped automatically by `DigitalBuzzClassifier`. Under the Wireless Telegraphy Act 2006, restrict monitoring to permitted/public bands.
* **Europe / Channel / Gibraltar:** Same Marine/Air/PMR446/CB/APRS plan; ferry & VTS traffic heavy around Dover, Calais, Algeciras, and Tangier Med.
* **North Africa (Morocco):** Receive-only SDR dongles carry zero transmit capability, which is far lower-risk than two-way VHF/UHF transceivers or sat-phones (tightly restricted without permits). Keep setups discreet, unscrew exterior whips for ferry/customs, and store dongles neatly tucked away.

## 5. Heltec V4 Meshtastic + ATAK Co-Location & Single-Map Setup

Running a **Heltec WiFi LoRa 32 V4** (`ESP32-S3 + SX1262 + GC1109 PA`, up to **`~27–28 dBm`** / ~0.5 W) alongside two wideband RTL2832U sticks requires a little extra RF hygiene:

### Co-Location & Desense Checklist
* **Separate Antennas:** Mount the `868 MHz` LoRa whip and the SDR dipole on **opposite corners of the roof rack** (vertical separation helps most). Keep the LoRa coax away from the SDR's RG-316 splitter leads. **Never** connect the Heltec V4's TX output to the SDR splitter.
* **EU/UK `869.4–869.65 MHz` EIRP Limit (`27 dBm` / 500 mW):** Meshtastic's region setting adjusts frequency and duty cycle — **not** final EIRP. With a `3–5 dBi` roof antenna, lower TX power manually so:
  `TX conducted dBm + antenna dBi − cable loss ≤ 27 dBm`.
* **Ferrites on Heltec Power:** The V4 draws bursty ~600–740 mA peaks at max TX. Clip **Mix 31 / Mix 43 snap-on ferrites** onto its USB power lead to stop buck-converter hash from hitting `27 MHz` CB and `118–137 MHz` airband.
* **Self-Exclusion / TX Blanking:** Airwave Log enables **`867.8–870.2 MHz` exclusion** by default (see [`shared/presets/heltec_v4_exclusions.json`](../shared/presets/heltec_v4_exclusions.json), `HeltecTxGuard.kt`, and `tools/meshtastic_bridge.py`) so your own LoRa bursts don't flood Close Call logs or ATAK.
* **Border Note (Morocco / North Africa):** Confirm local `868 MHz` ISM/LoRa permissions and power limits before transmitting outside the UK/EU.

### Single Unified ATAK Map (Meshtastic 2.8+ + Airwave Log)
1. **Meshtastic Android 2.8+ (zero-plugin):** Enable **Settings → TAK Server** (loopback mTLS on `127.0.0.1:8089`), export the `.zip` Data Package, and import it into ATAK.
2. **Airwave Log Offline In-Cab Feed:** Open **Sync → ATAK CoT Feed**, turn on **Send hits to ATAK (UDP CoT)** (`239.2.3.1:6969` default SA multicast, or unicast to a LAN/loopback port), and tap **CoT Ping** to verify markers land on the same map.
3. **Self-Hosted `.NET 10` Hub TCP Stream:** Start the hub with `AIRWAVE_COT_TCP_PORT=8088` and add a TCP Streaming TAK input in ATAK pointing to `<hub-ip>:8088` (or pull a snapshot via `GET /api/v1/export/cot`).
4. **Off-Grid Alert Relay:** Run `tools/meshtastic_bridge.py` (`dry-run`, `http`, `serial`, or `tcp`) to forward concise `≤ 200 B` `WATCH`/`EMERGENCY` and `FOLLOWER` alerts onto your Meshtastic channel.


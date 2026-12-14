# FIDO2 retrofit: a temperature monitor

The Blackpill H523 reads a BME280 once per second, compares the temperature with an alarm threshold, and makes the reading and alarm state available to the Pi over USB CDC. It starts sampling at boot and keeps running if you close the Pi reader. The initial threshold is 30 °C. Both images use the same monitor and reporting code.

The secured image adds the project's FIDO2 USB HID transport, Settings storage, and button-based user presence. The Pi verifies approvals before sending a threshold change over CDC. CDC access is trusted in this design; the MCU does not verify a signature on the CDC command.

## 1. Build on the development machine

Extract the ZIP **at the root of the existing experiment repository**. The new folder should be `experiments/retrofit/`, alongside the Run all commands from the repository root using the same Zephyr checkout and SDK as the scheduling experiments. Use fresh output directories when collecting new measurements.

Wire a 3.3 V I²C BME280 breakout to the H523: **SCL → PB6, SDA → PB7**, plus 3V3 and GND. The overlay uses address **0x76**. If your module is strapped to **0x77**, change both `bme280@76` and `reg = <0x76>` in `experiments/retrofit/bme280.overlay` before building either image.

```sh
app=experiments/retrofit
board=blackpill_h523ce/stm32h523xx

west build -b "$board" -d build/retrofit-base "$app"
west build -b "$board" -d build/retrofit-fido "$app" -- -DWITH_FIDO=ON
python3 "$app/footprint.py" build/retrofit-base build/retrofit-fido --out results/retrofit/footprint
west flash -d build/retrofit-base
```

The footprint CSV reports linked ROM and static RAM in bytes, and the secured-minus-baseline difference. It excludes persistent flash reservations. The board layout and main stack size are the same in both builds.

## 2. Check the baseline on the Pi

Use the Pi environment from the existing harness. If needed, install its host tools with `python3 -m pip install -e .`. Copy the new folder to the Pi as well. Substitute the board's actual CDC device for `/dev/ttyACM0`.

```sh
port=/dev/ttyACM0
run=experiments/retrofit/run.py
out=results/retrofit
python3 "$run" baseline --port "$port" --seconds 5 --out "$out/smoke"
```

Open `$out/smoke/reports.csv` and check that the temperature is plausible (e.g., 24500 means 24.5 °C), `sensor_rc` is zero and there are five distinct slots. Then take a 60-second baseline:

```sh
python3 "$run" baseline --port "$port" --out "$out/baseline-1"
```

## 3. Flash and run the secured image

On the development machine:

```sh
west flash -d build/retrofit-fido
```

Reconnect the board to the Pi. Set `port`, `run`, and `out` again if using a new shell. Commission once; the command prompts for the existing PIN or sets one if none exists. Use the node's user button when prompted. If more than one HID authenticator is attached, use `fido-bench list` and pass the matching `--hid-path` to commissioning and the active/no-touch runs.

```sh
fido-bench --port "$port" --binding retrofit-binding.json commission
python3 "$run" idle --port "$port" --out "$out/idle-1"
python3 "$run" active --port "$port" --out "$out/active-1"
python3 "$run" no-touch --port "$port" --out "$out/no-touch-1"
```

- **idle:** keep the secured image running; no HID requests are sent during capture.
- **active:** press and release the button once per prompt. In a 60-second run the Pi requests changes after reports 6, 26, and 46. It alternates between 30 °C and 31 °C. Each successful change must increment the generation once and appear in a subsequent sensor report.
- **no-touch:** leave the button alone. The Pi makes one request. The expected outcome is the authenticator's presence timeout, with no assertion and no setting change. Keep this functional check separate from the active timing results.

Use fresh output directories for repeats. For comparisons, take at least three baseline, idle and active runs of equal length; alternate idle/active order across repeats. Use the same sensor, wiring, Pi and sampling period throughout. The idle and active runs use the **same flashed image**. Overwriting the binding or erasing device storage requires commissioning again; a normal measurement run does not.

## Output

`reports.csv` has one row per intended sampling slot, including missed slots. The MCU timestamps use the tick rate in `run.json`; the host receipt time uses the Pi's monotonic clock. **Application response time = (ready_tick − release_tick) / tick_hz.** It ends when the temperature and alarm are ready on the MCU. A deadline miss is a completed report that took more than one sampling period. Host receipt intervals can be calculated separately: the Pi pulls reports over CDC and does not share a clock with the MCU.

A nonzero `sensor_rc` means acquisition failed; temperature and alarm are blank. `skipped` is an MCU release with no report. `expired` means the Pi fell behind the 32-slot history; it is an incomplete capture, not a proven MCU miss. `run.json` records these separately along with each maintenance request, the setting generation and whether the update appeared in the readings. A capture failure leaves its partial CSV in place. Check `capture_complete`, `condition_met`, and the error/skip counts before comparing runs. Response-time summaries cover all completed reports, including failed sensor attempts.

This is a standalone reference monitor with a local Pi gateway. These runs exercise a physical sensor and a maintenance change; they do not measure wireless networking or replace the separate synthetic load/priority experiment.

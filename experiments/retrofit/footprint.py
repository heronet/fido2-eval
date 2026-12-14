#!/usr/bin/env python3
import argparse
import csv
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from build import root_bytes


def main():
    p = argparse.ArgumentParser(description="Compare the two retrofit firmware images")
    p.add_argument("baseline", type=Path)
    p.add_argument("secured", type=Path)
    p.add_argument("--out", type=Path, required=True, help="New directory")
    a = p.parse_args()
    builds = [("baseline", a.baseline.resolve()), ("secured", a.secured.resolve())]
    for name, path in builds:
        config = (path / "zephyr/.config").read_text().splitlines()
        if "retrofit-temp" not in (path / "zephyr/zephyr.dts").read_text():
            p.error(f"Not a retrofit build: {path}")
        if ("CONFIG_FIDO2=y" in config) != (name == "secured") or "CONFIG_BME280=y" not in config:
            p.error(f"Unexpected sensor or FIDO2 configuration in {path}")
    a.out.mkdir(parents=True, exist_ok=False)
    rows = []
    for name, path in builds:
        totals = []
        for target in ("rom_report", "ram_report"):
            log = a.out / f"{name}-{target}.txt"
            result = subprocess.run(["west", "build", "-d", str(path), "-t", target],
                                    cwd=os.environ.get("ZEPHYR_BASE"), stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True)
            log.write_text(result.stdout)
            if result.returncode:
                raise SystemExit(f"{target} failed; see {log}")
            totals.append(root_bytes(result.stdout))
        rows.append((name, *totals))
    rows.append(("delta", rows[1][1] - rows[0][1], rows[1][2] - rows[0][2]))
    with (a.out / "footprint.csv").open("x", newline="") as f:
        w = csv.writer(f)
        w.writerow(("image", "rom_bytes", "static_ram_bytes"))
        w.writerows(rows)
    print(f"Added ROM: {rows[-1][1]} bytes; static RAM: {rows[-1][2]} bytes.")


if __name__ == "__main__":
    main()

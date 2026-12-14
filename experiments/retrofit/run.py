#!/usr/bin/env python3
import argparse
import csv
import getpass
import json
import math
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path

from fido2.ctap import CtapError
from fido_bench.auth import Authenticator, Presence
from fido_bench.gate import Binding, Gate
from fido_bench.node import Node

FIELDS = ("slot", "state", "release_tick", "start_tick", "ready_tick", "sensor_rc",
          "temp_mdegc", "threshold_mdegc", "alarm", "generation", "host_rx_ns")


class TimedPresence(Presence):
    requested_at = None

    def arm(self):
        super().arm()
        self.requested_at = None

    def on_keepalive(self, status):
        if int(status) == 2 and self.requested_at is None:
            self.requested_at = time.monotonic()
        super().on_keepalive(status)


def approve(node, auth, gate, pin, no_touch):
    before = node.status()
    target = 30000 if before["threshold_mdegc"] == 31000 else 31000
    req = gate.create(target)
    event = {"begin_tick": before["now_tick"], "requested_mdegc": target,
             "generation_before": before["generation"]}
    try:
        evidence, _ = auth.assert_request(gate.binding, req.digest, pin)
    except CtapError as e:
        if not no_touch or int(e.code) not in (0x27, 0x2F):
            raise
        returned_at = time.monotonic()
        requested_at = auth.presence.requested_at
        after = node.status()
        wait = None if requested_at is None else returned_at - requested_at
        event.update(ctap_code=f"0x{int(e.code):02X}", ctap_error=str(e),
                     up_requested=requested_at is not None, up_wait_s=wait)
        # Allow 1 s for delivery of the first UP_NEEDED during the 30 s wait.
        if wait is None:
            event.update(outcome="error", error="No UP_NEEDED keepalive received")
        elif wait < 29.0:
            event.update(outcome="error", error="Denial before the expected 30 s wait")
        elif (after["threshold_mdegc"], after["generation"]) != (
                before["threshold_mdegc"], before["generation"]):
            event.update(outcome="error", error="Setting changed during the unanswered request")
        else:
            event["outcome"] = "denied_after_wait" if int(e.code) == 0x27 else "presence_timeout"
    else:
        if no_touch:
            raise RuntimeError("Received an assertion during the no-touch check")
        after = gate.execute(req, evidence, node)
        if after["threshold_mdegc"] != target or after["generation"] != before["generation"] + 1:
            raise RuntimeError("Threshold update was not applied exactly once")
        event["outcome"] = "applied"
    event.update(end_tick=after["now_tick"], generation_after=after["generation"])
    return event


def get_report(node, slot, target_time):
    time.sleep(max(0, target_time - time.monotonic()))
    while True:
        msg = node.command(f"REPORT {slot}")
        received = time.monotonic_ns()
        if msg["slot"] != slot:
            raise RuntimeError("Wrong report slot")
        if msg["state"] != "pending":
            if msg["state"] not in ("ready", "skipped", "expired"):
                raise RuntimeError(f"Unknown report state: {msg['state']}")
            return {k: v for k, v in msg.items() if k != "ok"} | {"host_rx_ns": received}
        if time.monotonic() > target_time + 5:
            raise RuntimeError(f"No reading or skip indication for slot {slot}")
        time.sleep(0.05)


def collect(node, hello, mode, seconds, folder, operation):
    period, hz = hello["period_ticks"], hello["tick_hz"]
    if period != hz or hz <= 0:
        raise RuntimeError("Expected a one-second sampling period")
    before = node.status()
    anchor = time.monotonic()
    first = before["now_tick"] // period + 2
    end_tick = (first + seconds) * period
    offsets = range(5, seconds - 4, 20) if mode == "active" else (5,) if mode == "no-touch" else ()
    rows, events, tasks = [], [], []
    with ThreadPoolExecutor(max_workers=1) as pool, (folder / "reports.csv").open("x", newline="") as f:
        writer = csv.DictWriter(f, FIELDS)
        writer.writeheader()
        for i in range(seconds):
            slot = first + i
            due = slot * period
            target = anchor + (due - before["now_tick"]) / hz
            row = get_report(node, slot, target)
            row["release_tick"] = due
            if row["state"] == "ready":
                if not due <= row["start_tick"] <= row["ready_tick"]:
                    raise RuntimeError(f"Inconsistent timestamps in slot {slot}")
                if row["sensor_rc"]:
                    row["temp_mdegc"], row["alarm"] = None, None
            writer.writerow(row)
            f.flush()
            rows.append(row)
            if i in offsets:
                if tasks and not tasks[-1][1].done():
                    events.append({"slot": slot, "outcome": "previous_request_pending"})
                else:
                    tasks.append((slot, pool.submit(operation)))
        for slot, future in tasks:
            try:
                events.append({"slot": slot, **future.result()})
            except Exception as e:
                events.append({"slot": slot, "outcome": "error", "error": str(e)})
    events.sort(key=lambda e: e["slot"])
    after = node.status()
    ready = [r for r in rows if r["state"] == "ready"]
    good = [r for r in ready if r["sensor_rc"] == 0]
    completed = sorted(r["ready_tick"] - r["release_tick"] for r in ready)
    expected = {"denied_after_wait", "presence_timeout"} if mode == "no-touch" else {"applied"}
    for e in events:
        if "end_tick" in e:
            e["in_window"] = first * period <= e["begin_tick"] <= e["end_tick"] < end_tick
        if e["outcome"] == "applied":
            e["seen_in_readings"] = any(
                r["generation"] == e["generation_after"] and r["threshold_mdegc"] == e["requested_mdegc"]
                and r["ready_tick"] >= e["end_tick"] for r in good)
    expired = sum(r["state"] == "expired" for r in rows)
    condition_met = len(events) == len(offsets) and all(
        e["outcome"] in expected and e.get("in_window") and e.get("seen_in_readings", True)
        for e in events)
    condition_met &= after["generation"] - before["generation"] == sum(e["outcome"] == "applied" for e in events)
    if mode == "no-touch":
        initial = (before["threshold_mdegc"], before["generation"])
        condition_met &= (after["threshold_mdegc"], after["generation"]) == initial
        condition_met &= all((r["threshold_mdegc"], r["generation"]) == initial for r in ready)
    return {
        "mode": mode, "node": hello, "window_ticks": [first * period, end_tick],
        "expected_slots": seconds, "reports": len(ready), "good_readings": len(good),
        "sensor_errors": len(ready) - len(good), "skipped": sum(r["state"] == "skipped" for r in rows),
        "expired_at_reader": expired, "deadline_misses": sum(t > period for t in completed),
        "p95_response_ms": 1000 * completed[math.ceil(.95 * len(completed)) - 1] / hz if completed else None,
        "max_response_ms": 1000 * completed[-1] / hz if completed else None,
        "setting_before": before, "setting_after": after, "requests": events,
        "capture_complete": not expired, "condition_met": condition_met,
    }


def main():
    p = argparse.ArgumentParser(description="Capture the one-second temperature reports")
    p.add_argument("mode", choices=("baseline", "idle", "active", "no-touch"))
    p.add_argument("--port", required=True)
    p.add_argument("--out", type=Path, required=True, help="New run directory")
    p.add_argument("--seconds", type=int, default=60)
    p.add_argument("--binding", type=Path, default=Path("retrofit-binding.json"))
    p.add_argument("--hid-path", help="Use a specific HID device if several are attached")
    a = p.parse_args()
    minimum = {"baseline": 1, "idle": 1, "active": 15, "no-touch": 50}[a.mode]
    if not minimum <= a.seconds <= 3600:
        p.error(f"--seconds must be in [{minimum}, 3600] for {a.mode}")
    if a.out.exists():
        p.error(f"Output already exists: {a.out}")
    with ExitStack() as stack:
        node = stack.enter_context(closing(Node(a.port)))
        hello = node.hello()
        if hello.get("app") != "temperature_monitor":
            raise RuntimeError("This port is not running the retrofit monitor")
        if hello["sensor_error"] or hello["fido_error"]:
            raise RuntimeError(f"Initialization failed: {hello}")
        if hello["fido_enabled"] != (a.mode != "baseline"):
            raise RuntimeError("Wrong firmware image for this mode")
        operation = None
        if a.mode in ("active", "no-touch"):
            binding = Binding.load(a.binding)
            if binding.node_id != hello["node_id"]:
                raise RuntimeError("Commissioned node and CDC node differ")
            presence = stack.enter_context(closing(TimedPresence(prompt=a.mode == "active")))
            auth = stack.enter_context(closing(Authenticator(presence, a.hid_path)))
            pin = getpass.getpass("Node PIN: ")
            if a.mode == "no-touch":
                print("Do not press the node button during this run.", flush=True)
        a.out.mkdir(parents=True, exist_ok=False)
        if a.mode in ("active", "no-touch"):
            gate = stack.enter_context(closing(Gate(a.out / "requests.sqlite", binding)))
            def operation():
                return approve(node, auth, gate, pin, a.mode == "no-touch")
        try:
            result = collect(node, hello, a.mode, a.seconds, a.out, operation)
        except (Exception, KeyboardInterrupt) as e:
            (a.out / "error.txt").write_text(f"{type(e).__name__}: {e}\n")
            raise
        (a.out / "run.json").write_text(json.dumps(result, indent=2) + "\n")
        print(f"{result['good_readings']}/{a.seconds} good readings; "
              f"{result['deadline_misses']} deadline misses. Results: {a.out}")
        if a.mode == "no-touch" and result["condition_met"]:
            event = result["requests"][0]
            print(f"{event['ctap_code']} after {event['up_wait_s']:.2f} s; threshold and generation unchanged.")
        if not result["good_readings"] or not result["capture_complete"] or not result["condition_met"]:
            print(f"capture_complete={result['capture_complete']}, condition_met={result['condition_met']}",
                  file=sys.stderr)
            for event in result["requests"]:
                print(json.dumps(event), file=sys.stderr)
            return 1
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

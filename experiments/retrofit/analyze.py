"""Audit the H523 retrofit capture. Usage: python analyze.py retrofit-results.tar.gz out"""
import argparse
import csv
import io
import json
import math
import statistics as stats
import tarfile
from pathlib import Path

NAMES = ["baseline-1", "baseline-2", "baseline-3", "idle-1", "active-1",
         "idle-2", "active-2", "idle-3", "active-3", "no-touch-1"]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def read_pairs(path):
    result = {}
    with tarfile.open(path) as archive:
        for item in archive:
            if not item.isfile():
                continue
            parts = item.name.split("/")
            if len(parts) < 2 or parts[-1] not in ("reports.csv", "run.json"):
                continue
            run, filename = parts[-2:]
            require(run in NAMES and (run, filename) not in result, item.name)
            result[run, filename] = archive.extractfile(item).read().decode("utf-8")
    require(len(result) == 2 * len(NAMES), "Missing run file")
    for run in NAMES:
        rows = list(csv.DictReader(io.StringIO(result[run, "reports.csv"])))
        for r in rows:
            for k in set(r) - {"state", "alarm"}:
                r[k] = int(r[k])
        yield run, json.loads(result[run, "run.json"]), rows


def setting(obj):
    return obj["threshold_mdegc"], obj["generation"]


def p95(values):
    return sorted(values)[math.ceil(.95 * len(values)) - 1]


def timing(rows):
    values = [r["response_ms"] for r in rows]
    return dict(reports=len(rows), median_ms=stats.median(values), p95_ms=p95(values),
                max_ms=max(values), over_0_3_ms=sum(x > .3 for x in values),
                deadline_misses=sum(x > 1000 for x in values),
                min_temp_C=min(r["temp_mdegc"] for r in rows)/1000,
                max_temp_C=max(r["temp_mdegc"] for r in rows)/1000,
                alarm_on=sum(r["alarm"] == "True" for r in rows))


def audit(run, data, rows):
    mode = run.rsplit("-", 1)[0]
    node = data["node"]
    hz = node["tick_hz"]
    period = node["period_ticks"]
    begin, end = data["window_ticks"]
    before, after = data["setting_before"], data["setting_after"]
    events = data["requests"]
    require(data["mode"] == mode and node["node_id"] == "node-001" and
            node["app"] == "temperature_monitor" and node["fido_enabled"] == (mode != "baseline")
            and node["ok"] and not node["sensor_error"] and not node["fido_error"], run + ": node")
    require(hz == period == 10000 and len(rows) == 60 and end-begin == 60*period, run + ": window")
    require(before["ok"] and after["ok"] and before["now_tick"] < begin and
            after["now_tick"] >= rows[-1]["ready_tick"], run + ": status bounds")
    require([e["slot"] - rows[0]["slot"] for e in events] ==
            {"active": [5,25,45], "no-touch": [5]}.get(mode, []), run + ": request schedule")
    old = setting(before)
    trace = []
    last_end = begin
    for e in events:
        a, b = e["begin_tick"], e["end_tick"]
        require(last_end <= a < b < end and e["in_window"], run + ": request bounds")
        trigger = rows[e["slot"] - rows[0]["slot"]]
        require(trigger["ready_tick"] <= a < trigger["release_tick"] + period, run + ": trigger")
        require(old[1] == e["generation_before"] and {old[0], e["requested_mdegc"]} ==
                {30000,31000}, run + ": unexpected requested value")
        if mode == "active":
            require(e["outcome"] == "applied" and e["seen_in_readings"], run + ": approval")
            new = (e["requested_mdegc"], old[1]+1)
        else:
            require(e["up_requested"] and e["ctap_code"] == "0x27" and
                    e["outcome"] == "denied_after_wait" and
                    29 <= e["up_wait_s"] <= (b-a)/hz, run + ": no-touch outcome")
            new = old
        require(e["generation_after"] == new[1], run + ": generation")
        following = next(r for r in rows if r["release_tick"] >= b)
        require(setting(following) == new, run + ": first report after request")
        inside = [r for r in rows if a <= r["release_tick"] and r["ready_tick"] <= b]
        trace.append(dict(run=run, request_slot=e["slot"], begin_s=(a-begin)/hz,
                          end_s=(b-begin)/hz, request_window_s=(b-a)/hz,
                          outcome=e["outcome"], ctap_code=e.get("ctap_code",""),
                          presence_wait_s=e.get("up_wait_s",""), old_C=old[0]/1000,
                          requested_C=e["requested_mdegc"]/1000, observed_C=new[0]/1000,
                          gen_before=old[1], gen_after=new[1], next_slot=following["slot"],
                          next_report_after_end_ms=round((following["ready_tick"]-b)*1000/hz,3),
                          jobs_inside=len(inside), max_inside_ms=max(
                              ((r["ready_tick"]-r["release_tick"])*1000/hz for r in inside),default="")))
        old, last_end = new, b
    require(setting(after) == old, run + ": terminal setting")
    for i,r in enumerate(rows):
        what = f"{run} slot {r['slot']}"
        due, start, ready = r["release_tick"],r["start_tick"],r["ready_tick"]
        require(r["state"]=="ready" and r["sensor_rc"]==0 and -40000 <= r["temp_mdegc"] <= 85000,
                what + ": invalid sample")
        require(r["slot"]*period == due == begin+i*period and due <= start <= ready, what + ": ticks")
        require(not i or r["host_rx_ns"]>rows[i-1]["host_rx_ns"], what + ": host clock")
        require(r["alarm"] == str(r["temp_mdegc"] >= r["threshold_mdegc"]), what + ": alarm")
        expected = setting(before)
        for e in events:
            require(not (due < e["end_tick"] < ready), what + ": straddles update")
            if e["outcome"] == "applied" and e["end_tick"] <= due:
                expected = (e["requested_mdegc"],e["generation_after"])
        require(setting(r) == expected, what + ": threshold or generation")
        r.update(run=run, time_s=(ready-begin)/hz, start_late_ms=(start-due)*1000/hz,
                 response_ms=(ready-due)*1000/hz,
                 inside_request=any(e["begin_tick"] <= due and ready <= e["end_tick"] for e in events))
    t = timing(rows)
    checks = dict(expected_slots=60, reports=60, good_readings=60, skipped=0, expired_at_reader=0,
                  sensor_errors=0, deadline_misses=t["deadline_misses"], p95_response_ms=t["p95_ms"],
                  max_response_ms=t["max_ms"], capture_complete=True, condition_met=True)
    for key, value in checks.items():
        require(data[key] == value, f"{run}: mismatch in {key}")
    return dict(run=run, **t, start_late_max_ms=max(r["start_late_ms"] for r in rows),
                jobs_inside=sum(r["inside_request"] for r in rows),
                gen_before=setting(before)[1], gen_after=setting(after)[1]), trace


def main(path, out):
    out.mkdir(exist_ok=True, parents=True)
    cases, summaries, events = {}, [], []
    previous = None
    for name, data, rows in read_pairs(path):
        record, trace = audit(name, data, rows)
        if previous:
            require(previous[-1]["host_rx_ns"] < rows[0]["host_rx_ns"], name + ": host order")
            require(setting(previous[-1]) == setting(rows[0]), name + ": state discontinuity")
            if name != "idle-1":  # A different image was flashed between the two series.
                require(previous[-1]["slot"] < rows[0]["slot"], name + ": overlapping runs")
        previous = rows
        cases[name] = rows
        summaries.append(record)
        events.extend(trace)
    groups = []
    for mode in ["baseline", "idle", "active", "no-touch"]:
        runs = [r for r in summaries if r["run"].startswith(mode+"-")]
        rows = [r for r in runs for r in cases[r["run"]]]
        groups.append(dict(mode=mode, runs=len(runs), **timing(rows),
                           median_run_p95_ms=stats.median(r["p95_ms"] for r in runs),
                           jobs_inside=sum(r["inside_request"] for r in rows)))
    write_csv(out/"conditions.csv", groups)
    write_csv(out/"runs.csv", summaries)
    write_csv(out/"requests.csv", events)
    write_csv(out/"readings.csv", [r for rows in cases.values() for r in rows])
    print(f"Verified {sum(len(v) for v in cases.values())} rows, {len(cases)} runs, {len(events)} requests.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    main(args.archive, args.output)

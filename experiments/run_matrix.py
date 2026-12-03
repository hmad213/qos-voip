# Automated experiment runner across netem impairment and DSCP congestion matrices.
import argparse
import csv
import json
import os
import subprocess
import sys
import time
from typing import Any, Dict, List

import yaml

from app.report import analyze_call, score_buffers

PY = os.path.abspath(".venv/bin/python")


def sh(cmd: List[str], check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=check, text=True, capture_output=True)


def ensure_topology() -> None:
    res = sh(["ip", "netns", "list"], check=False)
    if "ns-router" not in res.stdout or "ns-b" not in res.stdout:
        sh(["bash", "netlab/topo_up.sh"])


def clear_qdisc() -> None:
    sh(["bash", "netlab/netem_set.sh", "clear"], check=False)
    sh(["ip", "netns", "exec", "ns-b", "pkill", "-f", "iperf3 -s"], check=False)


def fix_ownership(path: str) -> None:
    uid = os.environ.get("SUDO_UID")
    gid = os.environ.get("SUDO_GID")
    if uid and gid and os.path.exists(path):
        sh(["chown", "-R", f"{uid}:{gid}", path], check=False)


def run_single_call(prefix: str, wav: str, peer_ip: str, dscp: int = 46,
                    use_iperf: bool = False, load_sec: int = 30) -> Dict[str, Any]:
    os.makedirs(os.path.dirname(prefix) or ".", exist_ok=True)
    callee = subprocess.Popen(
        ["chrt", "-f", "20", "ip", "netns", "exec", "ns-b", PY, "-m", "app.run_callee",
         "--buffer", "fixed:80", "--out-prefix", prefix, "--once"],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )
    iperf = None
    try:
        time.sleep(0.45)
        if use_iperf:
            iperf = subprocess.Popen(
                ["bash", "netlab/iperf_load.sh", str(load_sec)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            time.sleep(0.45)

        caller = subprocess.run(
            ["chrt", "-f", "20", "ip", "netns", "exec", "ns-a", PY, "-m", "app.run_caller",
             "--peer", peer_ip, "--wav", wav, "--dscp", str(dscp),
             "--bye-wait", "0.15", "--out-prefix", prefix],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        )
        if caller.returncode != 0:
            raise RuntimeError(f"Caller failed: {caller.stderr.strip()}")
    finally:
        try:
            callee.wait(timeout=10)
        except subprocess.TimeoutExpired:
            callee.kill()
        if iperf is not None:
            try:
                iperf.wait(timeout=10)
            except subprocess.TimeoutExpired:
                iperf.kill()

    with open(prefix + "_sender.json") as f:
        return json.load(f)


def run_with_retries(base_prefix: str, wav: str, peer_ip: str, max_attempts: int,
                     max_lag_limit_ms: float = 30.0, dscp: int = 46,
                     use_iperf: bool = False, load_sec: int = 30) -> str:
    best_prefix = None
    best_lag = float("inf")
    for attempt in range(1, max_attempts + 1):
        prefix = f"{base_prefix}_try{attempt}"
        tx = run_single_call(prefix, wav, peer_ip, dscp=dscp,
                             use_iperf=use_iperf, load_sec=load_sec)
        max_lag = float(tx.get("max_lag_ms", 0.0))
        if max_lag < best_lag:
            best_lag = max_lag
            best_prefix = prefix
        if max_lag <= max_lag_limit_ms:
            return prefix
        print(f"    [discarded attempt {attempt}/{max_attempts}: VM stall max_lag={max_lag:.2f}ms "
              f"(late_sends={tx.get('late_sends', 0)})]", flush=True)
        time.sleep(0.5)
    print(f"    [warning: using best attempt with max_lag={best_lag:.2f}ms]", flush=True)
    return best_prefix


def save_outputs(out_dir: str, records: List[Dict[str, Any]]) -> None:
    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, "summary.json")
    csv_path = os.path.join(out_dir, "summary.csv")
    with open(json_path, "w") as f:
        json.dump(records, f, indent=2)
    if records:
        fieldnames = list(records[0].keys())
        with open(csv_path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(records)


def main() -> None:
    if os.geteuid() != 0:
        sys.exit("Run as root so netns and tc commands succeed: sudo .venv/bin/python -m experiments.run_matrix")

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", default="experiments/scenarios.yaml")
    p.add_argument("--only", choices=["all", "impairment", "congestion"], default="all")
    args = p.parse_args()

    with open(args.config) as f:
        cfg = yaml.safe_load(f)

    out_dir = cfg["out_dir"]
    wav = cfg["wav"]
    peer_ip = cfg["peer_ip"]
    buffers_ms = cfg["buffers_ms"]
    repeats = int(cfg["repeats"])
    max_attempts = int(cfg["max_attempts_per_rep"])
    max_lag_limit = float(cfg.get("max_lag_ms", 30.0))

    ensure_topology()
    clear_qdisc()
    records: List[Dict[str, Any]] = []

    try:
        if args.only in ("all", "impairment"):
            imp = cfg["impairment"]
            delay = imp["base_delay_ms"]
            for jitter in imp["jitter_ms"]:
                for loss in imp["loss_pct"]:
                    sh(["bash", "netlab/netem_set.sh", str(delay), str(jitter), str(loss)])
                    print(f"\n=== Impairment: delay={delay}ms jitter={jitter}ms loss={loss}% ===", flush=True)
                    for rep in range(1, repeats + 1):
                        tag = f"imp_j{jitter}_l{loss}_r{rep}"
                        prefix = run_with_retries(
                            os.path.join(out_dir, tag), wav, peer_ip, max_attempts,
                            max_lag_limit_ms=max_lag_limit,
                        )
                        scored = score_buffers(prefix, buffers_ms, sort_csv=True)
                        for row in scored:
                            row.update({
                                "group": "impairment",
                                "scenario": f"j{jitter}_l{loss}",
                                "rep": rep,
                                "net_delay_ms": delay,
                                "net_jitter_ms": jitter,
                                "net_loss_pct": loss,
                                "prio_mode": "none",
                            })
                            records.append(row)
                        b80 = next(r for r in scored if r["buffer_ms"] == 80.0)
                        print(f"  rep {rep}/{repeats}: rx={b80['received']}/{b80['sent']} "
                              f"loss={b80['loss_pct']:.2f}% late@80ms={b80['late_loss_pct']:.2f}% "
                              f"MOS@80ms={b80['mos']:.2f}", flush=True)
                        save_outputs(out_dir, records)

        if args.only in ("all", "congestion"):
            cong = cfg["congestion"]
            rate = cong["rate"]
            load_sec = int(cong["load_duration_sec"])
            buf_ms = float(cong["default_buffer_ms"])
            for case in cong["cases"]:
                name = case["name"]
                prio = bool(case["prio"])
                dscp = int(case.get("dscp", 46))
                script = "netlab/tc_prio_on.sh" if prio else "netlab/tc_prio_off.sh"
                sh(["bash", script, rate])
                print(f"\n=== Congestion: {name} (prio={prio}, dscp={dscp}, rate={rate}) ===", flush=True)
                for rep in range(1, repeats + 1):
                    tag = f"cong_{name}_r{rep}"
                    prefix = run_with_retries(
                        os.path.join(out_dir, tag), wav, peer_ip, max_attempts,
                        max_lag_limit_ms=max_lag_limit, dscp=dscp,
                        use_iperf=True, load_sec=load_sec,
                    )
                    row = analyze_call(prefix, buffer_ms=buf_ms, sort_csv=True)
                    row.update({
                        "group": "congestion",
                        "scenario": name,
                        "rep": rep,
                        "net_delay_ms": 0,
                        "net_jitter_ms": 0,
                        "net_loss_pct": 0,
                        "prio_mode": "prio_on" if prio else "fifo_off",
                    })
                    records.append(row)
                    print(f"  rep {rep}/{repeats}: rx={row['received']}/{row['sent']} "
                          f"eff_loss={row['effective_loss_pct']:.2f}% owd={row['owd_mean_ms']:.2f}ms "
                          f"MOS={row['mos']:.2f} ({row['quality']})", flush=True)
                    save_outputs(out_dir, records)
    finally:
        clear_qdisc()
        fix_ownership(out_dir)

    print(f"\nDone! Saved {len(records)} scored rows to {out_dir}/summary.json and summary.csv")


if __name__ == "__main__":
    main()

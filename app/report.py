# Post-call trace analyzer: sorts CSV by ext_seq, accounts for trailing loss,
# recounts late loss from arrival timestamps for any jitter buffer, and computes MOS."""
import argparse
import csv
import json
import os
import statistics
from typing import Iterable, List, Optional

from src.config import PACKET_TIME
from src.metrics.emodel import score_call
from src.metrics.logger import FIELDS

FRAME_SEC = PACKET_TIME / 1000.0


def load_and_sort_csv(csv_path: str, write_back: bool = True) -> List[dict]:
    with open(csv_path, newline="") as f:
        rows = list(csv.DictReader(f))
    rows.sort(key=lambda r: (int(r["ext_seq"]), 1 if r["status"] == "lost" else 0))
    if write_back:
        with open(csv_path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(rows)
    return rows


def recount_late(arrived_rows: List[dict], buffer_ms: float) -> int:
    # Replay arriving packets against JitterBuffer's anchor rule for buffer_ms.
    if not arrived_rows:
        return 0
    delay_s = buffer_ms / 1000.0
    by_arrival = sorted(arrived_rows, key=lambda r: float(r["arrival_time"]))
    base_seq = int(by_arrival[0]["ext_seq"])
    base_time = float(by_arrival[0]["arrival_time"]) + delay_s

    late = 0
    for row in by_arrival:
        ext = int(row["ext_seq"])
        arr = float(row["arrival_time"])
        due = base_time + (ext - base_seq) * FRAME_SEC
        if arr < base_time and ext < base_seq:
            base_time -= (base_seq - ext) * FRAME_SEC
            base_seq = ext
            due = base_time
        if arr > due:
            late += 1
    return late


def analyze_call(prefix: str, buffer_ms: float = 80.0, sort_csv: bool = True) -> dict:
    csv_path = prefix + "_receiver.csv"
    rx_json_path = prefix + "_receiver.json"
    tx_json_path = prefix + "_sender.json"

    rows = load_and_sort_csv(csv_path, write_back=sort_csv)
    rx_meta = json.load(open(rx_json_path)) if os.path.exists(rx_json_path) else {}
    tx_meta = json.load(open(tx_json_path)) if os.path.exists(tx_json_path) else {}

    seen_ext = set()
    arrived = []
    owds = []
    for r in rows:
        if r["status"] in ("lost", "duplicate") or not r["arrival_time"]:
            continue
        ext = int(r["ext_seq"])
        if ext in seen_ext:
            continue
        seen_ext.add(ext)
        arrived.append(r)
        if r["owd_ms"]:
            owds.append(float(r["owd_ms"]))

    received = len(arrived)
    if "sent" in tx_meta:
        sent = int(tx_meta["sent"])
    elif seen_ext:
        sent = max(seen_ext) - min(seen_ext) + 1
    else:
        sent = int(rx_meta.get("expected", 0))

    lost = max(0, sent - received)
    late = recount_late(arrived, buffer_ms)
    effective_lost = lost + late

    loss_pct = (lost / sent * 100.0) if sent else 0.0
    late_loss_pct = (late / sent * 100.0) if sent else 0.0
    eff_loss_pct = (effective_lost / sent * 100.0) if sent else 0.0
    owd_mean = statistics.fmean(owds) if owds else float(rx_meta.get("owd_mean_ms", 0.0))
    jitter_ms = float(rx_meta.get("jitter_ms", 0.0))

    emodel = score_call(owd_mean_ms=owd_mean, jitter_buffer_ms=buffer_ms,
                        effective_loss_pct=eff_loss_pct)
    return {
        "prefix": prefix,
        "buffer_ms": float(buffer_ms),
        "sent": sent,
        "received": received,
        "lost": lost,
        "late": late,
        "loss_pct": round(loss_pct, 3),
        "late_loss_pct": round(late_loss_pct, 3),
        "effective_loss_pct": round(eff_loss_pct, 3),
        "jitter_ms": round(jitter_ms, 3),
        "owd_mean_ms": round(owd_mean, 3),
        "total_delay_ms": emodel.total_delay_ms,
        "r_factor": emodel.r_factor,
        "mos": emodel.mos,
        "quality": emodel.quality,
        "late_sends": int(tx_meta.get("late_sends", 0)),
    }


def score_buffers(prefix: str, buffers_ms: Iterable[float], sort_csv: bool = True) -> List[dict]:
    results = []
    for i, b in enumerate(buffers_ms):
        results.append(analyze_call(prefix, buffer_ms=b, sort_csv=(sort_csv and i == 0)))
    return results


def main(argv: Optional[List[str]] = None) -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--prefix", required=True, help="result prefix, e.g. results/verify_fifo")
    p.add_argument("--buffer-ms", type=float, nargs="+", default=[80.0],
                   help="jitter buffer delay(s) in ms to evaluate (default: 80)")
    p.add_argument("--no-sort", action="store_true", help="do not rewrite receiver CSV sorted")
    p.add_argument("--out", default=None, help="optional JSON path to save report")
    args = p.parse_args(argv)

    reports = score_buffers(args.prefix, args.buffer_ms, sort_csv=not args.no_sort)
    for rep in reports:
        print(f"[{rep['prefix']} | buffer={rep['buffer_ms']:.0f}ms] "
              f"sent={rep['sent']} rx={rep['received']} lost={rep['lost']} late={rep['late']} "
              f"eff_loss={rep['effective_loss_pct']:.2f}% owd={rep['owd_mean_ms']:.2f}ms "
              f"delay={rep['total_delay_ms']:.1f}ms R={rep['r_factor']:.1f} MOS={rep['mos']:.2f} ({rep['quality']})")
    if args.out:
        with open(args.out, "w") as f:
            json.dump(reports if len(reports) > 1 else reports[0], f, indent=2)


if __name__ == "__main__":
    main()

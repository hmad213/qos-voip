import argparse
import asyncio
import csv
import dataclasses
import json
import os
import sys

from src.audio import wav_source
from src.audio.wav_source import WavFormatError
from src.config import CALLEE_ADDRESS, DSCP_EF, RTP_PORT, TCP_PORT
from src.rtp.rtcp import RtcpListener
from src.rtp.sender import RtpSender
from src.signaling.client import CallFailed, CallRejected, hangup, invite


async def main(args) -> int:
    try:
        frames = list(wav_source.frames(args.wav))      # load now: file I/O must not delay the first send
    except (OSError, WavFormatError) as e:
        print(f"Cannot read audio: {e}")
        return 1

    listener = RtcpListener(port=args.rtp_port + 1)
    try:
        await listener.start()
    except OSError as e:
        print(f"Cannot listen for RTCP on UDP {args.rtp_port + 1}: {e}")
        return 1

    try:
        try:
            call_info, reader, writer = await invite(args.peer, args.port, args.rtp_port)
        except (CallRejected, CallFailed) as e:
            print(f"Call failed: {e}")
            return 1
        print(f"Call {call_info['call_id']} established; sending {len(frames)} frames "
              f"({len(frames) * 0.02:.1f} s) to {call_info['peer_ip']}:{call_info['peer_rtp_port']}, "
              f"DSCP {args.dscp}", flush=True)

        sender = RtpSender(frames, call_info["peer_ip"], call_info["peer_rtp_port"],
                                local_port=args.rtp_port, tos=args.dscp << 2)
        try:
            await sender.run()
        finally:
            await asyncio.sleep(args.bye_wait)          # let the last packets reach the jitter buffer
            await hangup(call_info, writer)
            await asyncio.sleep(0.3)                    # the callee's final RTCP report arrives after BYE

        prefix = args.out_prefix or os.path.join("results", call_info["call_id"])
        os.makedirs(os.path.dirname(prefix) or ".", exist_ok=True)
        latest = listener.latest
        summary = {
            "call_id": call_info["call_id"], "peer_ip": call_info["peer_ip"], "dscp": args.dscp,
            "frames": len(frames), "sent": sender.sent, "late_sends": sender.late_sends,
            "max_lag_ms": round(sender.max_lag_ms, 2), "rtcp_reports": len(listener.reports),
            "last_rtcp": None if latest is None else dataclasses.asdict(latest),
        }
        with open(prefix + "_sender.json", "w") as f:
            json.dump(summary, f, indent=2)
        send_log = getattr(sender, "send_log", None)
        if send_log:
            with open(prefix + "_sender.csv", "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["seq", "send_time"])
                w.writerows((seq, f"{t:.6f}") for seq, t in send_log)

        print(f"Call finished: sent {sender.sent} packets, {len(listener.reports)} RTCP reports received")
        if latest is not None:
            print(f"  callee reports: cumulative lost {latest.cumulative_lost}, "
                  f"jitter {latest.jitter / 8:.2f} ms")
        if sender.late_sends:
            print(f"  WARNING: sender was late {sender.late_sends} times (max {sender.max_lag_ms:.1f} ms); "
                  f"this run includes sender-side jitter")
        return 0
    finally:
        listener.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--peer", default=CALLEE_ADDRESS, help="callee address (default: topology address)")
    p.add_argument("--port", type=int, default=TCP_PORT, help="callee signaling TCP port")
    p.add_argument("--rtp-port", type=int, default=RTP_PORT,
                   help="UDP port announced in the INVITE; RTCP reports arrive on this port + 1")
    p.add_argument("--wav", default="samples/speech_8k.wav", help="8 kHz mono 16-bit WAV to send")
    p.add_argument("--dscp", type=int, default=DSCP_EF, help="DSCP for the media (46 = EF, 0 = unmarked)")
    p.add_argument("--bye-wait", type=float, default=0.5,
                   help="seconds to wait after the last frame before BYE")
    p.add_argument("--out-prefix", default=None, help="output file prefix (default results/<call_id>)")
    args = p.parse_args()
    try:
        sys.exit(asyncio.run(main(args)))
    except KeyboardInterrupt:
        sys.exit(130)
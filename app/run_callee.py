import argparse
import asyncio
import json
import os
import random

from src.audio.wav_sink import WavSink
from src.config import RTP_PORT, TCP_PORT
from src.jitter.adaptive import AdaptiveJitterBuffer
from src.jitter.fixed import FixedJitterBuffer
from src.metrics.logger import PacketLogger
from src.metrics.stats import StreamStats
from src.rtp.receiver import RtpReceiver
from src.rtp.rtcp import ReceiverReporter
from src.signaling import server


def buffer_factory(text: str):
    # <type>:<delay>
    kind, _, value = text.partition(":")
    try:
        ms = float(value) if value else None
        if kind == "fixed":
            factory = lambda: FixedJitterBuffer(80 if ms is None else ms)
        elif kind == "adaptive":
            factory = lambda: AdaptiveJitterBuffer() if ms is None else AdaptiveJitterBuffer(ms)
        else:
            raise ValueError(kind)
        factory()                                   # fail now, not in the middle of a call
        return factory
    except ValueError:
        raise argparse.ArgumentTypeError("use fixed:<ms>, adaptive or adaptive:<initial ms>")


async def report_loop(rx: RtpReceiver, stats: StreamStats, info: dict) -> None:
    # the report names the sender's SSRC, which is only known after the first packet
    while rx.source_ssrc is None:
        await asyncio.sleep(0.05)
    reporter = ReceiverReporter(stats, random.getrandbits(32), rx.source_ssrc,
                                info["peer_ip"], peer_port=info["peer_rtp_port"] + 1)
    await reporter.run()                            # sends one last report when cancelled


async def main(args) -> None:
    state = {}
    done = asyncio.Event()

    async def on_start(info: dict) -> None:
        prefix = args.out_prefix or os.path.join("results", info["call_id"])
        os.makedirs(os.path.dirname(prefix) or ".", exist_ok=True)
        stats = StreamStats()
        logger = PacketLogger(prefix + "_receiver.csv")
        sink = WavSink(prefix + "_received.wav")
        rx = RtpReceiver(args.buffer(), stats=stats, sink=sink, logger=logger,
                         local_ip=args.bind, local_port=info["local_rtp_port"])
        try:
            await rx.start()
        except Exception:
            sink.close()
            logger.close()
            raise
        state.update(rx=rx, prefix=prefix,
                     reporter=asyncio.create_task(report_loop(rx, stats, info)))
        print(f"Receiving on UDP {args.bind}:{info['local_rtp_port']}, buffer {args.buffer_text}", flush=True)

    async def on_end(info: dict) -> None:
        try:
            rx = state["rx"]
            await asyncio.sleep(args.grace)         # let packets still in flight arrive
            await rx.stop()                         # plays out what is buffered, closes sink and logger
            state["reporter"].cancel()
            await asyncio.gather(state["reporter"], return_exceptions=True)

            summary = rx.summary()
            summary.update(call_id=info["call_id"], buffer=args.buffer_text,
                           peer_ip=info["peer_ip"], first_arrival=rx.first_arrival)
            with open(state["prefix"] + "_receiver.json", "w") as f:
                json.dump(summary, f, indent=2)
            print("Call summary:")
            for key in ("expected", "received", "lost", "late", "effective_loss_pct", "jitter_ms",
                        "owd_mean_ms", "owd_max_ms", "played", "concealed", "final_delay_ms"):
                print(f"  {key}: {summary[key]}")
            print(f"Files: {state['prefix']}_received.wav / _receiver.csv / _receiver.json", flush=True)
        finally:
            done.set()

    server.configure(rtp_port=args.rtp_port, start=on_start, end=on_end)
    srv = await asyncio.start_server(server.handle_client, args.bind, args.port)
    print(f"Callee listening: signaling TCP {args.bind}:{args.port}, media UDP {args.rtp_port}", flush=True)
    async with srv:
        if args.once:
            await done.wait()
            await asyncio.sleep(0.2)                # let the signaling connection close cleanly
        else:
            await srv.serve_forever()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--bind", default="0.0.0.0", help="address to listen on (default: all)")
    p.add_argument("--port", type=int, default=TCP_PORT, help="signaling TCP port")
    p.add_argument("--rtp-port", type=int, default=RTP_PORT, help="UDP port to receive media on")
    p.add_argument("--buffer", dest="buffer_text", default="fixed:80", metavar="SPEC",
                   help="fixed:<ms> | adaptive | adaptive:<initial ms> (default fixed:80)")
    p.add_argument("--out-prefix", default=None, help="output file prefix (default results/<call_id>)")
    p.add_argument("--grace", type=float, default=0.3, help="seconds to keep receiving after BYE")
    p.add_argument("--once", action="store_true", help="exit after the first call ends")
    args = p.parse_args()
    args.buffer = buffer_factory(args.buffer_text)
    try:
        asyncio.run(main(args))
    except KeyboardInterrupt:
        pass
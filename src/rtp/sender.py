import asyncio
import random
import time
from typing import Iterable

import numpy as np

from src.codec import g711
from src.config import (PACKET_TIME, RTP_PAYLOAD_TYPE, RTP_PORT, SAMPLE_RATE,
                        TIMESTAMP_INCREMENT, TOS_BYTE)
from src.rtp.packet import Packet, pack
from src.rtp.socket_utils import make_udp_socket

LATE_SEND_MS = 5                # a frame sent more than this after its deadline counts as late


class RtpSender:
    def __init__(self, frames: Iterable[np.ndarray], peer_ip: str, peer_port: int = RTP_PORT,
                 local_ip: str = "0.0.0.0", local_port: int = 0, tos: int = TOS_BYTE,
                 ssrc: int = None, first_seq: int = None):
        self.frames = frames
        self.peer = (peer_ip, peer_port)
        self.local_ip = local_ip
        self.local_port = local_port
        self.tos = tos
        self.frame_time = PACKET_TIME / 1000
        self.ssrc = random.getrandbits(32) if ssrc is None else ssrc
        self.sequence_number = random.getrandbits(16) if first_seq is None else first_seq & 0xFFFF

        self.sent = 0
        self.late_sends = 0
        self.max_lag_ms = 0.0
        self.send_log: list[tuple[int, float]] = []

    async def run(self) -> None:
        encoded_frames = [g711.encode(frame) for frame in self.frames]
        loop = asyncio.get_running_loop()
        sock = make_udp_socket(self.local_ip, self.local_port, self.tos)
        transport, _ = await loop.create_datagram_endpoint(asyncio.DatagramProtocol, sock=sock)
        try:
            timestamp = int(time.time() * SAMPLE_RATE) & 0xFFFFFFFF
            deadline = time.perf_counter()
            for payload in encoded_frames:
                wait = deadline - time.perf_counter()
                if wait > 0.002:
                    await asyncio.sleep(wait - 0.0015)
                while time.perf_counter() < deadline:
                    pass

                lag_ms = (time.perf_counter() - deadline) * 1000
                self.max_lag_ms = max(self.max_lag_ms, lag_ms)
                if lag_ms > LATE_SEND_MS:
                    self.late_sends += 1

                packet = Packet(payload_type=RTP_PAYLOAD_TYPE,
                                sequence_number=self.sequence_number,
                                timestamp=timestamp,
                                ssrc=self.ssrc,
                                payload=payload,
                                marker=(self.sent == 0))
                send_time = time.time()
                transport.sendto(pack(packet), self.peer)
                self.send_log.append((self.sequence_number, send_time))

                self.sent += 1
                self.sequence_number = (self.sequence_number + 1) & 0xFFFF
                timestamp = (timestamp + TIMESTAMP_INCREMENT) & 0xFFFFFFFF
                deadline += self.frame_time
        finally:
            transport.close()

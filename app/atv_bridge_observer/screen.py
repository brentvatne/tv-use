# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep the TV's live screen video open while it is in use and return its latest frame."""

import asyncio
import logging
import struct
import time
from contextlib import suppress

from pymobiledevice3.remote.core_device.display_service import DisplayService
from pymobiledevice3.remote.core_device.screen_stream import depacketize_hevc, open_media_receiver

# tvOS draws a red frame around the picture while the stream is open, so close it soon after the last request.
IDLE_S = 20
START_S = 5
# The screen can be still, so a request does not insist on a newer frame.
FRESH_S = 0.15


def receiver_report(ours, theirs, highest):
    """An RTCP receiver report and source description. Without one a second, tvOS ends the stream after 20 s."""
    report = struct.pack("!BBHIIIIIII", 0x81, 201, 7, ours, theirs, 0, highest, 0, 0, 0)
    return report + struct.pack("!BBHII", 0x81, 202, 2, ours, 0x01000000)


class Pictures:
    """Turn RTP packets into complete HEVC pictures."""

    def __init__(self):
        self.fragment = bytearray()
        self.nals = []
        self.highest = None

    def add(self, packet):
        """Return a picture's bytes when this packet completes one. Raise if a packet was lost."""
        if len(packet) < 12 or 64 <= packet[1] & 127 <= 95:
            return None
        sequence = int.from_bytes(packet[2:4], "big")
        if self.highest is not None and (sequence - self.highest) & 0xFFFF != 1:
            raise ConnectionError("The screen video lost a packet")
        self.highest = sequence if self.highest is None else self.highest + 1
        start = 12 + 4 * (packet[0] & 15)
        if packet[0] & 16:
            start += 4 + 4 * int.from_bytes(packet[start + 2 : start + 4], "big")
        payload = packet[start:]
        if packet[0] & 32:
            payload = payload[: -payload[-1]]
        depacketize_hevc(payload, self.fragment, self.nals)
        if not packet[1] & 128:
            return None
        picture = b"".join(b"\0\0\0\1" + nal for nal in self.nals)
        self.nals.clear()
        return picture


class LiveScreen:
    def __init__(self, open_tunnel):
        self.open_tunnel = open_tunnel
        self.task = None
        self.lock = asyncio.Lock()
        self.reset()

    def reset(self):
        self.latest = None
        self.used = time.monotonic()
        self.arrived = asyncio.Event()

    async def frame(self):
        """Return the current picture as an image, opening the stream if needed."""
        async with self.lock:
            self.used = time.monotonic()
            if self.task is None or self.task.done():
                self.reset()
                self.task = asyncio.create_task(self.run())
            task = self.task
            self.arrived.clear()
            arrival = asyncio.create_task(self.arrived.wait())
            try:
                await asyncio.wait({arrival, task}, timeout=FRESH_S if self.latest else START_S,
                                   return_when=asyncio.FIRST_COMPLETED)
            finally:
                arrival.cancel()
            if task.done() and not task.cancelled():
                task.result()
            if self.latest is None or task.done():
                raise ConnectionError("The TV sent no screen video")
            return await asyncio.to_thread(self.latest.to_image)

    async def run(self):
        rsd = await self.open_tunnel()
        async with DisplayService(rsd) as service:
            transport, address = open_media_receiver(service, (4 << 20, 1 << 20))
            tasks = []
            try:
                answer = await service.start_video_stream(
                    receiver_ip=address, receiver_port=transport.port, sender_ip=rsd.service.address[0]
                )
                pictures, queue = Pictures(), asyncio.Queue()
                tasks = [
                    asyncio.create_task(self.receive(transport, pictures, queue)),
                    asyncio.create_task(self.decode(queue)),
                    asyncio.create_task(self.report(transport, rsd.service.address[0], answer, pictures)),
                    asyncio.create_task(self.idle()),
                ]
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                transport.close()
                with suppress(Exception):
                    async with asyncio.timeout(2):
                        await service.stop_media_stream(stop_all=True)

    @staticmethod
    async def receive(transport, pictures, queue):
        while True:
            if picture := pictures.add(await transport.recv()):
                queue.put_nowait(picture)

    async def decode(self, queue):
        import av  # Installed only on Linux, where the bridge runs.

        decoder = av.CodecContext.create("hevc", "r")
        # Frame threading would hold back the newest pictures.
        decoder.thread_type = "SLICE"
        while True:
            batch = [await queue.get()]
            while not queue.empty():
                batch.append(queue.get_nowait())
            frames = await asyncio.to_thread(lambda: [f for data in batch for f in decoder.decode(av.Packet(data))])
            if frames:
                self.latest = frames[-1]
                self.arrived.set()

    @staticmethod
    async def report(transport, address, answer, pictures):
        config = answer["connection"]["streamConfig"]
        # The TV names these from its own side.
        ours, theirs, port = (int(config[key]) for key in ("RemoteSSRC", "LocalSSRC", "SourcePort"))
        while True:
            await asyncio.sleep(1)
            await transport.sendto(receiver_report(ours, theirs, (pictures.highest or 0) & 0xFFFFFFFF), address, port)

    async def idle(self):
        while (left := self.used + IDLE_S - time.monotonic()) > 0:
            await asyncio.sleep(left)

    async def stop(self):
        if self.task:
            task, self.task = self.task, None
            task.cancel()
            result, = await asyncio.gather(task, return_exceptions=True)
            if isinstance(result, Exception):
                logging.info("Screen video ended (%s)", type(result).__name__)

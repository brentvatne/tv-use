"""The live screen video that replaces screenshots."""

import asyncio
import struct
from types import SimpleNamespace

import pytest
from PIL import Image

from atv_bridge_observer import screen
from atv_bridge_observer.screen import LiveScreen, Pictures, receiver_report


def packet(sequence, payload, last=False):
    return struct.pack("!BBHII", 0x80, 100 | (128 if last else 0), sequence & 0xFFFF, 0, 7) + payload


def test_joins_packets_into_one_picture_across_a_sequence_wrap():
    pictures = Pictures()
    assert pictures.add(packet(65535, b"\x40\x01ab")) is None
    assert pictures.add(packet(0, b"\x42\x01cd", last=True)) == b"\0\0\0\1\x40\x01ab\0\0\0\1\x42\x01cd"
    assert pictures.highest == 65536


def test_a_lost_packet_ends_the_stream():
    pictures = Pictures()
    pictures.add(packet(1, b"\x40\x01ab"))
    with pytest.raises(ConnectionError):
        pictures.add(packet(3, b"\x40\x01ab"))


def test_receiver_report_layout():
    report = receiver_report(1, 2, 3)
    assert len(report) == 44
    assert report[:4] == b"\x81\xc9\x00\x07" and report[32:36] == b"\x81\xca\x00\x02"
    assert struct.unpack("!IIIII", report[4:24]) == (1, 2, 0, 3, 0)


def streaming(live, frames):
    starts = []

    async def run():
        starts.append(1)
        for frame in frames:
            live.latest = SimpleNamespace(to_image=lambda frame=frame: frame)
            live.arrived.set()
            await asyncio.sleep(0)
        await live.idle()

    live.run = run
    return starts


async def test_frames_share_one_stream_that_closes_when_idle(monkeypatch):
    monkeypatch.setattr(screen, "IDLE_S", 0.3)
    live = LiveScreen(None)
    starts = streaming(live, [Image.new("RGB", (4, 2))])
    assert (await live.frame()).size == (4, 2)
    assert (await live.frame()).size == (4, 2)
    assert len(starts) == 1
    await asyncio.wait_for(live.task, 2)
    await live.frame()
    assert len(starts) == 2
    await live.stop()


async def test_stream_failure_reaches_the_caller_and_the_next_request_retries():
    live = LiveScreen(None)
    calls = []

    async def run():
        calls.append(1)
        raise ConnectionError("no developer image")

    live.run = run
    for _ in range(2):
        with pytest.raises(ConnectionError):
            await live.frame()
    assert len(calls) == 2


async def test_stopping_during_a_request_reports_a_connection_error():
    live = LiveScreen(None)
    live.run = lambda: asyncio.sleep(60)
    request = asyncio.create_task(live.frame())
    await asyncio.sleep(0.05)
    await live.stop()
    with pytest.raises(ConnectionError):
        await request

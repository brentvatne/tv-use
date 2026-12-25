# SPDX-License-Identifier: GPL-3.0-or-later
"""Press the remote's Mute button through Apple's developer services."""

import asyncio
from contextlib import suppress

from pymobiledevice3.remote.core_device.display_service import DisplayService
from pymobiledevice3.remote.core_device.hid_service import (
    HID_BUTTON_STATE_DOWN,
    HID_BUTTON_STATE_UP,
    IndigoHIDService,
)
from pymobiledevice3.remote.core_device.screen_stream import open_media_receiver

MUTE = (0x0C, 0xE2)


async def press_mute(rsd):
    """tvOS accepts virtual buttons only while a stream is open. A sound stream shows nothing on the TV."""
    async with DisplayService(rsd) as display:
        transport, address = open_media_receiver(display, (4 << 20, 1 << 20))
        try:
            await display.start_audio_stream(
                receiver_ip=address, receiver_port=transport.port, sender_ip=rsd.service.address[0]
            )
            async with IndigoHIDService(rsd) as buttons:
                await buttons.send_button(*MUTE, HID_BUTTON_STATE_DOWN)
                await asyncio.sleep(0.05)
                await buttons.send_button(*MUTE, HID_BUTTON_STATE_UP)
                await asyncio.sleep(0.2)
        finally:
            transport.close()
            with suppress(Exception):
                async with asyncio.timeout(2):
                    await display.stop_media_stream(stop_all=True)

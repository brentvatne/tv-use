"""Launches that meet a late Open dialog, a screen saver, or a plain-language YouTube request."""

import base64
from unittest.mock import AsyncMock

import pytest

from atv_bridge_app.tools import deep_link, public
from atv_bridge_app.tools.deep_link import confirm_custom_link

YOUTUBE = {"com.google.ios.youtube": "YouTube"}


@pytest.fixture
async def paired(service, monkeypatch):
    await service.engine.ensure()
    service.tools.play_timeout = 3
    monkeypatch.setattr(service.operations.state, "receiver", lambda kind: {"paired": True})
    service.tools.press = AsyncMock()
    yield service


async def test_waits_for_a_late_open_dialog_and_accepts_it_once(paired, monkeypatch):
    shots = iter([False, False, True])
    monkeypatch.setattr(deep_link, "confirmed_open_image", lambda png, names: next(shots))

    async def observer(method, **_):
        return {"png": base64.b64encode(b"x").decode()} if method == "screenshot" else {"items": [], "focused": None}

    paired.observer.call = observer
    await confirm_custom_link(paired.tools, YOUTUBE)
    paired.tools.press.assert_awaited_once_with("select", switching_app=True)


async def test_stops_waiting_when_playback_starts(paired, monkeypatch):
    checks = []
    monkeypatch.setattr(deep_link, "confirmed_open_image", lambda png, names: bool(checks.append(1)))
    (await paired.engine.ensure()).media = {"state": "playing", "title": "x"}

    async def observer(method, **_):
        return {"png": base64.b64encode(b"x").decode()} if method == "screenshot" else {"items": [], "focused": None}

    paired.observer.call = observer
    await confirm_custom_link(paired.tools, YOUTUBE)
    assert len(checks) == 1
    paired.tools.press.assert_not_awaited()


async def test_accepts_the_dialog_while_the_previous_video_still_plays(paired, monkeypatch):
    shots = iter([False, True])
    monkeypatch.setattr(deep_link, "confirmed_open_image", lambda png, names: next(shots))
    before = {"state": "playing", "title": "Previous"}
    (await paired.engine.ensure()).media = dict(before)

    async def observer(method, **_):
        return {"png": base64.b64encode(b"x").decode()} if method == "screenshot" else {"items": [], "focused": None}

    paired.observer.call = observer
    await confirm_custom_link(paired.tools, YOUTUBE, before)
    paired.tools.press.assert_awaited_once_with("select", switching_app=True)


async def test_exits_a_screen_saver_that_reports_power_on(paired):
    paired.engine.last_power = "on"
    showing = [True]

    async def observer(method, **_):
        bundle = "com.apple.IdleScreen" if showing[0] else "com.apple.HeadBoard"
        item = {"caption": "Aerials" if showing[0] else "Netflix", "uid": "1"}
        return {"items": [item], "focused": None if showing[0] else item, "app": {"bundle_id": bundle, "name": bundle}}

    async def press(key, *_, **__):
        assert key == "menu"
        showing[0] = False

    paired.observer.call, paired.tools.press = observer, AsyncMock(side_effect=press)
    await paired.tools.prepare_ui()
    paired.tools.press.assert_awaited_once()


async def test_youtube_title_plays_the_first_search_result(service, monkeypatch):
    await service.engine.ensure()
    find = AsyncMock(return_value="dQw4w9WgXcQ")
    monkeypatch.setattr(public, "find_youtube_video", find)
    r = await service.tools.call("tv_play", {"app": "YouTube", "title": "relaxing dog music"})
    assert r["ok"] and r["data"]["path"] == "youtube", r
    find.assert_awaited_once_with("relaxing dog music")

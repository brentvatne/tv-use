"""Launches that meet a late Open dialog, a screen saver, or a plain-language YouTube request."""

import base64
from unittest.mock import AsyncMock

import pytest

from atv_bridge_app.state import Fault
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


HOME = {"items": [{"label": "HeadBoard"}, {"label": "Settings", "uid": "s"}], "focused": {"label": "Settings", "uid": "s"},
        "app": {"bundle_id": "com.apple.HeadBoard", "name": "Home"}}
PICKER = {"items": [{"label": n, "uid": n} for n in ("Alex", "Sam", "Add Profile")], "focused": {"label": "Alex", "uid": "Alex"},
          "app": {"bundle_id": "com.apple.TVSystemUIService", "name": "System UI"}}


@pytest.fixture
def picker(paired):
    """A profile picker that shows while showing[0] is true and closes on Select."""
    showing = [True]

    async def observer(method, **_):
        return PICKER if showing[0] else HOME

    async def press(key, *_, **__):
        if key == "select":
            showing[0] = False

    paired.observer.call = observer
    paired.tools.press = AsyncMock(side_effect=press)
    paired.tools.default_profile = "Alex"
    paired.engine.last_power = "on"
    return paired.tools, showing


async def test_waits_for_a_picker_that_follows_the_screen_saver(paired, picker, monkeypatch):
    tools, showing = picker
    showing[0] = False
    reads = []

    async def observer(method, **_):
        reads.append(method)
        if len(reads) == 1:
            return {"items": [{"label": "Aerials"}], "focused": None, "app": {"bundle_id": "com.apple.IdleScreen"}}
        if len(reads) == 6:
            showing[0] = True
        return PICKER if showing[0] else HOME

    paired.observer.call = observer
    await tools.prepare_ui()
    assert tools.action_evidence == ["Exited screen saver", "tvOS profile: Alex"]


async def test_no_picker_wait_without_a_screen_saver(picker):
    tools, showing = picker
    showing[0] = False
    tools.picker_wait = 60
    await tools.prepare_ui()
    assert tools.action_evidence == []


@pytest.mark.parametrize("fails", [False, True])
async def test_launches_again_when_the_picker_covered_the_app(picker, fails):
    tools, showing = picker
    calls = []

    async def tv_play(**args):
        calls.append(args)
        if fails and showing[0]:
            raise Fault("uncertain", "Not verified.", "Look.")
        return public.outcome("Playing.", [], {})

    tools.tv_play = tv_play
    result = await tools.launch_past_picker("tv_play", {"youtube": "x"})
    assert calls == [{"youtube": "x"}] * 2
    assert result["ok"] and result["screen"]["app"]["id"] == "com.apple.HeadBoard"


async def test_never_reports_success_behind_a_picker(picker):
    tools, _ = picker
    tools.press = AsyncMock()  # Select does not close it.
    tools.tv_play = AsyncMock(return_value=public.outcome("Playing.", [], {}))
    with pytest.raises(Fault):
        await tools.launch_past_picker("tv_play", {"youtube": "x"})


async def test_does_not_repeat_a_menu_path_after_the_picker(picker):
    tools, _ = picker
    tools.tv_open = AsyncMock(return_value=public.outcome("Opened.", [], {}))
    with pytest.raises(Fault):
        await tools.launch_past_picker("tv_open", {"app": "Settings", "path": ["General"]})
    tools.tv_open.assert_awaited_once()


async def test_navigating_to_the_profile_just_chosen_succeeds(picker):
    tools, showing = picker
    showing[0] = False
    tools.action_evidence = ["tvOS profile: Alex"]
    result = await tools.tv_navigate("Alex", select=True)
    assert result["ok"] and result["verified"]
    tools.press.assert_not_awaited()

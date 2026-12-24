"""Search inside an app that behaves like Netflix: a tab bar, an unlabelled banner, title pages and its own keyboard."""

import pytest
from unittest.mock import AsyncMock

from atv_bridge_app.tools.navigation import navigate

NETFLIX = {"name": "Netflix", "bundle_id": "com.netflix.Netflix"}
TABS = ["Search", "Home", "Shows"]


class Netflix:
    def __init__(self, spot):
        self.spot, self.keys, self.text, self.playing = spot, [], "", None

    def view(self):
        if self.spot in ("Resume Episode, 77 percent complete", "Play from beginning"):
            labels = ["Resume Episode, 77 percent complete", "Play from beginning"]
        else:
            labels = TABS + (["Keyboard"] + (["queer eye", "Queer Eye"] if self.text else [])
                             if self.spot in ("Search", "Keyboard", "Queer Eye") else ["Play"])
        items = [{"caption": name, "uid": name, "pid": 1} for name in labels]
        focus = next((i for i in items if i["caption"] == self.spot), None)
        return {"items": items, "focused": focus, "app": NETFLIX}

    async def observer(self, method, **_):
        return self.view()

    async def press(self, key, *_):
        self.keys.append(key)
        page = "Resume Episode, 77 percent complete"
        moves = {
            (page, "menu"): "banner", (page, "down"): "Play from beginning",
            ("Play from beginning", "menu"): "banner", ("Play from beginning", "up"): page,
            ("banner", "up"): "Play", ("Play", "up"): "Home",
            ("Home", "left"): "Search", ("Home", "right"): "Shows", ("Shows", "left"): "Home",
            ("Home", "down"): "Play", ("Search", "right"): "Home", ("Search", "down"): "Keyboard",
            ("Keyboard", "up"): "Search", ("Queer Eye", "up"): "Keyboard", ("Queer Eye", "select"): page,
        }
        if self.text:
            moves["Keyboard", "down"] = "Queer Eye"
        if key == "select" and self.spot in (page, "Play from beginning"):
            self.playing = self.spot
        self.spot = moves.get((self.spot, key), self.spot)


@pytest.fixture
async def netflix(service):
    tv = await service.engine.ensure()
    ui = Netflix("Home")
    status = tv.status

    async def with_keyboard():
        media = {"state": "playing", "title": "Queer Eye"} if ui.playing else None
        return await status() | {"keyboard_focused": ui.spot == "Keyboard", "now_playing": media}

    async def type_text(text, clear):
        assert ui.spot == "Keyboard"
        ui.text = text
        return True

    tv.status, tv.type, tv.hid = with_keyboard, type_text, ui.press
    tv.apps = AsyncMock(return_value=[NETFLIX])
    service.observer.call = ui.observer
    yield service, ui


@pytest.mark.parametrize("spot", ["Home", "Search", "Keyboard", "banner", "Resume Episode, 77 percent complete"])
async def test_search_reaches_the_keyboard_from_any_screen(netflix, spot):
    service, ui = netflix
    ui.spot = spot
    r = await service.tools.call("tv_open", {"app": "Netflix", "search": "queer eye"})
    assert r["ok"] and r["verified"], r
    assert ui.text == "queer eye" and ui.spot == "Keyboard"
    assert len(ui.keys) <= 7, ui.keys


async def test_play_resumes_instead_of_restarting(netflix):
    service, ui = netflix
    await service.tools.call("tv_play", {"app": "Netflix", "title": "queer eye"})
    assert ui.playing.startswith("Resume")


async def test_control_that_shares_its_label_with_a_caption():
    names, at, keys = ["Alex", "Sam", "Kim"], 1, []

    async def observe():
        items = [{"label": n, "uid": f"caption{i}"} for i, n in enumerate(names)]
        focus = {"label": names[at], "uid": f"control{at}"}
        return focus, items[: at + 1] + [focus] + items[at + 1 :]

    async def press(key):
        nonlocal at
        keys.append(key)
        at = max(0, min(2, at + {"up": -1, "down": 1}.get(key, 0)))

    assert await navigate(observe, press, "Alex", select=True) == ["up", "select"]

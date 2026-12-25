"""The Mute key, which is a toggle the TV gives no answer about."""

from unittest.mock import AsyncMock

import pytest

from atv_bridge_app.atv.discovery import Resolver
from atv_bridge_app.observer import ReceiverObserver
from atv_bridge_app.state import Fault, State


async def test_mute_is_one_press_without_a_screen_read(service):
    await service.engine.ensure()
    service.observer.call = AsyncMock(return_value={"items": [], "focused": None})
    service.tools.prepare_action = AsyncMock()
    result = await service.tools.call("tv_remote", {"keys": ["mute"]})
    assert result["ok"] and not result["verified"]
    assert [c.args[0] for c in service.observer.call.await_args_list].count("mute") == 1
    service.tools.prepare_action.assert_not_awaited()


async def test_mute_is_refused_among_other_keys(service):
    result = await service.tools.call("tv_remote", {"keys": ["mute", "select"]})
    assert result["error"]["code"] == "invalid_arguments"


async def test_a_failed_press_is_never_repeated(tmp_path):
    state = State(tmp_path)
    state.save_pairings(remote_pairing={"path": "observer/remote.plist"})
    resolver = Resolver("192.0.2.15", state)
    resolver.host = AsyncMock(return_value="192.0.2.15")
    observer = ReceiverObserver(resolver, state)
    observer.transport.call = AsyncMock(side_effect=Fault("observer_failed", "Tunnel failed.", "Reconnect."))
    with pytest.raises(Fault):
        await observer.call("mute")
    observer.transport.call.assert_awaited_once_with("mute")
    await observer.close()

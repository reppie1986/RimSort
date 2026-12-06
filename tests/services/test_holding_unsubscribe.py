"""Use a fake Steam client: tests must never mutate host subscriptions."""

from queue import Queue
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.utils.steam import holding_unsubscribe


def fake_session(
    monkeypatch: pytest.MonkeyPatch,
    steam: MagicMock,
    ids: list[str],
    offline: bool = False,
) -> list[dict[str, str]]:
    clock = [0.0]

    def sleep(seconds: float) -> None:
        clock[0] += seconds

    interface = MagicMock(steamworks=steam, steam_not_running=offline)
    monkeypatch.setattr(
        holding_unsubscribe, "SteamworksInterface", lambda **kwargs: interface
    )
    monkeypatch.setattr(holding_unsubscribe, "sleep", sleep)
    monkeypatch.setattr(holding_unsubscribe, "monotonic", lambda: clock[0])
    events: Queue[dict[str, str]] = Queue()
    holding_unsubscribe.unsubscribe_preserved(ids, "unused", events)  # type: ignore[arg-type]
    return [events.get_nowait() for _ in range(events.qsize())]


@pytest.mark.parametrize(
    "outcome",
    [
        "confirmed",
        "already_absent",
        "list_only",
        "state_only",
        "account_changed",
        "account_changed_absent",
        "offline",
        "no_ack",
        "rejected",
    ],
)
def test_subscription_outcomes_require_both_observations(
    monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    steam = MagicMock()
    steam.Users.GetSteamID.return_value = 456
    if outcome.startswith("account_changed"):
        steam.Users.GetSteamID.side_effect = [456, 789]
    absent = outcome in {"already_absent", "account_changed_absent"}
    steam.Workshop.GetSubscribedItems.return_value = [] if absent else [123]
    steam.Workshop.GetItemState.return_value = 0 if absent else 1

    def unsubscribe(item: int) -> None:
        assert item == 123
        steam.Workshop.SetItemUnsubscribedCallback.assert_called_once()
        if outcome in {"confirmed", "list_only", "no_ack", "rejected"}:
            steam.Workshop.GetSubscribedItems.return_value = []
        if outcome in {"confirmed", "state_only", "no_ack", "rejected"}:
            steam.Workshop.GetItemState.return_value = 0
        if outcome != "no_ack":
            callback = steam.Workshop.SetItemUnsubscribedCallback.call_args.args[0]
            callback(
                SimpleNamespace(
                    publishedFileId=item, result=2 if outcome == "rejected" else 1
                )
            )

    steam.Workshop.UnsubscribeItem.side_effect = unsubscribe
    messages = fake_session(monkeypatch, steam, ["123"], outcome == "offline")
    kinds = [message["kind"] for message in messages]
    assert kinds[-1] == "done"
    if outcome in {"confirmed", "already_absent"}:
        assert "confirmed" in kinds and "unknown" not in kinds
    elif outcome.startswith("account_changed") or outcome in {"offline", "rejected"}:
        assert "error" in kinds and "confirmed" not in kinds
    else:
        assert "unknown" in kinds and "confirmed" not in kinds
    if outcome == "offline" or outcome.startswith("account_changed"):
        steam.Workshop.UnsubscribeItem.assert_not_called()
    if outcome != "offline":
        assert steam.Workshop.SuspendDownloads.call_args_list[0].args == (True,)
        assert steam.Workshop.SuspendDownloads.call_args_list[-1].args == (False,)
    steam.Workshop.SubscribeItem.assert_not_called()
    steam.Workshop.DownloadItem.assert_not_called()


def test_native_single_callback_slot_is_awaited_and_transient_absence_is_not_confirmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steam = MagicMock()
    steam.Users.GetSteamID.return_value = 456
    subscribed = {123, 456}
    pending: list[int] = []
    calls: list[int] = []
    ticks = [0]
    steam.Workshop.GetSubscribedItems.side_effect = lambda: list(subscribed)
    steam.Workshop.GetItemState.side_effect = lambda item: int(item in subscribed)

    def request(item: int) -> None:
        assert not pending, "Next request would overwrite the native callback slot"
        calls.append(item)
        pending.append(item)
        subscribed.discard(item)  # Local flags change before the server replies.
        ticks[0] = 0

    def pump() -> None:
        if pending:
            ticks[0] += 1
            if ticks[0] == 2:
                subscribed.add(
                    pending[0]
                )  # Startup subscription refresh races the request.
            if ticks[0] == 5:
                item = pending.pop()
                subscribed.discard(item)
                callback = steam.Workshop.SetItemUnsubscribedCallback.call_args.args[0]
                callback(SimpleNamespace(publishedFileId=item, result=1))

    steam.Workshop.UnsubscribeItem.side_effect = request
    steam.run_callbacks.side_effect = pump
    messages = fake_session(monkeypatch, steam, ["123", "456"])
    assert calls == [123, 456]
    assert [message["kind"] for message in messages] == [
        "account",
        "requested",
        "confirmed",
        "requested",
        "confirmed",
        "done",
    ]
    assert not subscribed and not pending

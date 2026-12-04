"""Use a fake Steam client: tests must never mutate host subscriptions."""

from queue import Queue
from unittest.mock import MagicMock

import pytest

from app.utils.steam import holding_unsubscribe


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
    clock = [0.0]

    def sleep(seconds: float) -> None:
        clock[0] += 10

    def unsubscribe(item: int) -> None:
        assert item == 123
        steam.Workshop.SetItemUnsubscribedCallback.assert_called_once()
        if outcome in {"confirmed", "list_only"}:
            steam.Workshop.GetSubscribedItems.return_value = []
        if outcome in {"confirmed", "state_only"}:
            steam.Workshop.GetItemState.return_value = 0

    steam.Workshop.UnsubscribeItem.side_effect = unsubscribe
    interface = MagicMock(steamworks=steam, steam_not_running=outcome == "offline")
    monkeypatch.setattr(
        holding_unsubscribe, "SteamworksInterface", lambda **kwargs: interface
    )
    monkeypatch.setattr(holding_unsubscribe, "sleep", sleep)
    monkeypatch.setattr(holding_unsubscribe, "monotonic", lambda: clock[0])
    events: Queue[dict[str, str]] = Queue()
    holding_unsubscribe.unsubscribe_preserved(["123"], "unused", events)  # type: ignore[arg-type]
    messages = [events.get_nowait() for _ in range(events.qsize())]
    kinds = [message["kind"] for message in messages]
    assert kinds[-1] == "done"
    if outcome in {"confirmed", "already_absent"}:
        assert "confirmed" in kinds and "unknown" not in kinds
    elif outcome.startswith("account_changed") or outcome == "offline":
        assert "error" in kinds and "confirmed" not in kinds
    else:
        assert "unknown" in kinds and "confirmed" not in kinds
    if outcome in {"already_absent", "offline"} or outcome.startswith(
        "account_changed"
    ):
        steam.Workshop.UnsubscribeItem.assert_not_called()

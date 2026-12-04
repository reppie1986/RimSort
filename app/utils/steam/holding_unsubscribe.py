"""An isolated Steam worker with explicit per-item subscription observations."""

from __future__ import annotations

from multiprocessing.queues import Queue
from time import monotonic, sleep

from app.utils.steam.steamworks.wrapper import SteamworksInterface


def unsubscribe_preserved(
    ids: list[str], libs: str, events: Queue[dict[str, str]]
) -> None:
    interface: SteamworksInterface | None = None
    try:
        interface = SteamworksInterface(callbacks=False, _libs=libs)
        if interface.steam_not_running or not interface.steamworks.loaded():
            raise RuntimeError("Steam client is unavailable")
        steam = interface.steamworks
        account = str(steam.Users.GetSteamID())
        if account == "0":
            raise RuntimeError("Steam account is unavailable")
        events.put({"kind": "account", "account": account})
        steam.Workshop.SetItemUnsubscribedCallback(lambda *args: None)
        pending = set(ids)
        subscribed = {str(int(value)) for value in steam.Workshop.GetSubscribedItems()}
        for item in ids:
            if str(steam.Users.GetSteamID()) != account:
                raise RuntimeError("Steam account changed during the batch")
            if (
                item not in subscribed
                and not int(steam.Workshop.GetItemState(int(item))) & 1
            ):
                events.put({"kind": "confirmed", "id": item})
                pending.discard(item)
                continue
            events.put({"kind": "requested", "id": item})
            steam.Workshop.UnsubscribeItem(int(item))
            steam.run_callbacks()
            sleep(0.1)
        deadline = monotonic() + 30
        while pending and monotonic() < deadline:
            steam.run_callbacks()
            if str(steam.Users.GetSteamID()) != account:
                raise RuntimeError("Steam account changed during the batch")
            subscribed = {
                str(int(value)) for value in steam.Workshop.GetSubscribedItems()
            }
            for item in list(pending):
                if (
                    item not in subscribed
                    and not int(steam.Workshop.GetItemState(int(item))) & 1
                ):
                    pending.remove(item)
                    events.put({"kind": "confirmed", "id": item})
            sleep(0.1)
        for item in pending:
            events.put({"kind": "unknown", "id": item})
    except Exception as exc:
        events.put({"kind": "error", "detail": f"{type(exc).__name__}: {exc}"})
    finally:
        try:
            if interface is not None:
                interface.steamworks.unload()
        finally:
            events.put({"kind": "done"})

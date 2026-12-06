"""An isolated Steam worker with explicit per-item subscription observations."""

from __future__ import annotations

from multiprocessing.queues import Queue
from operator import attrgetter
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
        steam.Workshop.SuspendDownloads(True)
        account = str(steam.Users.GetSteamID())
        if account == "0":
            raise RuntimeError("Steam account is unavailable")
        events.put({"kind": "account", "account": account})
        replies: dict[str, int] = {}

        def completed(result: object) -> None:
            item_id, code = attrgetter("publishedFileId", "result")(result)
            replies[str(item_id)] = int(code)

        steam.Workshop.SetItemUnsubscribedCallback(completed)
        # The native wrapper has one CCallResult slot: await each reply before
        # issuing the next request, otherwise that request replaces the slot.
        for item in dict.fromkeys(ids):
            if str(steam.Users.GetSteamID()) != account:
                raise RuntimeError("Steam account changed during the batch")
            events.put({"kind": "requested", "id": item})
            steam.Workshop.UnsubscribeItem(int(item))
            deadline = monotonic() + 10
            absent_since: float | None = None
            while monotonic() < deadline:
                steam.run_callbacks()
                if str(steam.Users.GetSteamID()) != account:
                    raise RuntimeError("Steam account changed during the batch")
                subscribed = {
                    str(int(value)) for value in steam.Workshop.GetSubscribedItems()
                }
                absent = (
                    item not in subscribed
                    and not int(steam.Workshop.GetItemState(int(item))) & 1
                )
                if item in replies and replies[item] != 1:
                    raise RuntimeError(
                        f"Steam rejected unsubscribe for {item}: result {replies[item]}"
                    )
                if absent and replies.get(item) == 1:
                    if absent_since is None:
                        absent_since = monotonic()
                    if monotonic() - absent_since >= 1:
                        events.put({"kind": "confirmed", "id": item})
                        break
                else:
                    absent_since = None
                sleep(0.1)
            else:
                events.put({"kind": "unknown", "id": item})
                raise TimeoutError(
                    f"Steam unsubscribe confirmation timed out for {item}"
                )
    except Exception as exc:
        events.put({"kind": "error", "detail": f"{type(exc).__name__}: {exc}"})
    finally:
        try:
            if interface is not None:
                try:
                    if (
                        not interface.steam_not_running
                        and interface.steamworks.loaded()
                    ):
                        interface.steamworks.Workshop.SuspendDownloads(False)
                finally:
                    interface.steamworks.unload()
        finally:
            events.put({"kind": "done"})

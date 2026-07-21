"""y-websocket-compatible WebSocket server for Forge (M7 — Multiplayer).

Run with::

    uv run python -m forge.collab.server --port 3103

The server speaks the standard y-websocket sync protocol so the
JavaScript ``y-websocket`` client connects directly. Each document is
addressed by a room name equal to the WebSocket URL path
(e.g. ``ws://localhost:3103/requirement/<uuid>``). Document state is
persisted to Forge Postgres via
:class:`forge.collab.persistence.YjsPersistence`, so connected clients
recover the full document after a server restart (VAL-COLLAB-012).

Awareness updates carry live cursor positions and presence state (user
name, color, "editing" flag) between connected editors. Disconnects are
handled gracefully (VAL-COLLAB-010): when a client disconnects, the
ypy-websocket YRoom removes it from the client list and remaining
clients receive an awareness clear for the disconnected peer via
ypy-websocket's built-in awareness handling.

Persistence is best-effort: every update received is asynchronously
merged into the persisted state. If Postgres is briefly unavailable,
updates continue to propagate between live clients and persistence
resumes once the connection is re-established.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
from typing import Any

import websockets
import y_py as Y
from websockets.asyncio.server import ServerConnection
from ypy_websocket import WebsocketServer

from forge.collab.persistence import make_persistence

logger = logging.getLogger(__name__)


class _PersistenceHook:
    """Wraps a :class:`WebsocketServer` to persist Yjs updates to Postgres.

    ypy-websocket does not expose a "room created" hook directly, so we
    override ``get_room`` to (a) pre-load any persisted state into the
    freshly-created YDoc before ypy-websocket registers it, and
    (b) attach an ``observe_after_transaction`` callback that captures
    each update's bytes and hands them to a per-room background task
    which merges them into a separate "persisted YDoc" and then
    checkpoints that YDoc's state to Postgres.

    Using a separate persisted YDoc (rather than reading the room's YDoc
    state from inside the synchronous observer callback) avoids two
    problems:

    1. Calling ``Y.encode_state_as_update(room.ydoc)`` from within an
       ``observe_after_transaction`` callback is unsafe — the YDoc is
       mid-transaction and reading its state can re-trigger the
       observer, producing a RecursionError.
    2. Concurrent updates arriving from multiple clients would otherwise
       race on the load+apply+save cycle. With a per-room persisted
       YDoc updated via a single serialized background task, merges are
       ordered and the persisted state always converges to the room's
       state.
    """

    def __init__(self, server: WebsocketServer) -> None:
        self._server = server
        self._persistence = make_persistence()
        # Track rooms we have already wired up so we don't double-subscribe.
        self._wired: set[str] = set()
        # Per-room in-memory update queues. The background drainer reads
        # from each queue, applies updates to a per-room persisted YDoc,
        # and checkpoints the state to Postgres.
        self._queues: dict[str, asyncio.Queue] = {}
        self._drainers: dict[str, asyncio.Task] = {}
        # Override the room factory.
        self._original_get_room = server.get_room
        server.get_room = self._get_room  # type: ignore[method-assign]

    async def _get_room(self, name: str) -> Any:
        if name not in self._server.rooms:
            # Let ypy-websocket create the YRoom normally (this installs
            # the broadcast observer on the YDoc via the ready=True
            # setter). Then apply any persisted state to that YDoc.
            room = await self._original_get_room(name)
            try:
                persisted = await self._persistence.load(name)
                # Merge persisted state into the room's YDoc. Applying
                # an update is idempotent in Yjs, so this is safe even
                # if the room's YDoc already has some state.
                import y_py as Y

                state = bytes(Y.encode_state_as_update(persisted))
                if state and state != b"\x00\x00":
                    Y.apply_update(room.ydoc, state)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Failed to pre-load Yjs state for %s: %s — starting fresh",
                    name,
                    exc,
                )
            # Subscribe future updates to persistence.
            self._install_update_hook(name, room)
        return await self._original_get_room(name)

    def _install_update_hook(self, name: str, room: Any) -> None:
        if name in self._wired:
            return
        self._wired.add(name)
        queue: asyncio.Queue = asyncio.Queue()
        self._queues[name] = queue
        logger.debug("Installing persistence hook for room %s", name)

        def _on_update(event: Any) -> None:
            # Capture the update bytes synchronously — safe to call
            # ``event.get_update()`` from within the observer. Then
            # enqueue for background persistence; never read the room
            # YDoc's state from here (recursion risk).
            try:
                update = bytes(event.get_update())
            except Exception as exc:  # noqa: BLE001
                logger.debug("Failed to get update bytes for %s: %s", name, exc)
                return
            if not update or update == b"\x00\x00":
                return
            try:
                queue.put_nowait(update)
                logger.debug(
                    "Enqueued Yjs update for %s: %d bytes", name, len(update)
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("Failed to enqueue update for %s: %s", name, exc)

        try:
            room.ydoc.observe_after_transaction(_on_update)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Failed to install update hook for %s: %s", name, exc)

        # Start a background drainer that applies queued updates to a
        # per-room persisted YDoc and checkpoints the result to Postgres.
        async def _drain() -> None:

            persisted_doc = Y.YDoc()
            logger.debug("Persistence drainer started for %s", name)
            while True:
                update = await queue.get()
                try:
                    Y.apply_update(persisted_doc, update)
                    state = bytes(Y.encode_state_as_update(persisted_doc))
                    await self._persistence.store_state(name, state)
                    logger.debug(
                        "Persisted Yjs state for %s: %d bytes", name, len(state)
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Persistence drainer error for %s: %s", name, exc)

        try:
            self._drainers[name] = asyncio.create_task(_drain())
        except RuntimeError:
            # No running loop (e.g. during shutdown) — drop silently.
            pass


async def _serve(port: int, host: str = "0.0.0.0") -> None:
    """Start the y-websocket server on ``port`` and run until cancelled."""
    server = WebsocketServer(auto_clean_rooms=False)
    hook = _PersistenceHook(server)
    _ = hook  # keep reference alive

    # Ensure the server's internal task group is running so rooms can be
    # started on demand. `start()` blocks until the task group is
    # cancelled; run it in the background.
    server_task = asyncio.create_task(server.start())
    await server.started.wait()
    logger.info("Yjs WebSocket server listening on %s:%d", host, port)

    async def _handler(conn: ServerConnection) -> None:
        # ypy-websocket's Websocket protocol expects a `.path` attribute
        # on the websocket object to derive the room name. websockets 15
        # exposes it via `conn.request.path` after the handshake. Wrap
        # the connection in a thin adapter that exposes `.path`.
        adapter = _WebsocketAdapter(conn)
        try:
            await server.serve(adapter)
        except Exception as exc:  # noqa: BLE001
            logger.debug("WebSocket handler error: %s", exc)

    ws_server = await websockets.serve(_handler, host, port)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    await stop_event.wait()
    logger.info("Shutting down Yjs WebSocket server on %s:%d", host, port)
    ws_server.close()
    await ws_server.wait_closed()
    server.stop()
    server_task.cancel()
    try:
        await server_task
    except (asyncio.CancelledError, Exception):  # noqa: BLE001
        pass


class _WebsocketAdapter:
    """Thin adapter that exposes the ``.path`` attribute ypy-websocket
    expects, on top of a :class:`websockets.asyncio.server.ServerConnection`.

    The websockets 15 ``ServerConnection`` exposes the request path via
    ``conn.request.path`` after the handshake completes. ypy-websocket
    reads ``websocket.path`` to derive the room name. This adapter
    forwards all attribute access to the underlying connection and
    materialises ``path`` lazily from the request.
    """

    def __init__(self, conn: ServerConnection) -> None:
        self._conn = conn

    @property
    def path(self) -> str:
        req = getattr(self._conn, "request", None)
        if req is None:
            return "/"
        return getattr(req, "path", "/") or "/"

    def __aiter__(self):
        return self

    async def __anext__(self) -> bytes:
        try:
            return await self.recv()
        except Exception as exc:
            raise StopAsyncIteration() from exc

    async def send(self, message: bytes) -> None:
        await self._conn.send(message)

    async def recv(self) -> bytes:
        msg = await self._conn.recv()
        if isinstance(msg, str):
            return msg.encode("utf-8")
        return msg

    # Forward equality checks so ypy-websocket's `[c for c in clients if c != ws]`
    # works correctly when comparing adapter instances.
    def __eq__(self, other: object) -> bool:
        if isinstance(other, _WebsocketAdapter):
            return self._conn is other._conn
        return False

    def __hash__(self) -> int:
        return hash(self._conn)


def main(argv: list[str] | None = None) -> None:
    """CLI entry point — run with ``python -m forge.collab.server``."""
    parser = argparse.ArgumentParser(
        description="Forge Yjs WebSocket server (y-websocket protocol)."
    )
    parser.add_argument("--port", type=int, default=3103)
    parser.add_argument("--host", type=str, default="0.0.0.0")
    parser.add_argument(
        "--log-level",
        type=str,
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=args.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # Reduce noise from the websockets / anyio libraries.
    logging.getLogger("websockets").setLevel(logging.WARNING)
    asyncio.run(_serve(args.port, args.host))


if __name__ == "__main__":
    main()

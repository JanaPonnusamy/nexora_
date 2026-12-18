"""Regression: one failed accept must not close the HO listener (.32, 2026-12-12)."""

import asyncio
import sys

import pytest

from api import accept_guard

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="ProactorEventLoop is Windows-only")


async def _serve_with_failed_accept():
    """Start a server, make the next accept fail with WinError 64, then connect."""
    loop = asyncio.get_running_loop()
    proactor = loop._proactor
    real_accept = proactor.accept
    failed = []

    def flaky_accept(sock):
        if not failed:
            failed.append(True)
            raise OSError(22, "The specified network name is no longer available", None, 64)
        return real_accept(sock)

    proactor.accept = flaky_accept

    async def handle(reader, writer):
        writer.write(b"ok")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    await asyncio.sleep(0.3)  # let the flaky accept fail and (maybe) re-arm
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), 3)
        data = await asyncio.wait_for(reader.read(2), 3)
        writer.close()
        return data
    finally:
        server.close()


def _run():
    loop = asyncio.ProactorEventLoop()
    loop.set_exception_handler(lambda *_: None)
    try:
        return loop.run_until_complete(_serve_with_failed_accept())
    finally:
        loop.close()


def test_listener_survives_failed_accept():
    accept_guard.install()
    assert _run() == b"ok"

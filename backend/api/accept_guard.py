"""Keep the HO listener alive when one client's connect fails mid-accept.

On Windows asyncio's ProactorEventLoop treats ANY OSError from an accept as
fatal and closes the listening socket (BaseProactorEventLoop._start_serving).
A client that drops before the handshake completes raises WinError 64 ("The
specified network name is no longer available") -- routine for internet-facing
nodes. 2026-12-12 11:09 on .32: one such error closed :8000, the process and
its schedulers kept running, the UniNexHO service stayed "Running", and every
store agent and user got connection refused until a manual restart.

install() replaces that accept loop with one that logs the error and re-arms
the accept on the same socket instead of closing it. No-op off Windows.
"""
import logging
import sys

logger = logging.getLogger("nexora.accept_guard")

_RETRY_DELAY = 0.05
_MAX_RETRY_DELAY = 2.0
_installed = False


def install():
    global _installed
    if _installed or sys.platform != "win32":
        return
    from asyncio import exceptions, proactor_events, trsock

    def _start_serving(self, protocol_factory, sock,
                       sslcontext=None, server=None, backlog=100,
                       ssl_handshake_timeout=None,
                       ssl_shutdown_timeout=None):

        failures = [0]   # consecutive accept errors, for retry backoff

        def loop(f=None):
            try:
                if f is not None:
                    conn, addr = f.result()
                    failures[0] = 0
                    protocol = protocol_factory()
                    if sslcontext is not None:
                        self._make_ssl_transport(
                            conn, protocol, sslcontext, server_side=True,
                            extra={'peername': addr}, server=server,
                            ssl_handshake_timeout=ssl_handshake_timeout,
                            ssl_shutdown_timeout=ssl_shutdown_timeout)
                    else:
                        self._make_socket_transport(
                            conn, protocol,
                            extra={'peername': addr}, server=server)
                if self.is_closed():
                    return
                f = self._proactor.accept(sock)
            except OSError as exc:
                if sock.fileno() == -1 or self.is_closed():
                    return  # server shutting down: the socket is already gone
                # One client's failed connect, not a dead listener: keep serving.
                logger.warning("accept failed on %r, still listening: %s",
                               trsock.TransportSocket(sock), exc)
                delay = min(_MAX_RETRY_DELAY, _RETRY_DELAY * 2 ** failures[0])
                failures[0] += 1
                self.call_later(delay, loop)
            except exceptions.CancelledError:
                sock.close()
            else:
                self._accept_futures[sock.fileno()] = f
                f.add_done_callback(loop)

        self.call_soon(loop)

    proactor_events.BaseProactorEventLoop._start_serving = _start_serving
    _installed = True

# Test-only no-network guard for the subprocesses the offload tests start (fake VM scripts, stub solver).
import socket


def _blocked(*a, **k):
    raise OSError("snl offload tests: network access is blocked")


socket.socket.connect = _blocked
socket.socket.connect_ex = _blocked
socket.create_connection = _blocked
socket.getaddrinfo = _blocked

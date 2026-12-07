"""Block gallery-dl connections to non-public IPs, including redirects."""

import errno
import ipaddress
import socket

_getaddrinfo = socket.getaddrinfo
_connect = socket.socket.connect
_connect_ex = socket.socket.connect_ex
_IP_FAMILIES = {socket.AF_INET, socket.AF_INET6}


def _check_results(results):
    for family, _, _, _, address in results:
        if family in _IP_FAMILIES and not ipaddress.ip_address(str(address[0]).split("%", 1)[0]).is_global:
            raise OSError(errno.EACCES, "gallery-dl blocked a non-public network address")
    return results


def _guard_getaddrinfo(host, *args, **kwargs):
    results = _getaddrinfo(host, *args, **kwargs)
    return _check_results(results) if host else results


def _guard_connect(connect, sock, address):
    if sock.family not in _IP_FAMILIES or not isinstance(address, tuple):
        return connect(sock, address)
    host, port = address[:2]
    host = str(host)
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        results = _check_results(_getaddrinfo(host, port, sock.family, sock.type, sock.proto))
        address = next((result[4] for result in results if result[0] == sock.family), None)
        if address is None:
            raise OSError(errno.EAFNOSUPPORT, "gallery-dl could not resolve a public address") from None
    else:
        if not ip.is_global:
            raise OSError(errno.EACCES, "gallery-dl blocked a non-public network address")
    return connect(sock, address)


socket.getaddrinfo = _guard_getaddrinfo
socket.socket.connect = lambda sock, address: _guard_connect(_connect, sock, address)
socket.socket.connect_ex = lambda sock, address: _guard_connect(_connect_ex, sock, address)

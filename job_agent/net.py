"""Try IPv4 before IPv6 when a host has both.

On this network IPv6 is broken. Gmail and LinkedIn list IPv6 addresses first, so every
connection to them waited for each IPv6 address to time out before trying IPv4: about
270s to reach Gmail on every run, and about 40s per LinkedIn page. IPv6 stays as a
fallback, so nothing breaks on a network where it works.
"""

import socket

_original_getaddrinfo = socket.getaddrinfo


def _ipv4_first(*args, **kwargs):
    infos = _original_getaddrinfo(*args, **kwargs)
    return sorted(infos, key=lambda info: info[0] != socket.AF_INET)  # stable: keeps order within a family


def prefer_ipv4() -> None:
    socket.getaddrinfo = _ipv4_first

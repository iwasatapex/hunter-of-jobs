import socket

from job_agent import net


def test_ipv4_addresses_come_first(monkeypatch):
    v6a = (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2404::6d", 993, 0, 0))
    v6b = (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2404::6c", 993, 0, 0))
    v4a = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 993))
    v4b = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.2", 993))
    monkeypatch.setattr(net, "_original_getaddrinfo", lambda *a, **k: [v6a, v6b, v4a, v4b])
    assert net._ipv4_first("imap.gmail.com", 993) == [v4a, v4b, v6a, v6b]

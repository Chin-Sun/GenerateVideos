"""Responsible for: the safe downloader: SSRF paths, redirects, pinned DNS, byte limits and when
the gateway Authorization header may be forwarded.
Not responsible for: real network access; connections are fakes.
Key exports: none; pytest collects the test functions.
Design and failure semantics: private, loopback and link-local addresses must be refused, and
the TUN fake-IP range only when explicitly allowed; the Bearer header must go to the gateway
host alone.
"""
from types import SimpleNamespace

import pytest

from drama_bot.media.download import SafeDownloader, UnsafeDownload


def resolver(ip):
    return lambda *a, **kw: [(None, None, None, None, (ip, 443))]


def test_ssrf_paths_and_redirects(tmp_path):
    for ip in ("127.0.0.1", "10.0.0.1", "::1", "169.254.169.254"):
        d = SafeDownloader(
            root=tmp_path, allowed_hosts={"cdn.example"}, probe=None, resolver=resolver(ip)
        )
        with pytest.raises(UnsafeDownload):
            d.download("https://cdn.example/a", tmp_path / "a.mp4")
    d = SafeDownloader(
        root=tmp_path, allowed_hosts={"cdn.example"}, probe=None, resolver=resolver("8.8.8.8")
    )
    for url in (
        "http://cdn.example/a",
        "https://evil.example/a",
        "https://u:p@cdn.example/a",
        "https://cdn.example:8443/a",
    ):
        with pytest.raises(UnsafeDownload):
            d.download(url, tmp_path / "a.mp4")
    with pytest.raises(UnsafeDownload):
        d.download("https://cdn.example/a", tmp_path.parent / "escape.mp4")


@pytest.mark.parametrize("status,size,ok", [(200, 3, True), (302, 3, False), (200, 10, False)])
def test_pinned_bounded_download(tmp_path, status, size, ok):
    connections = []

    class Connection:
        def __init__(self, host, address, timeout):
            connections.append((host, address))
            self.sent = False

        def request(self, *args, **kw):
            assert "Authorization" not in kw["headers"]

        def getresponse(self):
            return self

        def getheader(self, name):
            return str(size)

        def read(self, n):
            if self.sent:
                return b""
            self.sent = True
            return b"x" * size

        def close(self):
            pass

    Connection.status = status
    d = SafeDownloader(
        root=tmp_path,
        allowed_hosts={"cdn.example"},
        probe=lambda _: SimpleNamespace(duration_seconds=4, has_audio=True),
        max_bytes=5,
        resolver=resolver("8.8.8.8"),
        connection_factory=Connection,
    )
    if ok:
        asset = d.download("https://cdn.example/a", tmp_path / "a.mp4")
        assert asset.path.read_bytes() == b"xxx"
        assert asset.provenance == "provider"
        with pytest.raises(UnsafeDownload):
            d.download("https://cdn.example/a", tmp_path / "a.mp4")
    else:
        with pytest.raises(UnsafeDownload):
            d.download("https://cdn.example/a", tmp_path / "a.mp4")
        assert not list(tmp_path.iterdir())
    assert connections == [("cdn.example", "8.8.8.8")]


def test_auth_forwarding_and_tun_fake_ip_gate(tmp_path):
    sent_headers = {}

    class Connection:
        status = 200

        def __init__(self, host, address, timeout):
            self.host = host
            self.done = False

        def request(self, _method, _target, **kw):
            sent_headers[self.host] = dict(kw["headers"])

        def getresponse(self):
            return self

        def getheader(self, _name):
            return "3"

        def read(self, _n):
            if self.done:
                return b""
            self.done = True
            return b"xxx"

        def close(self):
            pass

    # Default denies 198.18.0.0/15 TUN fake-IP
    d_strict = SafeDownloader(
        root=tmp_path,
        allowed_hosts={"app.ppapi.us"},
        probe=lambda _: SimpleNamespace(duration_seconds=5, has_audio=True),
        resolver=resolver("198.18.0.13"),
        connection_factory=Connection,
    )
    with pytest.raises(UnsafeDownload):
        d_strict.download("https://app.ppapi.us/v.mp4", tmp_path / "strict.mp4")

    # Explicit opt-in allows 198.18.0.0/15 while still blocking RFC1918/loopback,
    # and forwards Authorization only to exact auth_host.
    d_tun = SafeDownloader(
        root=tmp_path,
        allowed_hosts={"app.ppapi.us", "cdn.example"},
        probe=lambda _: SimpleNamespace(duration_seconds=5, has_audio=True),
        auth_host="app.ppapi.us",
        auth_header_provider=lambda: "Bearer secret",
        allow_tun_fake_ip=True,
        resolver=resolver("198.18.0.13"),
        connection_factory=Connection,
    )
    d_tun.download("https://app.ppapi.us/v.mp4", tmp_path / "api.mp4")
    d_tun.download("https://cdn.example/v.mp4", tmp_path / "cdn.mp4")
    assert sent_headers["app.ppapi.us"]["Authorization"] == "Bearer secret"
    assert "Authorization" not in sent_headers["cdn.example"]

    d_rfc1918 = SafeDownloader(
        root=tmp_path,
        allowed_hosts={"app.ppapi.us"},
        probe=lambda _: SimpleNamespace(duration_seconds=5, has_audio=True),
        allow_tun_fake_ip=True,
        resolver=resolver("10.0.0.1"),
        connection_factory=Connection,
    )
    with pytest.raises(UnsafeDownload):
        d_rfc1918.download("https://app.ppapi.us/v.mp4", tmp_path / "bad.mp4")

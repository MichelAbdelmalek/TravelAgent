"""SSRF guard shared by web_fetch and the link checker.

* only http/https, no userinfo, no IP-literal hosts
* single-label and internal hostnames (compose service names, localhost, *.internal ...) are rejected
* DNS is resolved by us; every resolved address must be public (not private, loopback, link-local,
  multicast, reserved, unspecified, CGNAT ...), IPv4-mapped IPv6 is unwrapped
* the connection is PINNED to the validated IP (Host header + TLS SNI keep the original hostname), which
  closes the DNS-rebinding window between check and use
* redirects are followed manually (max 3) and every hop is re-validated
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Callable, Collection
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

DEFAULT_BLOCKED_HOSTS = frozenset(
    {
        "localhost",
        "ollama",
        "searxng",
        "agent",
        "web",
        "host.docker.internal",
        "gateway.docker.internal",
        "metadata.google.internal",
    }
)
_BLOCKED_SUFFIXES = (".internal", ".local", ".localhost", ".lan", ".home.arpa", ".intranet", ".corp")
USER_AGENT = "TravelAgentBot/1.0 (+read-only link and page fetcher)"


class BlockedURL(Exception):
    """The URL was rejected by the SSRF guard or the per-agent policy."""


class RequestFailed(BlockedURL):
    """The request was allowed but got no answer (timeout, DNS, TLS, connection). Every SSRF refusal stays a plain
    BlockedURL; this subclass only lets callers tell 'we never contacted it' from 'it did not respond' (A8.4)."""


class ResponseTooLarge(BlockedURL):
    pass


class UnsupportedContentType(BlockedURL):
    pass


def is_blocked_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return True
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return bool(
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or not addr.is_global
    )


def check_host_syntax(host: str | None, extra_blocked: Collection[str] = frozenset()) -> str:
    if not host:
        raise BlockedURL("missing host")
    host = host.lower().rstrip(".")
    try:
        ipaddress.ip_address(host.strip("[]"))
        raise BlockedURL("ip literal hosts are not allowed")
    except ValueError:
        pass
    if host.isdigit() or host.startswith("0x"):
        raise BlockedURL("numeric hosts are not allowed")
    if "." not in host:
        raise BlockedURL("single-label host")
    if host in DEFAULT_BLOCKED_HOSTS or host in extra_blocked or host.endswith(_BLOCKED_SUFFIXES):
        raise BlockedURL("internal host")
    return host


def extra_blocked_hosts(*urls: str) -> frozenset[str]:
    out: set[str] = set()
    for u in urls:
        h = urlsplit(u).hostname
        if h:
            out.add(h.lower())
    return frozenset(out)


async def resolve_host(host: str) -> list[str]:
    """Resolve a hostname to IP strings. Separate function so tests can monkeypatch it."""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    seen: list[str] = []
    for info in infos:
        ip = str(info[4][0])
        if ip not in seen:
            seen.append(ip)
    return seen


async def resolve_public(host: str, extra_blocked: Collection[str] = frozenset()) -> list[str]:
    host = check_host_syntax(host, extra_blocked)
    try:
        ips = await resolve_host(host)
    except OSError as exc:
        raise BlockedURL("dns resolution failed") from exc
    if not ips:
        raise BlockedURL("dns resolution failed")
    if any(is_blocked_ip(ip) for ip in ips):
        raise BlockedURL("host resolves to a non-public address")
    return ips


@dataclass
class SafeResponse:
    status: int
    url: str
    content_type: str
    body: bytes
    headers: dict[str, str]


def _pinned_url(parts, ip: str) -> str:
    host = f"[{ip}]" if ":" in ip else ip
    netloc = f"{host}:{parts.port}" if parts.port else host
    return urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))


async def safe_request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 15.0,
    max_bytes: int = 2_000_000,
    max_redirects: int = 3,
    allowed_content_types: Collection[str] | None = None,
    extra_blocked: Collection[str] = frozenset(),
    url_check: Callable[[str], None] | None = None,
    read_body: bool = True,
    content: bytes | None = None,
) -> SafeResponse:
    """HTTP request with the SSRF guard applied to the URL and every redirect hop."""
    current = url
    for _hop in range(max_redirects + 1):
        parts = urlsplit(current)
        if parts.scheme not in ("http", "https"):
            raise BlockedURL("only http/https allowed")
        if parts.username is not None or parts.password is not None:
            raise BlockedURL("userinfo not allowed")
        host = check_host_syntax(parts.hostname, extra_blocked)
        if url_check is not None:
            url_check(current)
        ips = await resolve_public(host, extra_blocked)
        host_header = host if not parts.port else f"{host}:{parts.port}"
        req_headers = {"User-Agent": USER_AGENT, "Accept": "text/html,text/plain,application/pdf;q=0.8,*/*;q=0.1"}
        req_headers.update(headers or {})
        req_headers["Host"] = host_header
        try:
            async with asyncio.timeout(timeout * 2):
                async with client.stream(
                    method,
                    _pinned_url(parts, ips[0]),
                    headers=req_headers,
                    content=content,
                    timeout=httpx.Timeout(timeout),
                    extensions={"sni_hostname": host},
                ) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                        current = urljoin(current, resp.headers["location"])
                        continue
                    ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                    if allowed_content_types is not None and resp.status_code < 400 and ctype not in allowed_content_types:
                        raise UnsupportedContentType("unsupported content type")
                    declared = resp.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > max_bytes:
                        raise ResponseTooLarge("response too large")
                    chunks: list[bytes] = []
                    total = 0
                    if read_body and method.upper() != "HEAD":
                        async for chunk in resp.aiter_bytes():
                            total += len(chunk)
                            if total > max_bytes:
                                raise ResponseTooLarge("response too large")
                            chunks.append(chunk)
                    return SafeResponse(
                        status=resp.status_code,
                        url=current,
                        content_type=ctype,
                        body=b"".join(chunks),
                        headers={k.lower(): v for k, v in resp.headers.items()},
                    )
        except (httpx.HTTPError, TimeoutError) as exc:
            raise RequestFailed(f"request failed: {type(exc).__name__}") from exc
    raise BlockedURL("too many redirects")

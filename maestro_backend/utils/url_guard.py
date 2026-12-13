"""
Outbound URL safety checks (SSRF protection).

Maestro fetches URLs on behalf of users and of the LLM agents (web pages chosen by
the model, user-configured LLM / search endpoints). Without a check, a prompt-injected
page or a crafted settings value can make the backend reach internal services such as
Postgres, other containers on the compose network, or cloud metadata endpoints.

Two policies:

* ``POLICY_PUBLIC`` - only globally routable addresses. Use for anything the LLM or
  fetched content can influence (web page fetcher, arXiv/PDF downloads).
* ``POLICY_PRIVATE_OK`` - private/LAN and loopback addresses are allowed (self-hosted
  LLMs such as Ollama/vLLM and SearXNG commonly live there), but link-local addresses
  (including cloud metadata 169.254.169.254) and the compose service names of Maestro's
  own containers are still refused. Use for user-configured endpoints.

Environment overrides:

* ``MAESTRO_ALLOW_PRIVATE_FETCH=true`` - treat ``POLICY_PUBLIC`` like
  ``POLICY_PRIVATE_OK`` (for deployments that want the agents to read intranet pages).
* ``MAESTRO_BLOCKED_HOSTS`` - comma-separated extra hostnames to always refuse.

Known limitation: the address is checked at resolution time; a DNS-rebinding server
could answer differently on the actual connect. Redirects are validated hop by hop by
``safe_requests_get``.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from typing import Iterable, Optional
from urllib.parse import urljoin, urlparse

POLICY_PUBLIC = "public"
POLICY_PRIVATE_OK = "private_ok"

_DEFAULT_BLOCKED_HOSTS = {
    "postgres", "maestro-postgres",
    "backend", "maestro-backend",
    "frontend", "maestro-frontend",
    "nginx", "maestro-nginx",
    "doc-processor", "maestro-doc-processor",
    "cli", "maestro-cli",
    "metadata.google.internal", "metadata",
}

_MAX_REDIRECTS = 5


class UnsafeURLError(ValueError):
    """Raised when a URL is not allowed to be fetched by the backend."""


def _blocked_hosts() -> set:
    extra = os.getenv("MAESTRO_BLOCKED_HOSTS", "")
    hosts = set(_DEFAULT_BLOCKED_HOSTS)
    hosts.update(h.strip().lower() for h in extra.split(",") if h.strip())
    return hosts


def _effective_policy(policy: str) -> str:
    if policy == POLICY_PUBLIC and os.getenv("MAESTRO_ALLOW_PRIVATE_FETCH", "false").lower() == "true":
        return POLICY_PRIVATE_OK
    return policy


def _resolve(host: str) -> Iterable[ipaddress._BaseAddress]:
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise UnsafeURLError(f"Could not resolve host '{host}'") from e
    seen = set()
    for info in infos:
        addr = info[4][0].split("%", 1)[0]  # strip IPv6 zone id
        if addr in seen:
            continue
        seen.add(addr)
        yield ipaddress.ip_address(addr)


def _address_allowed(ip: ipaddress._BaseAddress, policy: str) -> bool:
    # Unwrap IPv4-mapped / 6to4-style addresses so ::ffff:127.0.0.1 is judged as 127.0.0.1
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return False
    if policy == POLICY_PRIVATE_OK:
        return True
    # POLICY_PUBLIC: only globally routable
    return ip.is_global and not ip.is_loopback and not ip.is_private


def validate_outbound_url(url: str, policy: str = POLICY_PUBLIC) -> str:
    """Return ``url`` unchanged if it may be fetched under ``policy``, else raise UnsafeURLError."""
    if not isinstance(url, str) or not url.strip():
        raise UnsafeURLError("Empty URL")
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise UnsafeURLError(f"Scheme '{parsed.scheme}' is not allowed")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeURLError("URL has no host")
    if host in _blocked_hosts():
        raise UnsafeURLError(f"Host '{host}' is not allowed")

    policy = _effective_policy(policy)
    addresses = list(_resolve(host))
    if not addresses:
        raise UnsafeURLError(f"Host '{host}' did not resolve")
    for ip in addresses:
        if not _address_allowed(ip, policy):
            raise UnsafeURLError(f"Host '{host}' resolves to a disallowed address ({ip})")
    return url


def is_safe_url(url: str, policy: str = POLICY_PUBLIC) -> bool:
    try:
        validate_outbound_url(url, policy)
        return True
    except UnsafeURLError:
        return False


def safe_requests_get(session, url: str, policy: str = POLICY_PUBLIC,
                      max_redirects: int = _MAX_REDIRECTS, **kwargs):
    """
    ``session.get`` with every redirect hop validated.

    ``session`` is a ``requests.Session`` (or the ``requests`` module). Any
    ``allow_redirects`` kwarg is ignored; redirects are followed manually.
    """
    kwargs.pop("allow_redirects", None)
    current = url
    for _ in range(max_redirects + 1):
        validate_outbound_url(current, policy)
        response = session.get(current, allow_redirects=False, **kwargs)
        if response.is_redirect or response.status_code in (301, 302, 303, 307, 308):
            location: Optional[str] = response.headers.get("Location")
            if not location:
                return response
            response.close()
            current = urljoin(current, location)
            continue
        return response
    raise UnsafeURLError(f"Too many redirects (>{max_redirects})")

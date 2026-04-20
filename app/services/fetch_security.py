# ---------------------------------------------------------------------------
# services/fetch_security.py — centralized URL/IP security validation for fetch
#
# Security checks (fail-closed design):
#   1. Scheme validation      — only http/https allowed
#   2. Host/IP validation     — block localhost, private, link-local, metadata IPs
#   3. DNS resolution guard   — resolve hostname and validate resulting IPs
#   4. Redirect tracking      — enforce max redirect limit
#
# Blocked address categories:
#   - Loopback:       127.0.0.0/8, ::1/128
#   - RFC1918 private: 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16
#   - Link-local:     169.254.0.0/16 (IPv4), fe80::/10 (IPv6)
#   - Cloud metadata: 169.254.169.254 (AWS/Azure/GCP IMDS)
#   - Multicast:      224.0.0.0/4, ff00::/8
#   - Reserved:       0.0.0.0/8, 240.0.0.0/4, etc.
#
# All validation functions raise FetchSecurityError on violation.
# DNS resolution is performed synchronously (safe for this use case).
# ---------------------------------------------------------------------------
from __future__ import annotations

import ipaddress
import re
import socket
from http import HTTPStatus
from urllib.parse import urlparse

from app.core.logging import get_logger

_log = get_logger(__name__)


# ─────────────────────────────────────── exceptions ──────────────────────────

class FetchSecurityError(Exception):
    """Security violation during fetch preparation."""
    status_code: int = HTTPStatus.FORBIDDEN.value

    def __init__(self, message: str, *, code: str = "FETCH_SECURITY_VIOLATION") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


class FetchSchemeError(FetchSecurityError):
    """URL scheme is not allowed."""
    status_code = HTTPStatus.BAD_REQUEST.value


class FetchHostError(FetchSecurityError):
    """Host/IP is blocked for security reasons."""
    pass


class FetchRedirectError(FetchSecurityError):
    """Redirect limit exceeded or redirect to blocked host."""
    status_code = HTTPStatus.BAD_REQUEST.value


# ─────────────────────────────────────── allowed schemes ───────────────────────

_ALLOWED_SCHEMES = frozenset({"http", "https"})
_BLOCKED_SCHEMES = frozenset({"file", "ftp", "ftps", "gopher", "telnet", "ldap", "ldaps"})


# ─────────────────────────────────────── blocked IP networks ───────────────────

# IPv4 loopback
_LOOPBACK_IPV4 = ipaddress.ip_network("127.0.0.0/8")
_LOOPBACK_IPV6 = ipaddress.ip_network("::1/128")

# RFC1918 private
_PRIVATE_RFC1918 = [
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
]

# Link-local
_LINK_LOCAL_IPV4 = ipaddress.ip_network("169.254.0.0/16")
_LINK_LOCAL_IPV6 = ipaddress.ip_network("fe80::/10")

# Cloud metadata endpoints (AWS, Azure, GCP, Alibaba, etc.)
_CLOUD_METADATA_IPS = frozenset({
    ipaddress.ip_address("169.254.169.254"),  # AWS/EC2, Azure, GCP
    ipaddress.ip_address("169.254.170.2"),    # AWS ECS task metadata
    ipaddress.ip_address("100.100.100.200"),  # Alibaba Cloud
})

# Multicast
_MULTICAST_IPV4 = ipaddress.ip_network("224.0.0.0/4")
_MULTICAST_IPV6 = ipaddress.ip_network("ff00::/8")

# Reserved/special use
_RESERVED_IPV4 = [
    ipaddress.ip_network("0.0.0.0/8"),         # Current network
    ipaddress.ip_network("240.0.0.0/4"),     # Reserved for future use
]

# All blocked networks (combined for iteration)
_BLOCKED_NETWORKS = [
    _LOOPBACK_IPV4,
    _LOOPBACK_IPV6,
    *_PRIVATE_RFC1918,
    _LINK_LOCAL_IPV4,
    _LINK_LOCAL_IPV6,
    _MULTICAST_IPV4,
    _MULTICAST_IPV6,
    *_RESERVED_IPV4,
]


# ─────────────────────────────────────── validation functions ─────────────────

def validate_url_security(url: str) -> tuple[str, str | None]:
    """
    Validate a URL for security issues before any network request.

    Performs:
      1. Scheme check (must be http/https)
      2. Host extraction
      3. IP literal check (if host is an IP address)
      4. DNS resolution and IP validation (if host is a hostname)

    Args:
        url: The URL to validate

    Returns:
        Tuple of (normalized_url, resolved_ip) where resolved_ip is the
        first valid IP address for the hostname, or None if validation fails.

    Raises:
        FetchSchemeError: If scheme is not http/https
        FetchHostError: If host/IP is blocked
    """
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()

    # 1. Scheme validation
    if scheme in _BLOCKED_SCHEMES:
        _log.warning("fetch.security.blocked_scheme", extra={"scheme": scheme, "url": url})
        raise FetchSchemeError(f"URL scheme '{scheme}' is blocked for security reasons.")

    if scheme not in _ALLOWED_SCHEMES:
        _log.warning("fetch.security.unsupported_scheme", extra={"scheme": scheme, "url": url})
        raise FetchSchemeError(f"URL scheme '{scheme}' is not supported. Only http and https are allowed.")

    # 2. Host validation
    host = parsed.hostname
    if not host:
        _log.warning("fetch.security.missing_host", extra={"url": url})
        raise FetchHostError("URL has no hostname.")

    # 3. Check if host is an IP literal
    try:
        ip_obj = ipaddress.ip_address(host)
        if _is_blocked_ip(ip_obj):
            _log.warning("fetch.security.blocked_ip_literal", extra={"ip": str(ip_obj), "url": url})
            raise FetchHostError(f"IP address {ip_obj} is blocked for security reasons.")
        # For IP literals, return the IP
        return url, str(ip_obj)
    except ValueError:
        # Not an IP literal, it's a hostname - proceed to DNS validation
        pass

    # 4. DNS resolution and IP validation
    try:
        # Get all addresses for the hostname
        info = socket.getaddrinfo(host, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
        if not info:
            raise FetchHostError(f"Could not resolve hostname: {host}")

        # Validate each resolved IP
        valid_ips = []
        for family, _, _, _, sockaddr in info:
            ip_str = sockaddr[0]
            try:
                ip_obj = ipaddress.ip_address(ip_str)
                if _is_blocked_ip(ip_obj):
                    _log.warning(
                        "fetch.security.blocked_resolved_ip",
                        extra={"hostname": host, "ip": ip_str, "url": url}
                    )
                    raise FetchHostError(f"Resolved IP {ip_str} for {host} is blocked for security reasons.")
                valid_ips.append(ip_str)
            except ValueError:
                continue

        if not valid_ips:
            raise FetchHostError(f"No valid IPs found for hostname: {host}")

        # Return first valid IP for logging/auditing
        return url, valid_ips[0]

    except socket.gaierror as exc:
        _log.warning("fetch.security.dns_error", extra={"hostname": host, "error": str(exc)})
        raise FetchHostError(f"DNS resolution failed for {host}: {exc}")


def _is_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Check if an IP address is in any blocked category."""
    # Check specific cloud metadata IPs first
    if ip_obj in _CLOUD_METADATA_IPS:
        return True

    # Check blocked networks
    for network in _BLOCKED_NETWORKS:
        try:
            if ip_obj in network:
                return True
        except TypeError:
            # IPv4/IPv6 mismatch, skip
            continue

    return False


def check_redirect_security(
    redirect_count: int,
    max_redirects: int,
    target_url: str,
) -> None:
    """
    Check if a redirect should be allowed.

    Args:
        redirect_count: Current number of redirects followed
        max_redirects: Maximum allowed redirects
        target_url: The URL being redirected to

    Raises:
        FetchRedirectError: If redirect limit exceeded or target is blocked
    """
    if redirect_count >= max_redirects:
        _log.warning(
            "fetch.security.redirect_limit_exceeded",
            extra={"redirect_count": redirect_count, "max_redirects": max_redirects}
        )
        raise FetchRedirectError(
            f"Redirect limit exceeded: {redirect_count} redirects (max: {max_redirects})"
        )

    # Validate the redirect target URL
    try:
        validate_url_security(target_url)
    except FetchSecurityError as exc:
        _log.warning(
            "fetch.security.blocked_redirect",
            extra={"target_url": target_url, "reason": exc.message}
        )
        raise FetchRedirectError(f"Redirect to blocked URL: {exc.message}") from exc


# ─────────────────────────────────────── URL utilities ─────────────────────────

def extract_hostname(url: str) -> str | None:
    """Extract hostname from URL without validation."""
    parsed = urlparse(url)
    return parsed.hostname


def is_internal_url(url: str) -> bool:
    """
    Check if a URL points to an internal/private address.
    Performs DNS resolution if needed.

    Returns True if any resolved IP is in a private range.
    """
    try:
        parsed = urlparse(url)
        host = parsed.hostname
        if not host:
            return False

        # Check if it's an IP literal
        try:
            ip_obj = ipaddress.ip_address(host)
            return _is_blocked_ip(ip_obj)
        except ValueError:
            pass

        # DNS resolution check
        try:
            info = socket.getaddrinfo(host, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
            for family, _, _, _, sockaddr in info:
                ip_str = sockaddr[0]
                try:
                    ip_obj = ipaddress.ip_address(ip_str)
                    if _is_blocked_ip(ip_obj):
                        return True
                except ValueError:
                    continue
        except socket.gaierror:
            return False

        return False
    except Exception:
        return False

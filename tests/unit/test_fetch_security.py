# ---------------------------------------------------------------------------
# tests/unit/test_fetch_security.py — URL/IP security validation unit tests
#
# Tests:
#   - Scheme validation (block file://, ftp://, etc.)
#   - IP literal validation (block localhost, private, link-local, metadata)
#   - DNS resolution and validation (block resolved private IPs)
#   - Hostname validation
#   - Redirect security checks
#   - is_internal_url helper
# ---------------------------------------------------------------------------
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.services.fetch_security import (
    FetchHostError,
    FetchRedirectError,
    FetchSchemeError,
    FetchSecurityError,
    check_redirect_security,
    extract_hostname,
    is_internal_url,
    validate_url_security,
)


# ─────────────────────────────────────── scheme validation ───────────────────

class TestSchemeValidation:
    def test_http_allowed(self):
        url, resolved_ip = validate_url_security("http://example.com/path")
        assert url == "http://example.com/path"

    def test_https_allowed(self):
        url, resolved_ip = validate_url_security("https://example.com/path")
        assert url == "https://example.com/path"

    def test_file_scheme_blocked(self):
        with pytest.raises(FetchSchemeError) as exc_info:
            validate_url_security("file:///etc/passwd")
        assert "file" in exc_info.value.message.lower()
        assert exc_info.value.status_code == 400

    def test_ftp_scheme_blocked(self):
        with pytest.raises(FetchSchemeError) as exc_info:
            validate_url_security("ftp://ftp.example.com/file.txt")
        assert "ftp" in exc_info.value.message.lower()

    def test_ftps_scheme_blocked(self):
        with pytest.raises(FetchSchemeError) as exc_info:
            validate_url_security("ftps://ftp.example.com/file.txt")
        assert "ftps" in exc_info.value.message.lower()

    def test_gopher_scheme_blocked(self):
        with pytest.raises(FetchSchemeError) as exc_info:
            validate_url_security("gopher://gopher.example.com")
        assert "gopher" in exc_info.value.message.lower()

    def test_javascript_scheme_blocked(self):
        with pytest.raises(FetchSchemeError) as exc_info:
            validate_url_security("javascript:alert(1)")
        assert "javascript" in exc_info.value.message.lower()

    def test_data_scheme_blocked(self):
        with pytest.raises(FetchSchemeError) as exc_info:
            validate_url_security("data:text/html,<script>alert(1)</script>")
        assert "data" in exc_info.value.message.lower()

    def test_scheme_case_insensitive_blocked(self):
        with pytest.raises(FetchSchemeError) as exc_info:
            validate_url_security("FILE:///etc/passwd")
        assert "file" in exc_info.value.message.lower()


# ─────────────────────────────────────── IP literal validation ───────────────

class TestIPLiteralValidation:
    def test_localhost_ipv4_blocked(self):
        with pytest.raises(FetchHostError) as exc_info:
            validate_url_security("http://127.0.0.1/secret")
        assert "127.0.0.1" in exc_info.value.message or "blocked" in exc_info.value.message.lower()

    def test_localhost_127_range_blocked(self):
        with pytest.raises(FetchHostError):
            validate_url_security("http://127.255.255.254/secret")

    def test_localhost_ipv6_blocked(self):
        with pytest.raises(FetchHostError):
            validate_url_security("http://[::1]/secret")

    def test_rfc1918_10_range_blocked(self):
        with pytest.raises(FetchHostError):
            validate_url_security("http://10.0.0.1/secret")

    def test_rfc1918_172_range_blocked(self):
        with pytest.raises(FetchHostError):
            validate_url_security("http://172.16.0.1/secret")

    def test_rfc1918_172_edge_blocked(self):
        with pytest.raises(FetchHostError):
            validate_url_security("http://172.31.255.254/secret")

    def test_rfc1918_192_range_blocked(self):
        with pytest.raises(FetchHostError):
            validate_url_security("http://192.168.0.1/secret")

    def test_link_local_ipv4_blocked(self):
        with pytest.raises(FetchHostError):
            validate_url_security("http://169.254.0.1/secret")

    def test_link_local_ipv4_169_254_range_blocked(self):
        with pytest.raises(FetchHostError):
            validate_url_security("http://169.254.169.254/latest/meta-data/")

    def test_cloud_metadata_aws_blocked(self):
        with pytest.raises(FetchHostError) as exc_info:
            validate_url_security("http://169.254.169.254/latest/meta-data/")
        assert "169.254.169.254" in exc_info.value.message

    def test_cloud_metadata_aws_ecs_blocked(self):
        with pytest.raises(FetchHostError):
            validate_url_security("http://169.254.170.2/task")

    def test_cloud_metadata_alibaba_blocked(self):
        with pytest.raises(FetchHostError):
            validate_url_security("http://100.100.100.200/latest/meta-data/")

    def test_multicast_ipv4_blocked(self):
        with pytest.raises(FetchHostError):
            validate_url_security("http://224.0.0.1/")

    def test_multicast_ipv6_blocked(self):
        with pytest.raises(FetchHostError):
            validate_url_security("http://[ff02::1]/")

    def test_public_ip_allowed(self):
        # 1.1.1.1 is Cloudflare DNS, should be allowed
        url, resolved_ip = validate_url_security("http://1.1.1.1/")
        assert url == "http://1.1.1.1/"

    def test_public_ipv6_allowed(self):
        # 2606:4700:4700::1111 is Cloudflare DNS over IPv6
        url, resolved_ip = validate_url_security("http://[2606:4700:4700::1111]/")
        assert url == "http://[2606:4700:4700::1111]/"


# ─────────────────────────────────────── DNS resolution validation ───────────

class TestDNSResolutionValidation:
    def test_resolved_to_private_ip_blocked(self):
        """If DNS resolves to a private IP, the request should be blocked."""
        with patch("socket.getaddrinfo") as mock_getaddrinfo:
            # Simulate DNS returning a private IP
            mock_getaddrinfo.return_value = [
                (2, 1, 6, "", ("192.168.1.1", 0)),  # AF_INET, SOCK_STREAM
            ]
            with pytest.raises(FetchHostError) as exc_info:
                validate_url_security("http://internal.example.com/")
            assert "192.168.1.1" in exc_info.value.message

    def test_resolved_to_public_ip_allowed(self):
        """If DNS resolves to a public IP, the request should be allowed."""
        with patch("socket.getaddrinfo") as mock_getaddrinfo:
            mock_getaddrinfo.return_value = [
                (2, 1, 6, "", ("93.184.216.34", 0)),  # example.com IP
            ]
            url, resolved_ip = validate_url_security("http://example.com/")
            assert resolved_ip == "93.184.216.34"

    def test_resolved_multiple_ips_one_private_blocked(self):
        """If any resolved IP is private, block the request."""
        with patch("socket.getaddrinfo") as mock_getaddrinfo:
            mock_getaddrinfo.return_value = [
                (2, 1, 6, "", ("93.184.216.34", 0)),  # Public
                (2, 1, 6, "", ("192.168.1.1", 0)),     # Private
            ]
            with pytest.raises(FetchHostError):
                validate_url_security("http://mixed.example.com/")

    def test_dns_failure_raises_host_error(self):
        """DNS resolution failure should raise FetchHostError."""
        with patch("socket.getaddrinfo") as mock_getaddrinfo:
            import socket as socket_module
            mock_getaddrinfo.side_effect = socket_module.gaierror("Name or service not known")
            with pytest.raises(FetchHostError) as exc_info:
                validate_url_security("http://nonexistent.invalid/")
            assert "DNS" in exc_info.value.message or "resolve" in exc_info.value.message.lower()

    def test_empty_dns_result_raises_host_error(self):
        """Empty DNS result should raise FetchHostError."""
        with patch("socket.getaddrinfo") as mock_getaddrinfo:
            mock_getaddrinfo.return_value = []
            with pytest.raises(FetchHostError):
                validate_url_security("http://empty.example.com/")

    def test_resolved_ipv6_private_blocked(self):
        """IPv6 DNS resolution returning private range should be blocked."""
        with patch("socket.getaddrinfo") as mock_getaddrinfo:
            mock_getaddrinfo.return_value = [
                (10, 1, 6, "", ("fe80::1", 0, 0, 0)),  # AF_INET6, link-local
            ]
            with pytest.raises(FetchHostError):
                validate_url_security("http://ipv6-local.example.com/")


# ─────────────────────────────────────── redirect security ─────────────────────

class TestRedirectSecurity:
    def test_redirect_limit_not_exceeded_allowed(self):
        # Should not raise
        check_redirect_security(3, 5, "https://example.com/redirect")

    def test_redirect_limit_exceeded_raises(self):
        with pytest.raises(FetchRedirectError) as exc_info:
            check_redirect_security(5, 5, "https://example.com/redirect")
        assert "limit" in exc_info.value.message.lower()
        assert exc_info.value.status_code == 400

    def test_redirect_to_private_ip_blocked(self):
        """Redirects to private IPs should be blocked."""
        with pytest.raises(FetchRedirectError) as exc_info:
            check_redirect_security(1, 5, "http://192.168.1.1/secret")
        assert "blocked" in exc_info.value.message.lower()

    def test_redirect_to_localhost_blocked(self):
        with pytest.raises(FetchRedirectError):
            check_redirect_security(1, 5, "http://127.0.0.1/")

    def test_redirect_to_cloud_metadata_blocked(self):
        with pytest.raises(FetchRedirectError):
            check_redirect_security(1, 5, "http://169.254.169.254/")

    def test_redirect_to_file_scheme_blocked(self):
        """Redirects to file:// URLs should be blocked."""
        with pytest.raises(FetchRedirectError):
            check_redirect_security(1, 5, "file:///etc/passwd")

    def test_redirect_to_public_allowed(self):
        # Should not raise for public URLs
        check_redirect_security(1, 5, "https://example.com/page")


# ─────────────────────────────────────── utilities ─────────────────────────────

class TestExtractHostname:
    def test_extract_hostname_from_http(self):
        assert extract_hostname("http://example.com/path") == "example.com"

    def test_extract_hostname_with_port(self):
        assert extract_hostname("http://example.com:8080/path") == "example.com"

    def test_extract_hostname_https(self):
        assert extract_hostname("https://sub.example.com/path") == "sub.example.com"

    def test_extract_hostname_no_path(self):
        assert extract_hostname("http://example.com") == "example.com"

    def test_extract_hostname_ipv4(self):
        assert extract_hostname("http://192.168.1.1/") == "192.168.1.1"

    def test_extract_hostname_ipv6(self):
        assert extract_hostname("http://[::1]/") == "::1"


class TestIsInternalUrl:
    def test_localhost_is_internal(self):
        assert is_internal_url("http://127.0.0.1/") is True

    def test_private_ip_is_internal(self):
        assert is_internal_url("http://192.168.1.1/") is True

    def test_public_ip_is_not_internal(self):
        assert is_internal_url("http://1.1.1.1/") is False

    def test_hostname_resolving_to_private_is_internal(self):
        with patch("socket.getaddrinfo") as mock_getaddrinfo:
            mock_getaddrinfo.return_value = [(2, 1, 6, "", ("192.168.1.1", 0))]
            assert is_internal_url("http://internal.example.com/") is True

    def test_hostname_resolving_to_public_is_not_internal(self):
        with patch("socket.getaddrinfo") as mock_getaddrinfo:
            mock_getaddrinfo.return_value = [(2, 1, 6, "", ("93.184.216.34", 0))]
            assert is_internal_url("http://example.com/") is False

    def test_cloud_metadata_is_internal(self):
        assert is_internal_url("http://169.254.169.254/") is True


# ─────────────────────────────────────── edge cases ────────────────────────────

class TestEdgeCases:
    def test_url_without_hostname_raises(self):
        with pytest.raises(FetchHostError):
            validate_url_security("http:///path")

    def test_url_with_credentials_allowed(self):
        # URLs with credentials should be parsed but credentials are stripped by httpx
        # Security check should pass if host is valid
        with patch("socket.getaddrinfo") as mock_getaddrinfo:
            mock_getaddrinfo.return_value = [(2, 1, 6, "", ("93.184.216.34", 0))]
            url, resolved_ip = validate_url_security("http://user:pass@example.com/")
            assert "example.com" in url

    def test_url_with_query_params_allowed(self):
        with patch("socket.getaddrinfo") as mock_getaddrinfo:
            mock_getaddrinfo.return_value = [(2, 1, 6, "", ("93.184.216.34", 0))]
            url, resolved_ip = validate_url_security("http://example.com/path?query=value#fragment")
            assert url == "http://example.com/path?query=value#fragment"

    def test_0_0_0_0_blocked(self):
        """0.0.0.0 is in the reserved network and should be blocked."""
        with pytest.raises(FetchHostError):
            validate_url_security("http://0.0.0.0/")

    def test_255_255_255_255_blocked(self):
        """255.255.255.255 is limited broadcast, in 240.0.0.0/4 reserved range - should be blocked."""
        # 255.255.255.255 is in the 240.0.0.0/4 reserved-for-future-use network
        result = is_internal_url("http://255.255.255.255/")
        assert result is True


# ─────────────────────────────────────── error inheritance ─────────────────────

class TestErrorInheritance:
    def test_fetch_scheme_error_is_security_error(self):
        assert issubclass(FetchSchemeError, FetchSecurityError)

    def test_fetch_host_error_is_security_error(self):
        assert issubclass(FetchHostError, FetchSecurityError)

    def test_fetch_redirect_error_is_security_error(self):
        assert issubclass(FetchRedirectError, FetchSecurityError)

    def test_security_error_has_status_code(self):
        err = FetchSecurityError("test")
        assert err.status_code == 403

    def test_scheme_error_has_400_status(self):
        err = FetchSchemeError("test")
        assert err.status_code == 400

    def test_redirect_error_has_400_status(self):
        err = FetchRedirectError("test")
        assert err.status_code == 400

    def test_security_error_has_code_field(self):
        err = FetchSecurityError("test", code="CUSTOM_CODE")
        assert err.code == "CUSTOM_CODE"

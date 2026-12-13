"""Network permission broker: the web tool may only reach allow-listed domains."""

from __future__ import annotations

from urllib.parse import urlparse


class PermissionDenied(PermissionError):
    pass


class PermissionBroker:
    def __init__(self, domain_allowlist: list[str] | None = None, allow_network: bool = True):
        self.domain_allowlist = [d.lower() for d in (domain_allowlist or [])]
        self.allow_network = allow_network

    def check_url(self, url: str) -> None:
        if not self.allow_network:
            raise PermissionDenied("גישה לרשת חסומה")
        host = (urlparse(url).hostname or "").lower()
        if self.domain_allowlist and not any(
                host == d or host.endswith("." + d) for d in self.domain_allowlist):
            raise PermissionDenied(f"הדומיין {host} אינו ברשימת המותרים")

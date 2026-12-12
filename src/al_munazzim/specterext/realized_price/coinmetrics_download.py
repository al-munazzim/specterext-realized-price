"""User-initiated, bounded full-series download using Specter's network settings."""
from urllib.parse import urlsplit

from .coinmetrics_series import MAX_BYTES, URL


def download(specter):
    """Never accept a caller URL, redirect, environment proxy or wallet dates."""
    if urlsplit(URL).scheme != "https" or urlsplit(URL).hostname != "al-munazzim.github.io":
        raise ValueError("unexpected publisher destination")
    session = specter.requests_session()
    try:
        session.trust_env = False  # no environment proxy or .netrc surprises
        if specter.only_tor:
            proxy = session.proxies.get("https", "")
            if not proxy.startswith("socks5h://") or not session.proxies.get("http", "").startswith("socks5h://"):
                raise ValueError("Tor-only requires Specter's remote-DNS SOCKS proxy")
        response = session.get(URL, stream=True, allow_redirects=False, timeout=(10, 30))
        try:
            if response.status_code != 200 or urlsplit(response.url).scheme != "https" or urlsplit(response.url).hostname != "al-munazzim.github.io" or response.url != URL:
                raise ValueError("publisher response was not the pinned URL")
            size = 0
            chunks = []
            for chunk in response.iter_content(chunk_size=65536):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError("publisher CSV too large")
                chunks.append(chunk)
            return b"".join(chunks).decode("utf-8", errors="strict")
        finally:
            response.close()
    finally:
        session.close()

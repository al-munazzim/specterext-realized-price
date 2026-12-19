"""No wallet-specific request, redirects, proxy bypass or unbounded response."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from al_munazzim.specterext.realized_price.coinmetrics_download import download
from al_munazzim.specterext.realized_price.coinmetrics_series import URL, MAX_BYTES


class DownloadTests(unittest.TestCase):
    def session(self, *, only_tor=False, proxy="socks5h://localhost:9050", status=200, url=URL, chunks=(b"time,PriceUSD\n",)):
        response = Mock(status_code=status, url=url)
        response.iter_content.return_value = iter(chunks)
        session = Mock(proxies={"https": proxy, "http": proxy}, trust_env=True)
        session.get.return_value = response
        specter = SimpleNamespace(only_tor=only_tor, requests_session=Mock(return_value=session))
        return specter, session, response

    def test_pinned_url_and_tor_remote_dns(self):
        specter, session, response = self.session(only_tor=True)
        self.assertEqual(download(specter), "time,PriceUSD\n")
        specter.requests_session.assert_called_once_with()
        session.get.assert_called_once_with(URL, stream=True, allow_redirects=False, timeout=(10, 30))
        self.assertFalse(session.trust_env)
        response.close.assert_called_once()
        session.close.assert_called_once()

    def test_tor_fails_before_network(self):
        for proxy in ("", "socks5://localhost:9050", "http://localhost:9050"):
            with self.subTest(proxy=proxy):
                specter, session, _ = self.session(only_tor=True, proxy=proxy)
                with self.assertRaises(ValueError):
                    download(specter)
                session.get.assert_not_called()
                session.close.assert_called_once()

    def test_redirect_error_and_size_fail_closed(self):
        for fields in ({"status": 302}, {"url": "https://evil.example/csv"},
                       {"chunks": (b"x" * (MAX_BYTES + 1),)}):
            with self.subTest(fields=fields.keys()):
                specter, session, response = self.session(**fields)
                with self.assertRaises(ValueError):
                    download(specter)
                response.close.assert_called_once()
                session.close.assert_called_once()

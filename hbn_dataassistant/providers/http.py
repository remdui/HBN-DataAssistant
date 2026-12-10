"""HTTPS transport for public downloads and bounded metadata requests."""

from functools import cache
import http.client
import json
import ssl
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from .. import __version__
from ..core.catalog.load import BUNDLED_CATALOG, load_catalog
from ..core.source_policy import PUBLIC_ACCESS
from .urls import NITRC_HOST, NITRC_WILDCARD

NITRC_WILDCARD_MODE = "nitrc_wildcard_san"
PUBLIC_HEADERS = {"User-Agent": f"HBN-DataAssistant/{__version__}", "Accept-Encoding": "identity"}


@cache
def _bundled_public_urls():
    """Cache the exact anonymous resource URLs eligible for the NITRC compatibility path."""
    catalog = load_catalog(BUNDLED_CATALOG / "catalog.json")
    return frozenset(
        record["url"]
        for record in catalog["records"]
        if record["route"] in ("http_file", "manifest_member", "documentation")
        and record["access"] in PUBLIC_ACCESS
    )


def _legacy_public_url(url):
    """Check the host and exact catalog URL before using the compatibility path."""
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and parts.netloc == NITRC_HOST
        and not parts.query
        and not parts.fragment
        and url in _bundled_public_urls()
    )


class _HTTPSRedirects(HTTPRedirectHandler):
    """Permit anonymous redirects that stay on HTTPS."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """Refuse a redirect that would leave HTTPS."""
        if urlsplit(newurl).scheme != "https":
            raise URLError("Non-HTTPS redirect refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _NoRedirects(HTTPRedirectHandler):
    """Keep NITRC compatibility requests on their exact approved URL."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """Refuse all redirects on a NITRC compatibility connection."""
        raise URLError("Redirect refused on legacy NITRC connection")


def public_opener():
    """Create an opener that permits HTTPS redirects only."""
    return build_opener(_HTTPSRedirects())


class _NITRCConnection(http.client.HTTPSConnection):
    """Verify the legacy NITRC hostname against its expected certificate SAN."""

    def connect(self):
        # OpenSSL rejects the underscore in this legacy hostname when matching
        # a wildcard. Keep CA validation and check the exact wildcard SAN on
        # the established connection before sending any HTTP request.
        """Establish a CA-verified connection and check the required NITRC DNS identity."""
        super().connect()
        try:
            certificate = self.sock.getpeercert()
            names = {
                name.lower()
                for kind, name in certificate.get("subjectAltName", ())
                if kind == "DNS"
            }
            if NITRC_WILDCARD not in names:
                raise ssl.SSLCertVerificationError(
                    "Legacy NITRC connection requires DNS SAN " + NITRC_WILDCARD
                )
        except BaseException:
            self.close()
            raise


class _NITRCHandler(HTTPSHandler):
    """Limit the legacy certificate compatibility path to anonymous GET requests."""

    def https_open(self, req):
        """Verify that the request qualifies for the NITRC compatibility connection."""
        if (
            not _legacy_public_url(req.full_url)
            or req.get_method() != "GET"
            or any(name.lower() in ("authorization", "cookie") for name, _ in req.header_items())
        ):
            raise URLError("Legacy NITRC TLS is restricted to approved public resources")
        context = ssl.create_default_context()
        context.check_hostname = False
        # CERT_REQUIRED remains in force. No unverified SSL context is used.
        return self.do_open(_NITRCConnection, req, context=context)


def open_public_https(request, *, opener, timeout):
    """Open an anonymous HTTPS request and return the response and TLS verification mode."""
    try:
        return opener.open(request, timeout=timeout), "standard"
    except URLError as exc:
        # X509_V_ERR_HOSTNAME_MISMATCH (62). Never retry a failed CA,
        # expiry, or other certificate check using alternate validation.
        if not (
            _legacy_public_url(request.full_url)
            and isinstance(exc.reason, ssl.SSLCertVerificationError)
            and getattr(exc.reason, "verify_code", None) == 62
        ):
            raise
        response = build_opener(_NITRCHandler(), _NoRedirects()).open(request, timeout=timeout)
        return response, NITRC_WILDCARD_MODE


class HTTPClient:
    """Fetch public metadata with a limit on response size."""

    def __init__(self, timeout=15, max_bytes=128 * 1024**2):
        """Set the request timeout and maximum metadata response size."""
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.last_tls_mode = "standard"
        self._opener = public_opener()

    def get(self, url):
        """Read bounded HTTPS response bytes and record the TLS verification mode."""
        self.last_tls_mode = "standard"
        if urlsplit(url).scheme != "https":
            raise ValueError("Metadata requests require HTTPS")
        request = Request(url, headers=PUBLIC_HEADERS)
        response, self.last_tls_mode = open_public_https(
            request, opener=self._opener, timeout=self.timeout
        )
        with response:
            if urlsplit(response.geturl()).scheme != "https":
                raise ValueError("Non-HTTPS redirect")
            content = response.read(self.max_bytes + 1)
        if len(content) > self.max_bytes:
            raise ValueError("Metadata response exceeds configured size limit")
        return content

    def json(self, url):
        """Fetch and decode a public JSON document."""
        return json.loads(self.get(url))

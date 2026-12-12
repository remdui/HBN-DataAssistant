"""NITRC account sessions and explicitly reviewed HBN release inventories."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import cache
from http.cookiejar import Cookie, CookieJar
from html.parser import HTMLParser
import json
import os
import re
from socket import gaierror
import ssl
from threading import RLock
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    HTTPCookieProcessor,
    HTTPSHandler,
    Request,
    build_opener,
)

from ..core.catalog.load import BUNDLED_CATALOG, load_catalog
from ..core.identity import normalize
from .http import PUBLIC_HEADERS, _NITRCConnection, _NoRedirects, open_public_https, public_opener
from .urls import NITRC_HOST, NITRC_RELEASE_HOST, public_locator_url

ACCOUNT = f"https://{NITRC_RELEASE_HOST}"
LOGIN = ACCOUNT + "/account/login.php"
REGISTER = ACCOUNT + "/account/register.php"
PROJECT_ACCESS = f"https://{NITRC_HOST}/indi/req_access.html"
DASHBOARD = ACCOUNT + "/my/"
SERVICE = "HBN-DataAssistant"
SESSION_KEY = "nitrc-session"
ARCHIVE_BUCKET = "fcp-indi"
SIGN_IN_SERVICE = "NITRC’s sign-in service"
NITRC_USERNAME_ENV = "HBN_NITRC_USERNAME"
NITRC_PASSWORD_ENV = "HBN_NITRC_PASSWORD"


@dataclass(frozen=True)
class SessionStatus:
    """The account state plus any explanation from its last verification."""

    state: str
    remembered: bool = False
    notice: str = ""
    browser_required: bool = False


class BrowserVerificationRequired(ValueError):
    """NITRC returned a browser check before the account page."""

    def __init__(self):
        super().__init__("NITRC is asking for browser verification. Open NITRC in a browser to continue there.")


def _service_notice(error, service):
    """Describe a failed request without exposing URLs, cookies, or account details."""
    if isinstance(error, BrowserVerificationRequired):
        return str(error)
    if isinstance(error, HTTPError):
        if 500 <= error.code < 600:
            return f"{service} returned a server error (HTTP {error.code}). Try again shortly."
        if error.code == 429:
            return f"{service} is limiting requests. Try again shortly."
        return ""
    cause = error.reason if isinstance(error, URLError) else error
    if isinstance(cause, (TimeoutError, ConnectionError, gaierror)):
        return f"Could not reach {service}. Try again shortly."
    return ""


@dataclass(frozen=True)
class Archive:
    """One participant archive linked by a NITRC release."""

    participant: str
    key: str

    @property
    def locator(self):
        """Use the same archive location for metadata and for the transfer."""
        return {"kind": "s3", "bucket": ARCHIVE_BUCKET, "key": self.key}


def archive_sizes(archives):
    """Look up selected archive sizes with bounded, anonymous HEAD requests."""
    with ThreadPoolExecutor(max_workers=6) as pool:
        return dict(zip(archives, pool.map(_archive_size, archives)))


def _archive_size(archive):
    """Return the provider's size, when available, without reading any file data."""
    url = public_locator_url(archive.locator)
    request = Request(url, headers=PUBLIC_HEADERS, method="HEAD")
    try:
        response, _ = open_public_https(request, opener=public_opener(), timeout=8)
        with response:
            length = int(response.headers.get("Content-Length", "0"))
            return length if length > 0 else None
    except (OSError, ValueError):
        return None


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.project_links = []
        self._heading = None
        self._projects = False
        self.inputs = []
        self.form = None
        self.login_form = None
        self.fields = {}
        self.browser_check = False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "script" and values.get("id") == "anubis_challenge":
            self.browser_check = True
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self._heading = []
        if tag == "a":
            href = values.get("href") or ""
            self.links.append(href)
            if self._projects:
                self.project_links.append(href)
        elif tag == "form":
            self.form = (values, {})
        elif tag == "input":
            self.inputs.append(values)
            if self.form and values.get("name"):
                self.form[1][values["name"]] = values.get("value") or ""

    def handle_data(self, data):
        if self._heading is not None:
            self._heading.append(data)

    def handle_endtag(self, tag):
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"} and self._heading is not None:
            title = " ".join("".join(self._heading).casefold().split())
            self._projects = title in {
                "my projects",
                "my tools/resources",
                "my tools and resources",
            }
            self._heading = None
        if tag == "form" and self.form:
            attrs, fields = self.form
            if (
                attrs.get("method", "").lower() == "post"
                and {"form_loginname", "form_pw"} <= fields.keys()
            ):
                self.login_form, self.fields = attrs.get("action"), fields
            self.form = None


def _parse(response):
    payload = response.read(4 * 1024**2 + 1)
    if len(payload) > 4 * 1024**2:
        raise ValueError("NITRC page exceeds the allowed size")
    page = _Page()
    page.feed(payload.decode("utf-8", errors="replace"))
    page.close()
    if page.browser_check:
        raise BrowserVerificationRequired()
    return page


def _account_url(url):
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.netloc == NITRC_RELEASE_HOST


class _AccountRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _account_url(newurl) or (req.get_method() == "POST" and code in (307, 308)):
            raise URLError("NITRC account redirect refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _ReleaseTransport(HTTPSHandler):
    def __init__(self, release_url, cookie_jar):
        super().__init__()
        self.release_url = release_url
        self.jar = cookie_jar

    def https_open(self, request):
        if request.full_url != self.release_url or request.get_method() != "GET":
            raise URLError("Unexpected NITRC release request")
        # Only jar-selected cookies can be sent, and only after certificate verification.
        if self.jar is not None:
            self.jar.add_cookie_header(request)
        context = ssl.create_default_context()
        context.check_hostname = False
        return self.do_open(_NITRCConnection, request, context=context)


def _release_url(record):
    url = record.get("target_url", "")
    parts = urlsplit(url)
    if (
        record.get("route") != "nitrc_release"
        or parts.scheme != "https"
        or parts.netloc != NITRC_HOST
        or parts.query
        or parts.fragment
        or not re.fullmatch(
            r"/indi/cmi_healthy_brain_network/downloads/downloads_(MRI|EEG)_R[0-9_]+\.html",
            parts.path,
        )
    ):
        raise ValueError("Unsupported NITRC release page")
    return url


@cache
def _bundled_releases():
    bundle = load_catalog(BUNDLED_CATALOG / "catalog.json")
    return {row["id"]: row for row in bundle["records"] if row["route"] == "nitrc_release"}


def _archives(page, modality):
    prefix = f"/data/Archives/HBN/{modality}/"
    result = set()
    for attrs in page.inputs:
        if attrs.get("type") != "checkbox" or not re.fullmatch(r"file\d+", attrs.get("name") or ""):
            continue
        parts = urlsplit(attrs.get("value") or "")
        if (
            parts.scheme != "https"
            or parts.netloc != f"{ARCHIVE_BUCKET}.s3.amazonaws.com"
            or parts.query
            or parts.fragment
            or not parts.path.startswith(prefix)
        ):
            continue
        match = re.fullmatch(
            r"(?:[A-Za-z0-9_-]+/)*(?:sub-)?(NDAR[A-Z0-9]+)\.tar\.gz",
            parts.path.removeprefix(prefix),
        )
        if match and (participant := normalize(match[1])):
            item = Archive(participant, parts.path.removeprefix("/"))
            public_locator_url(item.locator)
            result.add(item)
    return tuple(sorted(result, key=lambda archive: archive.key))


def _credential_store():
    try:
        import keyring

        backend = keyring.get_keyring()
        if type(backend).__module__ in {
            "keyring.backends.SecretService",
            "keyring.backends.macOS",
            "keyring.backends.Windows",
            "keyring.backends.kwallet",
        }:
            return backend
    except Exception:
        pass
    return None


def _serialize_cookie(cookie):
    fields = dict(vars(cookie))
    fields["rest"] = fields.pop("_rest")
    return fields


def _restore_cookie(fields):
    cookie = Cookie(**fields)
    if cookie.domain.lstrip(".") not in {
        "nitrc.org",
        NITRC_RELEASE_HOST,
        "projects.nitrc.org",
        NITRC_HOST,
    }:
        raise ValueError("Unexpected NITRC cookie domain")
    return cookie


class NitrcSession:
    """Keep NITRC cookies separate from public HTTP clients and workspace files."""

    def __init__(self, *, store_factory=_credential_store, opener_factory=build_opener):
        self._lock = RLock()
        self._store_factory = store_factory
        self._opener_factory = opener_factory
        self._jar = CookieJar()
        self.status = SessionStatus("signed_out")
        self.inventories = {}
        self.public_membership = {}

    def _open(self, url, *, data=None):
        if not _account_url(url):
            raise ValueError("Unexpected NITRC account endpoint")
        return self._opener_factory(_AccountRedirects(), HTTPCookieProcessor(self._jar)).open(
            Request(url, data=data, headers=PUBLIC_HEADERS), timeout=12
        )

    def _verify(self):
        with self._open(DASHBOARD) as response:
            path = urlsplit(response.geturl()).path.rstrip("/")
            if path == "/account/login.php":
                if _parse(response).login_form:
                    return "signed_out"
                raise ValueError("NITRC did not return its usual sign-in form")
            if path != "/my":
                raise ValueError("Unexpected NITRC account response")
            page = _parse(response)
        paths = {
            urlsplit(urljoin(DASHBOARD, href)).path.rstrip("/")
            for href in page.links
            if _account_url(urljoin(DASHBOARD, href))
        }
        if "/account/logout.php" not in paths:
            raise ValueError("NITRC did not identify an authenticated account")
        projects = {
            urlsplit(urljoin(DASHBOARD, href)).path.rstrip("/")
            for href in page.project_links
            if _account_url(urljoin(DASHBOARD, href))
        }
        return "project_confirmed" if "/projects/fcon_1000" in projects else "project_unconfirmed"

    def _remember(self):
        try:
            if store := self._store_factory():
                store.set_password(
                    SERVICE,
                    SESSION_KEY,
                    json.dumps(
                        [
                            _serialize_cookie(cookie)
                            for cookie in self._jar
                            if not cookie.is_expired()
                        ]
                    ),
                )
                return True
        except Exception:
            pass
        return False

    def _forget(self):
        try:
            if store := self._store_factory():
                if store.get_password(SERVICE, SESSION_KEY) is not None:
                    store.delete_password(SERVICE, SESSION_KEY)
        except Exception:
            return False
        return True

    def restore(self):
        with self._lock:
            try:
                store = self._store_factory()
                snapshot = store.get_password(SERVICE, SESSION_KEY) if store else None
                if not snapshot:
                    return self.status
                for fields in json.loads(snapshot):
                    cookie = _restore_cookie(fields)
                    if not cookie.is_expired():
                        self._jar.set_cookie(cookie)
            except Exception:
                self._jar.clear()
                return self.status
            try:
                return self._refresh(remembered=True)
            except (OSError, ValueError):
                return self.status

    def _refresh(self, *, remembered=False):
        try:
            state = self._verify()
        except (OSError, ValueError) as error:
            self.inventories.clear()
            self.status = SessionStatus(
                "unavailable", remembered, _service_notice(error, SIGN_IN_SERVICE),
                browser_required=isinstance(error, BrowserVerificationRequired),
            )
            raise
        if state == "signed_out" or (
            state == "project_unconfirmed" and self.status.state == "project_confirmed"
        ):
            self.inventories.clear()
        if state == "signed_out":
            self._jar.clear()
            pending = remembered and not self._forget()
            notice = (
                "NITRC ended the saved session. Sign in again to continue." if remembered else ""
            )
            self.status = SessionStatus("signed_out", pending, notice)
        else:
            self.status = SessionStatus(state, remembered)
        return self.status

    def sign_in(self, username, password, *, remember=True):
        """Authenticate with NITRC and optionally save the session in the OS credential store."""
        with self._lock:
            if not username.strip() or not password:
                raise ValueError("Enter your NITRC login name and password.")
            remembered = self.status.remembered
            self._jar.clear()
            self.inventories.clear()
            try:
                with self._open(LOGIN) as response:
                    page = _parse(response)
                action = urljoin(LOGIN, page.login_form or "")
                if (
                    not _account_url(action)
                    or urlsplit(action).path.rstrip("/") != "/account/login.php"
                ):
                    raise ValueError("Unexpected login form")
                if not page.login_form or not {"form_loginname", "form_pw"} <= page.fields.keys():
                    raise ValueError("NITRC login form not found")
                fields = {
                    name: value
                    for name, value in page.fields.items()
                    if name not in ("form_loginname", "form_pw", "return_to", "login")
                }
                fields.update(
                    form_loginname=username.strip(),
                    form_pw=password,
                    return_to="/my/",
                    login="Log In",
                )
                with self._open(action, data=urlencode(fields).encode()) as response:
                    _parse(response)
                self._refresh()
            except (OSError, ValueError) as error:
                self._jar.clear()
                self.status = SessionStatus(
                    "unavailable", remembered, _service_notice(error, SIGN_IN_SERVICE),
                    browser_required=isinstance(error, BrowserVerificationRequired),
                )
                return self.status
            if self.status.state == "signed_out":
                self.status = SessionStatus("credentials_rejected", remembered)
            elif remember:
                self.status = SessionStatus(self.status.state, self._remember())
            return self.status

    def sign_in_from_environment(self, *, remember=False):
        """Use NITRC credentials supplied through the job's environment."""
        username = os.environ.get(NITRC_USERNAME_ENV, "").strip()
        password = os.environ.get(NITRC_PASSWORD_ENV, "")
        missing = [
            name
            for name, value in ((NITRC_USERNAME_ENV, username), (NITRC_PASSWORD_ENV, password))
            if not value
        ]
        if missing:
            raise ValueError(
                f"Sign in to NITRC in Settings or set {' and '.join(missing)} in your environment."
            )
        return self.sign_in(username, password, remember=remember)

    def sign_out(self):
        with self._lock:
            self._jar.clear()
            self.inventories.clear()
            if not self._forget():
                self.status = SessionStatus("signed_out", True)
                raise OSError(
                    "Unable to clear the saved NITRC session from the OS credential store."
                )
            self.status = SessionStatus("signed_out")
            return self.status

    @property
    def signed_in(self):
        """Whether the account session was authenticated, independent of dashboard membership."""
        return self.status.state in {"project_confirmed", "project_unconfirmed"}

    def supports_release(self, record):
        """Match a release to its exact cataloged URL and modality."""
        reviewed = _bundled_releases().get(record["id"])
        return bool(
            reviewed
            and all(
                record.get(key) == reviewed[key]
                for key in ("target_url", "route", "modality", "access")
            )
        )

    def observe_public_membership(self, record):
        """Read published archive listings anonymously to count observed IDs."""
        archives = self.public_release_archives(record)
        self.public_membership[record["id"]] = frozenset(item.participant for item in archives)

    def public_release_archives(self, record):
        """Return the recognized archive links from a published release page."""
        reviewed = _bundled_releases().get(record["id"])
        if not reviewed or record.get("target_url") != reviewed["target_url"]:
            raise ValueError("This release has no bundled public listing URL.")
        url = _release_url(reviewed)
        opener = self._opener_factory(_ReleaseTransport(url, None), _NoRedirects())
        try:
            with opener.open(Request(url, headers=PUBLIC_HEADERS), timeout=12) as response:
                archives = _archives(_parse(response), reviewed["modality"])
        except (OSError, ValueError):
            raise ValueError("The provider's public listing could not be verified.") from None
        if not archives:
            raise ValueError("No recognizable public archive links were found.")
        return archives

    def _authenticate_release(self):
        """Verify the current or saved session before using credentials from the environment."""
        if self.signed_in:
            try:
                self._refresh(remembered=self.status.remembered)
            except (OSError, ValueError):
                return
        else:
            self.restore()
        if not self.signed_in and not self.status.remembered:
            self.sign_in_from_environment()

    def discover_release(self, record):
        """Read the exact release and accept only its recognized archive listing."""
        with self._lock:
            if not self.supports_release(record):
                raise ValueError("This NITRC release is outside the bundled catalog.")
            self._authenticate_release()
            if self.status.state == "unavailable":
                raise OSError(
                    self.status.notice or "NITRC sign-in could not be verified. Try again shortly."
                )
            if not self.signed_in:
                raise ValueError(
                    f"NITRC did not accept the sign-in. Check {NITRC_USERNAME_ENV} and "
                    f"{NITRC_PASSWORD_ENV}, or sign in again in Settings."
                )
            self.inventories.pop(record["id"], None)
            url = _release_url(record)
            opener = self._opener_factory(_ReleaseTransport(url, self._jar), _NoRedirects())
            try:
                with opener.open(Request(url, headers=PUBLIC_HEADERS), timeout=15) as response:
                    archives = _archives(_parse(response), record["modality"])
            except OSError as error:
                notice = _service_notice(error, "the NITRC release page")
                if not notice:
                    raise
                raise OSError(notice) from error
            if not archives:
                raise ValueError(
                    "NITRC did not return an archive listing for this account and release."
                )
            self.inventories[record["id"]] = archives
            return archives

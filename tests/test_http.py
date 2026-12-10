import io
from pathlib import Path
import ssl
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request

from hbn_dataassistant.api import Catalog
from hbn_dataassistant.core.catalog import PUBLIC_ACCESS
from hbn_dataassistant.providers.http import (
    HTTPClient, NITRC_HOST, _legacy_public_url, _NITRCConnection,
    _NITRCHandler, _NoRedirects, _HTTPSRedirects,
)
from hbn_dataassistant.research.downloads import Downloader, direct_file_plan

URL = f'https://{NITRC_HOST}/indi/cmi_healthy_brain_network/MRI_EEG.html'


def verification_error(code):
    error = ssl.SSLCertVerificationError('certificate verification failed')
    error.verify_code = code
    return URLError(error)


class HTTPTests(unittest.TestCase):
    def test_strict_scope(self):
        self.assertTrue(_legacy_public_url(URL))
        for url in (URL + '?login=1', URL.replace('https:', 'http:'),
                    URL.replace('MRI_EEG.html', 'downloads/a.html'),
                    URL.replace('MRI_EEG.html', 'File/metadata.csv'),
                    URL.replace(NITRC_HOST, NITRC_HOST + '.example.org'),
                    URL.replace(NITRC_HOST, 'user@' + NITRC_HOST),
                    URL.replace(NITRC_HOST, NITRC_HOST + ':443')):
            with self.subTest(url=url):
                self.assertFalse(_legacy_public_url(url))

    def test_retry_only_hostname_mismatch(self):
        response = io.BytesIO(b'public metadata')
        response.geturl = lambda: URL
        standard, legacy = Mock(), Mock()
        standard.open.side_effect = verification_error(62)
        legacy.open.return_value = response
        with patch('hbn_dataassistant.providers.http.build_opener', side_effect=[standard, legacy]) as opener:
            client = HTTPClient()
            self.assertEqual(client.get(URL), b'public metadata')
            self.assertEqual(client.last_tls_mode, 'nitrc_wildcard_san')
            self.assertEqual(opener.call_count, 2)

    def test_downloader_retries_cataloged_public_nitrc_files(self):
        catalog = Catalog()
        records = [record for record in catalog.search()
                   if record['route'] in ('http_file', 'manifest_member')
                   and record['access'] in PUBLIC_ACCESS
                   and urlsplit(record['url']).hostname == NITRC_HOST]
        self.assertIn('metadata_r11_1', {record['id'] for record in records})
        self.assertIn('pheno_dictionary_r11', {record['id'] for record in records})
        with tempfile.TemporaryDirectory() as destination:
            for record in records:
                rid, url = record['id'], record['url']
                with self.subTest(record=rid), patch(
                    'hbn_dataassistant.providers.http.build_opener'
                ) as build_legacy_opener:
                    plan = direct_file_plan(catalog, rid)
                    content = b'example download'
                    response = io.BytesIO(content)
                    response.geturl = lambda: url
                    response.headers = {'Content-Type': 'application/octet-stream',
                                        'Content-Length': str(len(content))}
                    standard = Mock()
                    standard.open.side_effect = verification_error(62)
                    legacy = build_legacy_opener.return_value
                    legacy.open.return_value = response
                    folder = Downloader(opener=standard).execute(plan, Path(destination) / rid)
                    self.assertEqual((folder / plan.files[0].path).read_bytes(), content)
                    legacy.open.assert_called_once_with(standard.open.call_args.args[0], timeout=60)
                    handler, redirects = build_legacy_opener.call_args.args
                    self.assertIsInstance(handler, _NITRCHandler)
                    self.assertIsInstance(redirects, _NoRedirects)

    def test_login_gated_nitrc_releases_are_excluded(self):
        catalog = Catalog()
        for record in catalog.search(access='nitrc_account_and_project_registration'):
            with self.subTest(record=record['id']):
                self.assertFalse(_legacy_public_url(record['target_url']))
                with self.assertRaises(ValueError):
                    direct_file_plan(catalog, record['id'])

    def test_no_retry_for_other_hosts_or_certificate_errors(self):
        for url, code in ((URL, 10), (URL, 20), ('https://api.nemar.org/datasets/a', 62),
                          (URL.replace('MRI_EEG.html', 'downloads/a.html'), 62)):
            with self.subTest(url=url, code=code):
                standard = Mock()
                standard.open.side_effect = verification_error(code)
                with patch('hbn_dataassistant.providers.http.build_opener', return_value=standard) as opener:
                    with self.assertRaises(URLError):
                        HTTPClient().get(url)
                    self.assertEqual(opener.call_count, 1)

    def test_ca_validation_remains_required(self):
        handler = _NITRCHandler()
        with patch.object(handler, 'do_open') as open_connection:
            handler.https_open(Request(URL))
            context = open_connection.call_args.kwargs['context']
            self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
            self.assertFalse(context.check_hostname)
        with self.assertRaises(URLError):
            handler.https_open(Request(URL, data=b'password=example'))
        for header in ('Authorization', 'Cookie'):
            with self.assertRaises(URLError):
                handler.https_open(Request(URL, headers={header: 'example'}))

    def test_expected_san_required(self):
        for san in ('*.projects.nitrc.org', '*.nitrc.org', 'unrelated.example'):
            with self.subTest(san=san):
                connection = _NITRCConnection(NITRC_HOST)
                socket = Mock()
                socket.getpeercert.return_value = {'subjectAltName': [('DNS', san)]}
                def establish(*args):
                    connection.sock = socket
                with patch('http.client.HTTPSConnection.connect', side_effect=establish):
                    if san == '*.projects.nitrc.org':
                        connection.connect()
                        socket.close.assert_not_called()
                    else:
                        with self.assertRaises(ssl.SSLCertVerificationError):
                            connection.connect()
                        socket.close.assert_called_once()
                connection.close()

    def test_redirect_policy(self):
        request = Request(URL)
        with self.assertRaises(URLError):
            _HTTPSRedirects().redirect_request(request, None, 302, '', {}, 'http://example.org')
        with self.assertRaises(URLError):
            _NoRedirects().redirect_request(request, None, 302, '', {}, 'https://example.org')


if __name__ == '__main__':
    unittest.main()

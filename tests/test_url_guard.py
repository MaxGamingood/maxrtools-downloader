import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server  # noqa: E402


PUBLIC = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('142.250.72.14', 443))]
PUBLIC6 = [(socket.AF_INET6, socket.SOCK_STREAM, 6, '', ('2607:f8b0:4006:80b::200e', 443, 0, 0))]
PRIVATE = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('10.0.0.5', 443))]
LOOPBACK = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', 443))]
METADATA = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('169.254.169.254', 443))]
MIXED = PUBLIC + PRIVATE


class URLGuardTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(server.socket, 'getaddrinfo', return_value=PUBLIC)
        self.addCleanup(patcher.stop)
        self.dns = patcher.start()

    def test_accepts_standard_video_urls(self):
        for url in (
            'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
            'https://youtube.com/watch?v=dQw4w9WgXcQ&t=30s',
            'https://m.youtube.com/watch?v=dQw4w9WgXcQ',
            'https://music.youtube.com/watch?v=dQw4w9WgXcQ',
            'https://youtu.be/dQw4w9WgXcQ',
            'https://www.youtu.be/dQw4w9WgXcQ',
            'https://www.youtube.com/shorts/dQw4w9WgXcQ',
            'https://www.youtube.com/live/dQw4w9WgXcQ',
            'https://www.youtube.com/embed/dQw4w9WgXcQ',
            'https://www.youtube.com./watch?v=dQw4w9WgXcQ',
            'HTTPS://WWW.YOUTUBE.COM/watch?v=dQw4w9WgXcQ',
        ):
            with self.subTest(url=url):
                self.assertTrue(server.is_safe_youtube_url(url))

    def test_accepts_public_ipv6(self):
        self.dns.return_value = PUBLIC6
        self.assertTrue(server.is_safe_youtube_url('https://youtu.be/dQw4w9WgXcQ'))

    def test_rejects_non_http_schemes(self):
        for url in (
            'file:///etc/passwd',
            'gopher://youtube.com/watch?v=dQw4w9WgXcQ',
            'ftp://youtube.com/watch?v=dQw4w9WgXcQ',
            'javascript:alert(1)',
            'data:text/html,hi',
        ):
            with self.subTest(url=url):
                self.assertFalse(server.is_safe_youtube_url(url))

    def test_rejects_private_and_metadata_addresses(self):
        for answer in (PRIVATE, LOOPBACK, METADATA, MIXED):
            with self.subTest(answer=answer):
                self.dns.return_value = answer
                self.assertFalse(server.is_safe_youtube_url(
                    'https://www.youtube.com/watch?v=dQw4w9WgXcQ'))

    def test_rejects_dns_failure(self):
        self.dns.side_effect = socket.gaierror('no dns')
        self.assertFalse(server.is_safe_youtube_url(
            'https://www.youtube.com/watch?v=dQw4w9WgXcQ'))

    def test_rejects_lookalike_hosts_and_userinfo(self):
        for url in (
            'https://youtube.com.evil.com/watch?v=dQw4w9WgXcQ',
            'https://evil.com/youtube.com/watch?v=dQw4w9WgXcQ',
            'https://youtube.com@evil.com/watch?v=dQw4w9WgXcQ',
            'https://user:pass@youtube.com/watch?v=dQw4w9WgXcQ',
            'https://youtube.com:8443/watch?v=dQw4w9WgXcQ',
            'https://youtube.com:443/watch?v=dQw4w9WgXcQ',
            'https://169.254.169.254/latest/meta-data/',
            'https://[::1]/watch?v=dQw4w9WgXcQ',
        ):
            with self.subTest(url=url):
                self.assertFalse(server.is_safe_youtube_url(url))

    def test_rejects_unrecognised_paths_and_ids(self):
        for url in (
            'https://www.youtube.com/redirect?q=http://169.254.169.254/',
            'https://www.youtube.com/watch?v=short',
            'https://www.youtube.com/watch',
            'https://youtu.be/',
            'https://youtu.be/dQw4w9WgXcQ/extra',
            'https://www.youtube.com/playlist?list=PL123',
            'https://www.youtube.com/watch?v=dQw4w9WgXcQ%00',
        ):
            with self.subTest(url=url):
                self.assertFalse(server.is_safe_youtube_url(url))

    def test_rejects_garbage_input(self):
        for value in (None, '', '   ', 123, ['https://youtu.be/dQw4w9WgXcQ'],
                      'https://www.youtube.com/watch?v=' + 'a' * 3000):
            with self.subTest(value=value):
                self.assertFalse(server.is_safe_youtube_url(value))

    def test_commands_disable_ytdlp_config(self):
        req = {'url': 'https://youtu.be/dQw4w9WgXcQ',
               'downloadMode': 'audio', 'audioFormat': 'mp3'}
        cmd = server.build_cmd('/usr/bin/yt-dlp', req, '/tmp')
        self.assertIn('--ignore-config', cmd)
        self.assertEqual(cmd[-1], req['url'])
        stream = server.build_stream_cmd('/usr/bin/yt-dlp', req, 'audio')
        self.assertIn('--ignore-config', stream)
        self.assertEqual(stream[-1], req['url'])


if __name__ == '__main__':
    unittest.main()


class ClientIPTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(server, 'TRUST_PROXY', True)
        self.addCleanup(patcher.stop)
        patcher.start()

    class FakeHeaders:
        def __init__(self, data):
            self.data = data

        def get(self, name, default=''):
            return self.data.get(name, default)

    def fake_handler(self, headers, remote):
        class H:
            pass
        h = H()
        h.headers = self.FakeHeaders(headers)
        h.client_address = (remote, 0)
        return h

    def test_uses_proxy_appended_entry(self):
        h = self.fake_handler({'X-Forwarded-For': '9.9.9.9, 203.0.113.7'},
                              '198.51.100.2')
        self.assertEqual(server.client_ip(h), '203.0.113.7')

    def test_uses_single_proxy_value(self):
        h = self.fake_handler({'X-Forwarded-For': '203.0.113.7'},
                              '198.51.100.2')
        self.assertEqual(server.client_ip(h), '203.0.113.7')

    def test_ignores_xff_without_trust(self):
        with mock.patch.object(server, 'TRUST_PROXY', False):
            h = self.fake_handler({'X-Forwarded-For': '9.9.9.9'},
                                  '198.51.100.2')
            self.assertEqual(server.client_ip(h), '198.51.100.2')

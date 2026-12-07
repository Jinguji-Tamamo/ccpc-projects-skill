"""Regression tests for access signals, pacing and partial batch handling."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccpc_mcp import BrowserService
from project_query import LIST, QueryFailure, QueryMixin, retry_delay


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.service = QueryMixin()
        self.service.context = Mock()
        self.service._headers = {}
        self.service._auth_until = 999

    def test_http_and_business_codes(self):
        for code, status in [(401, 'needs_login'), (403, 'access_denied'),
                             (429, 'rate_limited'), (608, 'verification_required')]:
            for http, payload in [(200, {'code': str(code)}), (code, None)]:
                with self.subTest(code=code, http=http):
                    error = self.service.access_error(http, payload, {}, 'project_detail')
                    self.assertEqual(error.result['status'], status)
                    self.assertEqual(error.result['operation'], 'project_detail')

    def test_denial_does_not_invalidate_login(self):
        self.service.access_error(403, None, {}, 'filter_options')
        self.assertEqual(self.service._auth_until, 999)
        self.service.access_error(200, {'code': 401}, {}, 'search_page')
        self.assertEqual(self.service._auth_until, 0)

    def test_retry_after_date_and_fallback(self):
        from datetime import datetime, timezone
        with patch('project_query.datetime') as clock:
            clock.now.return_value = datetime(2026, 12, 7, tzinfo=timezone.utc)
            self.assertEqual(retry_delay('Mon, 07 Dec 2026 00:02:00 GMT'), 120)
        self.assertEqual(retry_delay(None), 60)
        self.assertEqual(retry_delay('invalid'), 60)

    @patch('project_query.time.monotonic', return_value=100)
    def test_http_429_blocks_second_call_before_network(self, clock):
        fetch = self.service.context.request.fetch
        response = fetch.return_value
        response.status = 429
        response.headers = {'retry-after': '90'}
        for _ in range(2):
            with self.assertRaises(QueryFailure) as caught:
                self.service.api(LIST + '?pageNo=1', {})
            self.assertEqual(caught.exception.result['retry_after_seconds'], 90)
        fetch.assert_called_once()
        response.json.assert_not_called()
        response.dispose.assert_called_once()
        clock.return_value += 91
        self.service.check_cooldown()

    def test_pacing_is_shared_across_operations(self):
        with patch('project_query.time.monotonic', return_value=100), patch('project_query.time.sleep') as sleep:
            self.service.pace_request()
            self.service.pace_request()
            sleep.assert_called_once_with(2)

    def test_login_cache_and_explicit_check(self):
        service = BrowserService()
        self.addCleanup(service.pool.shutdown)
        service.page = Mock()
        password = service.page.locator.return_value.first
        password.is_visible.return_value = False
        service.page.goto.return_value = None
        with patch.object(service, 'pace_request'), patch('ccpc_mcp.time.monotonic', return_value=100) as clock:
            for _ in range(2):
                self.assertEqual(service.session_status()['status'], 'authenticated')
            service.page.goto.assert_called_once()
            service.session_status(force=True)
            clock.return_value += 121
            service.session_status()
            self.assertEqual(service.page.goto.call_count, 3)
            password.is_visible.return_value = True
            self.assertEqual(service.session_status()['status'], 'needs_login')

    def test_detail_batch_stops_on_business_verification(self):
        self.service._candidates = {key: {'title': 'example', 'projectType': 0} for key in ['a', 'b']}
        detail = self.service.context.new_page.return_value
        callbacks = {}
        detail.on.side_effect = callbacks.__setitem__
        response = Mock(url='https://java.ccpc360.com/project-accurate/details?id=a',
                        status=200, headers={})
        response.json.return_value = {'code': 608}
        def navigate(*args, **kwargs):
            callbacks['response'](response)
        detail.goto.side_effect = navigate
        result = self.service.detail_native(['a', 'b'], True, 2)
        self.assertEqual(result['error']['status'], 'verification_required')
        self.assertEqual(result['error']['operation'], 'project_detail')
        self.assertEqual(result['remaining_ids'], ['b'])
        self.assertEqual(result['contact_views_used'], 0)
        self.service.context.new_page.assert_called_once()
        self.assertIs(self.service._verification_page, detail)
        detail.close.assert_not_called()

    def test_contact_limit_stops_batch_after_first_click(self):
        self.service._candidates = {key: {'title': 'example', 'projectType': 0} for key in ['a', 'b']}
        detail = self.service.context.new_page.return_value
        detail.goto.return_value = None
        callbacks = {}
        detail.on.side_effect = callbacks.__setitem__
        nodes = {}
        def locator(selector):
            return nodes.setdefault(selector, Mock())
        detail.locator.side_effect = locator
        locator('.app-main').inner_text.return_value = 'example'
        locator('.fullName').count.return_value = 2
        card = locator('.fullName').nth.return_value.locator.return_value
        card.count.return_value = 1
        button = card.get_by_role.return_value
        button.count.return_value = 1
        response = Mock(url='https://java.ccpc360.com/contact/view', status=429, headers={'retry-after':'30'})
        response.request.resource_type = 'xhr'
        button.first.click.side_effect = lambda **kw: callbacks['response'](response)
        with patch.object(self.service, 'notice_error', return_value=None), patch.object(self.service, 'pace_request'):
            result = self.service.detail_native(['a', 'b'], True, 2)
        self.assertEqual(result['error']['operation'], 'contact_view')
        self.assertEqual(result['error']['status'], 'rate_limited')
        self.assertEqual(result['remaining_ids'], ['b'])
        self.assertEqual(result['contact_views_used'], 1)
        button.first.click.assert_called_once()

    def test_visible_notice_without_status_code(self):
        page = Mock()
        page.locator.return_value.all_inner_texts.return_value = ['访问过于频繁，请稍后再试']
        issue = self.service.notice_error(page, 'contact_view')
        self.assertEqual(issue.result['source'], 'website_notice')
        self.assertEqual(issue.result['status'], 'rate_limited')


if __name__ == '__main__':
    unittest.main()

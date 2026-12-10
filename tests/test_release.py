import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch
import urllib.error

import check
import publish

NAMES = ['BUILD-INFO.txt', 'SHA256SUMS', 'build-plan.json', 'public-key.pem',
         'appfilter-1.apk', 'kmod-oaf-1.apk', 'luci-app-oaf-1.apk', 'luci-i18n-oaf-zh-cn-1.apk']


def release(draft=False, names=NAMES):
    return dict(id=42, tag_name='tag', draft=draft,
                assets=[dict(id=i, name=name) for i, name in enumerate(names)],
                upload_url='https://uploads.github.com/releases/42/assets{?name,label}')


class ReleaseTests(unittest.TestCase):
    def test_complete_requires_each_asset(self):
        self.assertTrue(check.complete_release(release()))
        for name in NAMES:
            with self.subTest(name=name):
                self.assertFalse(check.complete_release(release(names=[n for n in NAMES if n != name])))
        self.assertFalse(check.complete_release(release(draft=True)))

    def test_pagination_finds_draft(self):
        first = [dict(tag_name=f'other-{i}') for i in range(100)]
        draft = release(draft=True)
        with patch.object(check, 'github', side_effect=[first, [draft]]) as api:
            self.assertEqual(check.find_release('owner/repo', 'tag'), draft)
        self.assertIn('page=2', api.call_args.args[0])

    def test_duplicate_drafts_fail(self):
        with patch.object(check, 'github', return_value=[release(True), release(True)]):
            with self.assertRaisesRegex(RuntimeError, 'Multiple draft'):
                check.find_release('owner/repo', 'tag')

    def test_published_takes_priority(self):
        with patch.object(check, 'github', return_value=[release(True), release()]):
            self.assertFalse(check.needs_build_for_release(check.find_release('owner/repo', 'tag')))

    def test_missing_release_and_draft_need_build(self):
        self.assertTrue(check.needs_build_for_release(None))
        self.assertTrue(check.needs_build_for_release(release(True)))

    def test_incomplete_published_fails_before_output(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(check, 'discover', return_value={'release_tag': 'tag'}), \
                patch.object(check, 'find_release', return_value=release(names=[])), \
                patch.dict(os.environ, GITHUB_REPOSITORY='owner/repo', GITHUB_OUTPUT=f'{directory}/output'), \
                patch('sys.argv', ['check.py']):
            with self.assertRaisesRegex(RuntimeError, 'published release incomplete'):
                check.main()
            self.assertFalse(Path(directory, 'output').exists())

    def test_resume_draft_replaces_assets_without_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            old = os.getcwd()
            try:
                os.chdir(directory)
                Path('build-plan.json').write_text(json.dumps({'release_tag': 'tag'}))
                Path('artifacts').mkdir()
                for name in NAMES:
                    Path('artifacts', name).write_text('data')
                with patch.dict(os.environ, GITHUB_REPOSITORY='owner/repo'), \
                        patch.object(publish, 'find_release', return_value=release(True)), \
                        patch.object(publish, 'request') as request, \
                        patch.object(publish, 'github', return_value=release(True)), \
                        patch.object(publish, 'mutate', return_value={'html_url': 'url'}) as mutate:
                    publish.main()
                    self.assertEqual(mutate.call_count, 1)
                    self.assertEqual(mutate.call_args.kwargs['method'], 'PATCH')
                    self.assertEqual(sum(c.kwargs['method'] == 'DELETE' for c in request.call_args_list), len(NAMES))
            finally:
                os.chdir(old)

    def test_upload_failure_keeps_draft(self):
        with tempfile.TemporaryDirectory() as directory:
            old = os.getcwd()
            try:
                os.chdir(directory)
                Path('build-plan.json').write_text(json.dumps({'release_tag': 'tag'}))
                Path('artifacts').mkdir()
                for name in NAMES:
                    Path('artifacts', name).write_text('data')
                with patch.dict(os.environ, GITHUB_REPOSITORY='owner/repo'), \
                        patch.object(publish, 'find_release', return_value=release(True, [])), \
                        patch.object(publish, 'request', side_effect=TimeoutError), \
                        patch.object(publish, 'mutate') as mutate:
                    with self.assertRaises(TimeoutError):
                        publish.main()
                    mutate.assert_not_called()
            finally:
                os.chdir(old)


class RequestTests(unittest.TestCase):
    def test_transient_reads_retry_with_backoff(self):
        response = io.BytesIO(b'ok')
        errors = [urllib.error.HTTPError('url', 503, 'busy', {}, io.BytesIO()),
                  urllib.error.URLError('connection reset'), TimeoutError()]
        with patch.object(check.urllib.request, 'urlopen', side_effect=errors + [response]) as open_url, \
                patch.object(check.time, 'sleep') as sleep:
            self.assertEqual(check.request('https://example.com'), b'ok')
            self.assertEqual(open_url.call_count, 4)
            self.assertEqual(sleep.call_args_list, [call(1), call(2), call(4)])

    def test_retry_limit(self):
        with patch.object(check.urllib.request, 'urlopen', side_effect=TimeoutError) as open_url, \
                patch.object(check.time, 'sleep'):
            with self.assertRaises(TimeoutError):
                check.request('https://example.com')
            self.assertEqual(open_url.call_count, 4)

    def test_404_and_mutations_are_not_retried(self):
        for method, code in [('GET', 404), ('POST', 503), ('PATCH', 503), ('DELETE', 503)]:
            with self.subTest(method=method), \
                    patch.object(check.urllib.request, 'urlopen', side_effect=urllib.error.HTTPError('url', code, '', {}, None)) as open_url, \
                    patch.object(check.time, 'sleep') as sleep:
                with self.assertRaises(urllib.error.HTTPError):
                    check.request('https://example.com', method=method)
                self.assertEqual(open_url.call_count, 1)
                sleep.assert_not_called()


class FeedTests(unittest.TestCase):
    def test_comments_allowed_but_base_replacement_rejected(self):
        spec = importlib.util.spec_from_file_location('feeds', Path(__file__).resolve().parents[1] / 'configure-feeds.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            sdk = Path(directory)
            config = sdk / 'feeds.conf.default'
            original = 'src-git base https://example.com/base^123\n'
            config.write_text(original)
            plan = sdk / 'plan.json'
            plan.write_text(json.dumps({'feeds': '  # base is pinned\n\nsrc-git packages https://example.com/packages^456\n'}))
            module.configure(sdk, plan)
            self.assertIn(original.strip(), config.read_text())
            self.assertEqual((sdk / 'feeds.conf.sdk-original').read_text(), original)
            plan.write_text(json.dumps({'feeds': 'src-git base https://example.com/other^789'}))
            with self.assertRaisesRegex(RuntimeError, 'must not replace'):
                module.configure(sdk, plan)


if __name__ == '__main__':
    unittest.main()

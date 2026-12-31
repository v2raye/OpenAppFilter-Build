import base64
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
         'appfilter-1.apk', 'kmod-oaf-1.apk', 'luci-app-oaf-1.apk', 'luci-i18n-oaf-zh-cn-1.apk',
         '001-client-traffic-accounting.patch']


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
                    self.assertEqual(mutate.call_args.args[1], {
                        'draft': False, 'prerelease': False, 'make_latest': 'true'
                    })
                    self.assertEqual(sum(c.kwargs['method'] == 'DELETE' for c in request.call_args_list), len(NAMES))
            finally:
                os.chdir(old)

    def test_master_publishes_as_prerelease_without_make_latest(self):
        with tempfile.TemporaryDirectory() as directory:
            old = os.getcwd()
            try:
                os.chdir(directory)
                plan = {
                    'firmware': '25.12.2', 'oaf_tag': 'v7.0.3-master-282ea05',
                    'oaf_source': 'master', 'oaf_commit': '2' * 40,
                    'kernel_package': '6.12.103~abc-r1', 'sdk_sha256': 'a' * 64,
                    'prerelease': True, 'release_tag': 'tag-master',
                }
                Path('build-plan.json').write_text(json.dumps(plan))
                Path('artifacts').mkdir()
                for name in NAMES:
                    Path('artifacts', name).write_text('data')
                draft = release(True, [])
                with patch.dict(os.environ, GITHUB_REPOSITORY='owner/repo', GITHUB_SHA='f' * 40), \
                        patch.object(publish, 'find_release', return_value=None), \
                        patch.object(publish, 'request'), \
                        patch.object(publish, 'github', return_value=release(True)), \
                        patch.object(publish, 'mutate', side_effect=[draft, {'html_url': 'url'}]) as mutate:
                    publish.main()
                    self.assertEqual(mutate.call_count, 2)
                    create_payload = mutate.call_args_list[0].args[1]
                    patch_payload = mutate.call_args_list[1].args[1]
                    self.assertTrue(create_payload['draft'])
                    self.assertTrue(create_payload['prerelease'])
                    self.assertIn('(master)', create_payload['body'])
                    self.assertEqual(patch_payload, {
                        'draft': False, 'prerelease': True, 'make_latest': 'false'
                    })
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


class OafSourceTests(unittest.TestCase):
    def test_discover_oaf_release(self):
        sha = '0' * 40
        with patch.object(check, 'github', side_effect=[
            {'tag_name': 'v7.0.2', 'prerelease': False, 'draft': False},
            {'sha': sha},
        ]) as api:
            result = check.discover_oaf('release')
        self.assertEqual(result, {
            'oaf_source': 'release',
            'oaf_tag': 'v7.0.2',
            'oaf_version': '7.0.2',
            'oaf_commit': sha,
            'prerelease': False,
        })
        self.assertEqual(api.call_args_list[0].args[0], '/repos/destan19/OpenAppFilter/releases/latest')

    def test_discover_oaf_master(self):
        sha = '282ea051b1' + '0' * 30
        encoded = base64.b64encode(b'7.0.3\n').decode('ascii')
        with patch.object(check, 'github', side_effect=[
            {'sha': sha},
            {'encoding': 'base64', 'content': encoded},
        ]) as api:
            result = check.discover_oaf('master')
        self.assertEqual(result, {
            'oaf_source': 'master',
            'oaf_tag': 'v7.0.3-master-282ea05',
            'oaf_version': '7.0.3-master-282ea05',
            'oaf_commit': sha,
            'prerelease': True,
        })
        self.assertEqual(api.call_args_list[0].args[0], '/repos/destan19/OpenAppFilter/commits/master')
        self.assertIn(f'ref={sha}', api.call_args_list[1].args[0])

    def test_discover_oaf_rejects_invalid_source_and_version(self):
        with self.assertRaisesRegex(RuntimeError, 'Unsupported OAF source'):
            check.discover_oaf('dev')
        sha = 'a' * 40
        bad = base64.b64encode(b'not-a-version').decode('ascii')
        with patch.object(check, 'github', side_effect=[{'sha': sha}, {'encoding': 'base64', 'content': bad}]):
            with self.assertRaisesRegex(RuntimeError, 'Unsupported OAF version in master'):
                check.discover_oaf('master')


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

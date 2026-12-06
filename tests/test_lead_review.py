"""Regression checks for quiet releases and surfaced but omitted leads."""
import io
import json
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_twitter import aim


class LeadReviewTests(unittest.TestCase):
    now = datetime(2026, 12, 6, 7, tzinfo=aim.PARIS)
    primary = 'https://github.com/google-deepmind/formal-papers'
    digest = dict(status='no_news', summary='No items selected.', coverage=['Web searched.'], items=[])

    def write_search_log(self, path):
        path.write_text(json.dumps({'type': 'item.completed', 'item': {
            'type': 'web_search', 'results': [{
                'url': 'https://gist.github.com/example/todays-news',
                'title': 'Daily news',
                'snippet': 'Google DeepMind publicó en GitHub Formal Papers, una colección de formalizaciones.',
            }, {
                'url': 'https://example.org/weather', 'snippet': 'A new weather report',
            }],
        }}) + '\n')

    def test_quiet_repository_and_tagged_release_from_github(self):
        repo = {'created_at': '2026-12-06T04:30:00Z', 'fork': False,
                'full_name': 'google-deepmind/formal-papers', 'html_url': self.primary,
                'description': 'Lean 4 formalizations'}
        release = {'created_at': '2026-12-06T05:30:00Z', 'type': 'ReleaseEvent',
                   'repo': {'name': repo['full_name']}, 'payload': {'action': 'published', 'release': {
                       'html_url': self.primary + '/releases/tag/v1', 'tag_name': 'v1',
                   }}}
        pages = [io.BytesIO(aim.dumps(page).encode()) for page in ([repo], [release])]
        for page in pages:
            page.headers = {}
        with patch.object(aim, 'read_sources', return_value=['Google DeepMind — X : @GoogleDeepMind']), \
             patch.object(aim, 'urlopen', side_effect=pages) as fetch:
            leads, gaps = aim.collect_github(Path('/unused'), self.now - timedelta(days=1), self.now)
        self.assertEqual([lead['url'] for lead in leads], [self.primary, release['payload']['release']['html_url']])
        self.assertEqual(gaps, [])
        self.assertIn('/orgs/google-deepmind/repos?', fetch.call_args_list[0].args[0].full_url)
        self.assertIn('/orgs/google-deepmind/events?', fetch.call_args_list[1].args[0].full_url)

    def test_omitted_search_result_reviewed_against_primary_repository(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            events = work / 'events.jsonl'
            self.write_search_log(events)
            leads = aim.web_research_leads(events, self.now)
            self.assertEqual(len(leads), 1)
            self.assertIn('Formal Papers', leads[0]['text'])
            revised = aim.demo_digest()
            revised['items'] = revised['items'][:1]
            revised['items'][0]['title'] = 'Google DeepMind releases Formal Papers'
            revised['items'][0]['sources'] = [{'label': 'Primary repository', 'url': self.primary}]
            response = {'digest': revised, 'reviews': [{
                'id': 'lead-1', 'decision': 'included', 'reason': 'Verified repository.',
                'primary_url': self.primary,
            }]}
            with patch.object(aim, 'run_codex', return_value=response) as codex:
                digest, pending, reviewed = aim.review_leads(
                    work, {}, 'Find relevant research.', self.digest, leads, [], self.now, work, work / 'review')
            self.assertIn('primary repository', codex.call_args.args[2])
            self.assertEqual(digest, revised)
            self.assertEqual(pending, [])
            self.assertEqual(reviewed[0]['primary_url'], self.primary)

    def test_official_math_announcements_are_flagged_beyond_formalization(self):
        official = 'https://www.deepseek.com/en/news/example'
        results = [
            {'url': official, 'title': 'A new result in number theory'},
            {'url': 'https://deepseek.com.example.org/en/news/example', 'title': 'A new result in number theory'},
            {'url': 'https://openai.com/index/new-app/', 'title': 'A new desktop app'},
        ]
        with tempfile.TemporaryDirectory() as directory:
            events = Path(directory) / 'events.jsonl'
            events.write_text(json.dumps({'type': 'item.completed', 'item': {
                'type': 'web_search', 'results': results,
            }}) + '\n')
            leads = aim.web_research_leads(events, self.now)
        self.assertEqual([lead['url'] for lead in leads], [official])

    def test_chinese_language_announcements_from_added_research_channels(self):
        results = [
            {'url': 'https://qwen.ai/blog?id=example', 'title': '发布新的数论证明结果'},
            {'url': 'https://www.yaumathai.cn/cn/news/example', 'title': '研究团队公布数学猜想的新进展'},
            {'url': 'https://qwen.ai/blog?id=new-app', 'title': '发布桌面应用'},
        ]
        with tempfile.TemporaryDirectory() as directory:
            events = Path(directory) / 'events.jsonl'
            events.write_text(json.dumps({'type': 'item.completed', 'item': {
                'type': 'web_search', 'results': results,
            }}, ensure_ascii=False) + '\n')
            leads = aim.web_research_leads(events, self.now)
        self.assertEqual([lead['url'] for lead in leads], [result['url'] for result in results[:2]])
        self.assertTrue(aim.official_research_channel('https://x.com/MistralAI/status/12345'))

    def test_direct_lab_post_about_a_conjecture_is_a_priority_lead(self):
        url = 'https://x.com/anthropicai/status/12345'
        feeds = [{'posts': [{'url': url, 'text': 'A counterexample to a longstanding conjecture.'},
                            {'url': 'https://x.com/anthropicai/status/67890', 'text': 'A new billing page.'}]}]
        self.assertEqual([lead['url'] for lead in aim.official_x_leads(feeds, self.now)], [url])

    def test_missing_review_and_uncited_inclusion_remain_pending(self):
        lead = {'url': self.primary, 'text': 'New repository for Lean formalization.',
                'observed_at': self.now.isoformat(), 'origin': 'github'}
        claim = {'id': 'lead-1', 'decision': 'included', 'primary_url': self.primary, 'reason': 'Verified.'}
        for reviews in ([], [claim]):
            with self.subTest(reviews=reviews), patch.object(aim, 'run_codex', return_value={
                    'digest': self.digest, 'reviews': reviews}):
                work = Path('/unused')
                digest, pending, decided = aim.review_leads(
                    work, {}, 'Find relevant research.', self.digest, [lead], [], self.now, work, work / 'review')
                self.assertEqual(digest['status'], 'partial')
                self.assertEqual(pending, [lead])
                self.assertEqual(decided, [])
                self.assertIn('Pending research lead: ' + self.primary, digest['coverage'])

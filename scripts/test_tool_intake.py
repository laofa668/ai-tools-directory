import argparse
import hashlib
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import tool_intake as intake


NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
BODY = '''### Tool name
Example AI
### Official website
https://example.com/
### Category
Image & design
### What can users do with it?
Converts product photographs into editable watercolor illustrations.
### Source for the description
https://example.com/
### Your relationship to this tool
Owner or employee
'''
PAGE = 'Example AI converts product photographs into editable watercolor illustrations.'


class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.issue = {'number': 20, 'user': {'login': 'alice'}, 'body': BODY}
        self.user = {'created_at': '2020-01-01T00:00:00Z'}
        self.policy = json.loads((intake.ROOT / '.github/directory/policy.json').read_text())
        self.readme = '# Directory\n\n### Image & design\n\n| Tool | What it does |\n| --- | --- |\n\n## End\n'

    def assess(self, receipts=None, page=PAGE):
        return intake.assess(self.issue, self.readme, receipts or [], self.policy,
                             self.user, NOW, fetch=lambda url: page)

    def test_valid_self_submission(self):
        item = self.assess()
        updated = intake.insert(self.readme, item)
        self.assertIn('| [Example AI](https://example.com/) |', updated)
        self.assertLess(updated.index('[Example AI]'), updated.index('## End'))
        self.assertEqual(item['relationship'], 'Owner or employee')

    def test_duplicate_language_pages_and_subdomains(self):
        self.readme += '| [Example](https://www.example.com/ko/foo) | Existing product. |\n'
        with self.assertRaisesRegex(ValueError, 'already listed'):
            self.assess()

    def test_registered_and_private_domains(self):
        self.assertEqual(intake.domain('https://a.example.co.uk/'), 'example.co.uk')
        self.assertNotEqual(intake.domain('https://alice.github.io'), intake.domain('https://bob.github.io'))

    def test_url_rejections(self):
        for url in ['http://example.com', 'https://127.0.0.1', 'https://localhost',
                    'https://user:pass@example.com', 'https://example.com:8443/',
                    'https://example.com/?ref=123', 'https://example.com/?utm_source=x',
                    'https://example.com/evil) | injected', 'https://example.com/\n']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                intake.clean_url(url)

    def test_pinned_connection_rejects_private_and_mixed_answers(self):
        for addresses in [[('AF_INET', 1, 6, '', ('127.0.0.1', 443))],
                          [('AF_INET', 1, 6, '', ('8.8.8.8', 443)),
                           ('AF_INET', 1, 6, '', ('10.0.0.1', 443))]]:
            with patch('socket.getaddrinfo', return_value=addresses), patch('socket.create_connection') as connect:
                with self.assertRaises(ValueError):
                    intake.PinnedHTTPS('example.com').connect()
                connect.assert_not_called()

    def test_new_account_and_paid_promotion_need_review(self):
        self.user['created_at'] = '2026-11-30T00:00:00Z'
        with self.assertRaisesRegex(ValueError, 'too new'):
            self.assess()
        self.user['created_at'] = '2020-01-01T00:00:00Z'
        self.issue['body'] = BODY.replace('Owner or employee', 'Affiliate or paid promoter')
        with self.assertRaisesRegex(ValueError, 'Paid promotion'):
            self.assess()

    def test_promotional_and_injected_descriptions_need_review(self):
        for description in ['The best product photograph converter with unlimited discounts.',
                            'Converts product photographs <script>alert(1)</script>.',
                            'Converts product photographs | [Injected](https://evil.com).',
                            'Converts product photographs. Buy now for a limited time!']:
            self.issue['body'] = BODY.replace('Converts product photographs into editable watercolor illustrations.', description)
            with self.subTest(description=description), self.assertRaises(ValueError):
                self.assess()

    def test_unsupported_claim_needs_review(self):
        with self.assertRaisesRegex(ValueError, 'does not sufficiently support'):
            self.assess(page='Example AI welcome to our product homepage.')

    def test_rolling_and_daily_limits(self):
        receipt = {'issue': 99, 'author': 'alice', 'accepted_at': '2026-11-30T23:00:00Z'}
        with self.assertRaisesRegex(ValueError, 'account limit'):
            self.assess([receipt])
        today = [{'issue': i, 'author': f'user{i}', 'accepted_at': NOW.isoformat()} for i in range(3)]
        with self.assertRaisesRegex(ValueError, 'Daily directory limit'):
            self.assess(today)

    def test_blocked_domain_and_user(self):
        self.policy['blocked_domains'] = ['example.com']
        with self.assertRaisesRegex(ValueError, 'blocked'):
            self.assess()
        self.policy['blocked_domains'] = []
        self.policy['blocked_users'] = ['alice']
        with self.assertRaisesRegex(ValueError, 'review-only'):
            self.assess()

    def test_duplicate_fields_and_nonstandard_format(self):
        for body in ['**Tool:** Example', BODY + '\n### Tool name\nDifferent name']:
            with self.subTest(body=body), self.assertRaises(ValueError):
                intake.parse(body)

    def test_source_must_be_same_domain(self):
        self.issue['body'] = BODY.replace('### Source for the description\nhttps://example.com/',
                                        '### Source for the description\nhttps://other.com/')
        with self.assertRaisesRegex(ValueError, 'official product domain'):
            self.assess()

    def test_html_scripts_cannot_support_claims(self):
        parser = intake.Text()
        parser.feed('<script>' + PAGE + '</script><style>product</style><p>Welcome</p>')
        self.assertEqual(' '.join(parser.parts), 'Welcome')

    def test_numeric_claims_require_review(self):
        self.issue['body'] = BODY.replace('editable watercolor illustrations', 'illustrations in 100 languages')
        with self.assertRaisesRegex(ValueError, 'Promotional wording'):
            self.assess()

    def test_dry_run_never_writes_repository_or_calls_git(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.github/directory').mkdir(parents=True)
            policy = root / '.github/directory/policy.json'
            policy.write_text(json.dumps(self.policy))
            receipts = root / '.github/directory/receipts.json'
            receipts.write_text('[]')
            readme = root / 'README.md'
            readme.write_text(self.readme)
            fixture = root / 'issues.json'
            fixture.write_text(json.dumps([self.issue]))
            report = root / 'report.json'
            args = argparse.Namespace(repo='owner/repo', base='main', issue=None,
                                      fixtures=str(fixture), report=str(report), apply=False)
            with patch.object(intake, 'ROOT', root), patch.object(intake, 'api', return_value=self.user) as api, \
                 patch.object(intake, 'assess', return_value=self.assess()), \
                 patch('subprocess.run') as git:
                intake.run(args)
                api.assert_called_once_with('users/alice')
                git.assert_not_called()
            self.assertEqual(readme.read_text(), self.readme)
            self.assertEqual(receipts.read_text(), '[]')
            self.assertEqual(json.loads(report.read_text())[0]['status'], 'eligible_preview')

    def test_disabled_policy_blocks_apply_before_api_calls(self):
        args = argparse.Namespace(repo='owner/repo', apply=True)
        with patch.object(intake, 'api') as api:
            # The shipped policy must be disabled for rollout until preview has been reviewed.
            policy = dict(self.policy, enabled=False)
            original = Path.read_text
            def read(path, *args, **kwargs):
                return json.dumps(policy) if path.name == 'policy.json' else original(path, *args, **kwargs)
            with patch.object(Path, 'read_text', read), self.assertRaisesRegex(ValueError, 'disabled'):
                intake.run(args)
            api.assert_not_called()

    def test_changed_issue_cannot_merge(self):
        item = self.assess()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.github/directory').mkdir(parents=True)
            (root / '.github/directory/policy.json').write_text(json.dumps(dict(self.policy, enabled=True)))
            (root / '.github/directory/receipts.json').write_text('[]')
            (root / 'README.md').write_text(self.readme)
            fixture = root / 'issues.json'
            issue = dict(self.issue, updated_at='2026-11-30T00:00:00Z')
            fixture.write_text(json.dumps([issue]))
            args = argparse.Namespace(repo='owner/repo', base='main', issue=None,
                                      fixtures=str(fixture), report=str(root / 'report.json'), apply=True)
            calls = []
            def api(path, method='GET', data=None):
                calls.append((path, method))
                if path.startswith('users/'):
                    return self.user
                if '/pulls?' in path:
                    return []
                if path.endswith('/pulls'):
                    return {'number': 7, 'html_url': 'https://github.com/owner/repo/pull/7'}
                if '/issues/' in path:
                    return dict(issue, state='open', body=BODY + 'changed', updated_at='2026-12-01T00:00:00Z')
                self.fail('Unexpected API write: ' + path)
            with patch.object(intake, 'ROOT', root), patch.object(intake, 'api', side_effect=api), \
                 patch.object(intake, 'assess', return_value=item), patch('subprocess.run'), \
                 patch('subprocess.check_output', return_value='sha\n'), \
                 self.assertRaisesRegex(ValueError, 'Issue changed'):
                intake.run(args)
            self.assertFalse(any('/merge' in path for path, method in calls))

    def approval_event(self):
        issue = dict(self.issue, updated_at='2026-12-01T00:00:00Z', labels=[{'name': 'approved'}])
        event = {'action': 'labeled', 'label': {'name': 'approved'},
                 'repository': {'full_name': 'owner/repo'}, 'issue': issue,
                 'sender': {'login': 'maintainer'}}
        return event, issue

    def test_only_writer_can_approve(self):
        event, issue = self.approval_event()
        for permission in ['read', 'triage', 'none']:
            with self.subTest(permission=permission), self.assertRaisesRegex(ValueError, 'Only maintainers'):
                intake.approval_fields(event, issue, 'owner/repo', {},
                                       check_permission=lambda path: {'permission': permission})
        fields, receipt = intake.approval_fields(event, issue, 'owner/repo', {},
                                                check_permission=lambda path: {'permission': 'write'})
        self.assertEqual(receipt['approved_by'], 'maintainer')
        self.assertEqual(fields['Tool name'], 'Example AI')

    def test_approval_cannot_be_replayed_on_changed_issue_or_other_repo(self):
        event, issue = self.approval_event()
        for changed in [dict(issue, body=BODY + 'changed'), dict(issue, labels=[])]:
            with self.assertRaisesRegex(ValueError, 'changed after approval'):
                intake.approval_fields(event, changed, 'owner/repo', {})
        # Comments or cross-references may update the timestamp without changing approved content.
        intake.approval_fields(event, dict(issue, updated_at='2026-12-02T00:00:00Z'),
                               'owner/repo', {}, check_permission=lambda path: {'permission': 'write'})
        with self.assertRaisesRegex(ValueError, 'matching approved-label event'):
            intake.approval_fields(event, issue, 'someone/else', {})

    def test_curated_description_is_bound_to_original_body(self):
        event, issue = self.approval_event()
        fields = intake.parse(BODY)
        fields['Tool name'] = 'Corrected name'
        curated = {'20': {'issue_body_sha256': hashlib.sha256(BODY.encode()).hexdigest(), 'fields': fields}}
        accepted, receipt = intake.approval_fields(event, issue, 'owner/repo', curated,
                                                  check_permission=lambda path: {'permission': 'admin'})
        self.assertEqual(accepted['Tool name'], 'Corrected name')
        curated['20']['issue_body_sha256'] = 'outdated'
        with self.assertRaisesRegex(ValueError, 'stale'):
            intake.approval_fields(event, issue, 'owner/repo', curated,
                                   check_permission=lambda path: {'permission': 'admin'})

    def test_manual_approval_overrides_age_and_heuristic_not_hard_checks(self):
        fields = intake.parse(BODY)
        fields['Your relationship to this tool'] = 'Affiliate or paid promoter; disclosed'
        approved = (fields, {'approved_by': 'maintainer'})
        self.user = {}
        def assess():
            return intake.assess(self.issue, self.readme, [], self.policy, self.user,
                                 NOW, approved=approved, fetch=lambda url: self.fail('No heuristic fetch'))
        with patch.object(intake, 'public_addresses'):
            self.assertEqual(assess()['approved_by'], 'maintainer')
            self.policy['blocked_domains'] = ['example.com']
            with self.assertRaisesRegex(ValueError, 'blocked'):
                assess()
            self.policy['blocked_domains'] = []
            fields['Official website'] = 'https://example.com/?ref=code'
            with self.assertRaisesRegex(ValueError, 'tracking'):
                assess()
            fields['Official website'] = 'https://example.com/'
            self.policy['daily_limit'] = 0
            with self.assertRaisesRegex(ValueError, 'Daily directory limit'):
                assess()

    def test_manual_approval_keeps_account_frequency_and_public_ip_checks(self):
        approved = (intake.parse(BODY), {'approved_by': 'maintainer'})
        recent = [{'issue': 99, 'author': 'alice', 'accepted_at': NOW.isoformat()}]
        with self.assertRaisesRegex(ValueError, 'account limit'):
            intake.assess(self.issue, self.readme, recent, self.policy, {}, NOW, approved=approved)
        with patch.object(intake, 'public_addresses', side_effect=ValueError('Private destination')):
            with self.assertRaisesRegex(ValueError, 'Private destination'):
                intake.assess(self.issue, self.readme, [], self.policy, {}, NOW, approved=approved)

    def test_queue_recovers_approval_without_original_workflow(self):
        event, issue = self.approval_event()
        history = [{'event': 'labeled', 'label': {'name': 'approved'},
                    'actor': {'login': 'maintainer'}, 'created_at': '2026-12-01T00:00:00Z'}]
        with patch.object(intake, 'api', return_value={'permission': 'write'}):
            fields, receipt = intake.queued_approval(issue, 'owner/repo', {}, history=history,
                                                     last_edit='2026-11-01T00:00:00Z')
        self.assertEqual(fields['Tool name'], 'Example AI')
        self.assertEqual(receipt['approval_source'], 'label-history')
        self.assertEqual(receipt['approved_by'], 'maintainer')

    def test_queue_rejects_revoked_or_missing_approval(self):
        event, issue = self.approval_event()
        revoked = [{'event': 'unlabeled', 'label': {'name': 'approved'}}]
        for history in [[], revoked]:
            with self.assertRaisesRegex(ValueError, 'No active'):
                intake.queued_approval(issue, 'owner/repo', {}, history=history, last_edit='')

    def test_queue_rejects_body_edited_after_approval(self):
        event, issue = self.approval_event()
        history = [{'event': 'labeled', 'label': {'name': 'approved'},
                    'actor': {'login': 'maintainer'}, 'created_at': '2026-12-01T00:00:00Z'}]
        with self.assertRaisesRegex(ValueError, 'edited at or after'):
            intake.queued_approval(issue, 'owner/repo', {}, history=history,
                                   last_edit='2026-12-01T00:00:01Z')
        with patch.object(intake, 'api', return_value={'permission': 'read'}):
            with self.assertRaisesRegex(ValueError, 'Only maintainers'):
                intake.queued_approval(issue, 'owner/repo', {}, history=history, last_edit='')

    def test_queue_curated_copy_still_requires_original_hash(self):
        event, issue = self.approval_event()
        history = [{'event': 'labeled', 'label': {'name': 'approved'},
                    'actor': {'login': 'maintainer'}, 'created_at': '2026-12-01T00:00:00Z'}]
        reviewed = {'20': {'issue_body_sha256': 'stale', 'fields': intake.parse(BODY)}}
        with patch.object(intake, 'api', return_value={'permission': 'admin'}):
            with self.assertRaisesRegex(ValueError, 'stale'):
                intake.queued_approval(issue, 'owner/repo', reviewed, history=history)

    def test_close_requires_an_existing_listing_and_is_repeatable(self):
        item = self.assess()
        readme = intake.insert(self.readme, item)
        with patch.object(intake, 'api') as api:
            with self.assertRaisesRegex(ValueError, 'listing is absent'):
                intake.close_listed_issue('owner/repo', self.issue, self.readme, item)
            api.assert_not_called()
            intake.close_listed_issue('owner/repo', self.issue, readme, item)
            api.assert_called_once_with('repos/owner/repo/issues/20', 'PATCH',
                                        {'state': 'closed', 'state_reason': 'completed'})
            api.reset_mock()
            intake.close_listed_issue('owner/repo', dict(self.issue, state='closed'), readme, item)
            api.assert_not_called()


if __name__ == '__main__':
    unittest.main()

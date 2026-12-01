"""Conservative, deterministic Issue-to-directory intake. Preview is the default."""

import argparse
import hashlib
from datetime import datetime, timezone, timedelta
import html
from html.parser import HTMLParser
import http.client
import ipaddress
import json
from pathlib import Path
import re
import socket
import ssl
import subprocess
from urllib.parse import urlsplit, urljoin, urlunsplit

import tldextract

ROOT = Path(__file__).resolve().parents[1]
EXTRACT = tldextract.TLDExtract(suffix_list_urls=(), include_psl_private_domains=True)
CATEGORIES = [
    'Video creation', 'Audio & voice', 'Image & design', '3D & game creation',
    'Writing & research', 'AI chat & interactive stories',
    'AI agents & workflows', 'Productivity & education', 'Marketing & social',
]
FIELDS = ['Tool name', 'Official website', 'Category',
          'What can users do with it?', 'Source for the description',
          'Your relationship to this tool']
ADVERTISING = re.compile(
    r'\b(best|leading|ultimate|revolutionary|guaranteed|unlimited|discount|coupon|'
    r'promo|sale|cheapest|free trial|sign up|buy now|limited time|number one)\b|'
    r'#\s*1|\d+\s*\+|%|最好|第一|优惠|折扣|限时', re.I)
TRACKING = re.compile(r'^(utm_.+|ref|referral|affiliate|aff|aff_id|coupon|promo|via|tag)$', re.I)


def gh(*args, data=None):
    result = subprocess.run(['gh', *args], input=json.dumps(data) if data is not None else None,
                            text=True, capture_output=True, check=True)
    return json.loads(result.stdout) if result.stdout.strip() else None


def api(path, method='GET', data=None):
    args = ['api', path, '--method', method]
    if data is not None:
        args += ['--input', '-']
    return gh(*args, data=data)


def pages(path):
    result = []
    for page in range(1, 101):
        batch = api(f'{path}{"&" if "?" in path else "?"}per_page=100&page={page}')
        result.extend(batch)
        if len(batch) < 100:
            return result
    raise ValueError('Pagination limit reached; use manual review')


def parse(body):
    sections = re.split(r'^###\s+(.+?)\s*$', body or '', flags=re.M)
    result = {}
    for index in range(1, len(sections), 2):
        key = sections[index]
        if key in result:
            raise ValueError('Repeated form field')
        result[key] = sections[index + 1].strip()
    if any(not result.get(key) or result[key] == '_No response_' for key in FIELDS):
        raise ValueError('Incomplete or nonstandard form; manual review required')
    return result


def domain(url):
    host = urlsplit(url).hostname or ''
    extracted = EXTRACT(host)
    if not extracted.suffix or not extracted.top_domain_under_public_suffix:
        raise ValueError('A public registered domain is required')
    return extracted.top_domain_under_public_suffix.lower()


def clean_url(url):
    if len(url) > 2048 or re.search(r'[\s<>\\\[\](){}\x00-\x1f]', url):
        raise ValueError('Invalid URL characters')
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('Only direct HTTPS product URLs are accepted')
    if parsed.port not in (None, 443):
        raise ValueError('Nonstandard ports require review')
    if any(TRACKING.match(key.split('=')[0]) for key in parsed.query.split('&')):
        raise ValueError('Affiliate or tracking URL requires a clean official URL')
    # Arbitrary query parameters can also carry referral codes; do not auto-accept them.
    if parsed.query:
        raise ValueError('URLs with query parameters require manual review')
    domain(url)
    return urlunsplit(('https', parsed.hostname.encode('idna').decode(), parsed.path or '/', '', ''))


class Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def public_addresses(host):
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError('Private, local or reserved destination blocked')
    return addresses


class PinnedHTTPS(http.client.HTTPSConnection):
    """Resolve once, reject all nonpublic answers, connect to the checked IP."""
    def connect(self):
        addresses = public_addresses(self.host)
        sock = socket.create_connection((addresses[0][4][0], 443), timeout=8)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except Exception:
            sock.close()
            raise


def website_text(url):
    original_domain = domain(url)
    for _ in range(4):
        url = clean_url(url)
        if domain(url) != original_domain:
            raise ValueError('Cross-domain redirect requires review')
        parsed = urlsplit(url)
        conn = PinnedHTTPS(parsed.hostname, timeout=8, context=ssl.create_default_context())
        try:
            conn.request('GET', parsed.path or '/', headers={
                'User-Agent': 'AI-Tools-Directory/1.0 (submission verification)',
                'Accept': 'text/html', 'Accept-Encoding': 'identity'})
            response = conn.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                url = urljoin(url, response.getheader('Location', ''))
                continue
            if response.status != 200:
                raise ValueError(f'Website returned HTTP {response.status}; manual review required')
            if 'text/html' not in response.getheader('Content-Type', '').lower():
                raise ValueError('Official website must return HTML')
            content = response.read(512_001)
            if len(content) > 512_000:
                raise ValueError('Page too large for automatic verification')
            parser = Text()
            parser.feed(content.decode('utf-8', errors='replace'))
            return html.unescape(' '.join(parser.parts)).lower()
        finally:
            conn.close()
    raise ValueError('Too many redirects')


def date(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def approval_fields(event, issue, repo, reviewed, check_permission=api):
    """Approval is bound to a trusted label event, not a user-editable label name."""
    if (event.get('action') != 'labeled' or event.get('label', {}).get('name') != 'approved'
            or event.get('repository', {}).get('full_name') != repo
            or event.get('issue', {}).get('number') != issue['number']):
        raise ValueError('Not a matching approved-label event')
    snapshot = event['issue']
    if (snapshot.get('body') != issue.get('body')
            or 'approved' not in [label['name'] for label in issue.get('labels', [])]):
        raise ValueError('Issue changed after approval; review and reapply the label')
    actor = event.get('sender', {}).get('login', '')
    if not re.fullmatch(r'[A-Za-z0-9-]{1,39}', actor):
        raise ValueError('Invalid approval actor')
    permission = check_permission(f'repos/{repo}/collaborators/{actor}/permission')
    if permission.get('permission') not in ('admin', 'maintain', 'write'):
        raise ValueError('Only maintainers with write access can approve listings')
    curated = reviewed.get(str(issue['number']))
    digest = hashlib.sha256((issue.get('body') or '').encode()).hexdigest()
    if curated:
        if curated['issue_body_sha256'] != digest:
            raise ValueError('Reviewed description is stale; update its review before approval')
        fields = curated['fields']
    else:
        fields = parse(issue.get('body', ''))
    return fields, {'approved_by': actor, 'approval_body_sha256': digest,
                    'approval_updated_at': issue.get('updated_at')}


def queued_approval(issue, repo, reviewed, history=None, last_edit=None):
    """Recover authorization from durable GitHub events, not workflow queue slots."""
    history = pages(f'repos/{repo}/issues/{issue["number"]}/events') if history is None else history
    relevant = [event for event in history if event.get('event') in ('labeled', 'unlabeled')
                and event.get('label', {}).get('name') == 'approved']
    if not relevant or relevant[-1]['event'] != 'labeled':
        raise ValueError('No active maintainer approval in label history')
    label = relevant[-1]
    if str(issue['number']) not in reviewed:
        # REST's updated_at includes comments and references. Use the actual body-edit
        # timestamp to ensure a submitter has not replaced an approved form.
        if last_edit is None:
            owner, name = repo.split('/')
            result = api('graphql', 'POST', {
                'query': 'query($owner:String!,$name:String!,$number:Int!){repository(owner:$owner,name:$name){issue(number:$number){lastEditedAt}}}',
                'variables': {'owner': owner, 'name': name, 'number': issue['number']}})
            last_edit = result['data']['repository']['issue']['lastEditedAt'] or ''
        if last_edit and date(last_edit) >= date(label['created_at']):
            raise ValueError('Issue was edited at or after approval; review and reapply approved')
    event = {'action': 'labeled', 'label': {'name': 'approved'},
             'repository': {'full_name': repo}, 'issue': issue, 'sender': label['actor']}
    fields, receipt = approval_fields(event, issue, repo, reviewed, check_permission=api)
    return fields, {**receipt, 'approval_label_at': label['created_at'], 'approval_source': 'label-history'}


def assess(issue, readme, receipts, policy, user, now, fetch=website_text, approved=None):
    number = issue['number']
    login = issue['user']['login']
    if any(item['issue'] == number for item in receipts):
        raise ValueError('Already processed')
    if issue.get('pull_request') or issue.get('state', 'open') != 'open':
        raise ValueError('Not an open recommendation Issue')
    fields = approved[0] if approved else parse(issue.get('body', ''))
    name = fields['Tool name']
    description = fields['What can users do with it?']
    if login in policy['blocked_users']:
        raise ValueError('Submitter is on the review-only list')
    url = clean_url(fields['Official website'])
    source = clean_url(fields['Source for the description'])
    host = domain(url)
    if host in policy['blocked_domains']:
        raise ValueError('Domain is blocked')
    if domain(source) != host:
        raise ValueError('Description source must be on the official product domain')
    for existing in re.findall(r'^\| \[[^\]]+\]\((https://[^)]+)\)', readme, re.M):
        if domain(existing) == host:
            raise ValueError('Domain already listed (including language pages and subpaths)')
    if fields['Category'] not in CATEGORIES:
        raise ValueError('Unknown category requires manual review')
    if not approved and fields['Your relationship to this tool'] not in ('Owner or employee', 'User', 'No relationship'):
        raise ValueError('Paid promotion or unrecognized disclosure requires manual review')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 .&+\-]{1,79}', name):
        raise ValueError('Product name requires manual editing')
    if not 35 <= len(description) <= 200 or not re.fullmatch(r'[A-Za-z0-9 ,.!?\-\'’():;&+]+', description):
        raise ValueError('Use a short plain-English description; other languages need review')
    if ADVERTISING.search(description) or ADVERTISING.search(name) or re.search(r'\d', description):
        raise ValueError('Promotional wording or unsupported numbers require editing')
    if len(re.findall(r'[.!?](?:\s|$)', description)) > 1:
        raise ValueError('Use one factual sentence')
    if not approved and (not user.get('created_at') or now - date(user['created_at']) < timedelta(days=policy['minimum_account_days'])):
        raise ValueError('Account is too new for automatic inclusion')
    recent = [r for r in receipts if r['author'] == login and
              now - date(r['accepted_at']) < timedelta(days=policy['per_account_days'])]
    if recent:
        raise ValueError('Submitter has reached the rolling account limit')
    if sum(date(r['accepted_at']).date() == now.date() for r in receipts) >= policy['daily_limit']:
        raise ValueError('Daily directory limit reached')
    item = {'issue': number, 'author': login, 'domain': host, 'url': url,
            'name': name, 'description': description.rstrip('.') + '.',
            'category': fields['Category'], 'relationship': fields['Your relationship to this tool'],
            'accepted_at': now.isoformat()}
    if approved:
        # The maintainer reviewed the official source. Keep mandatory syntax,
        # duplicate, blocked-domain/user, account-frequency and daily checks above.
        for checked_url in {url, source}:
            public_addresses(urlsplit(checked_url).hostname)
        return {**item, **approved[1], 'review_source': source}
    text = fetch(url).lower()
    if source != url:
        text += ' ' + fetch(source).lower()
    if not re.search(r'\b(ai|artificial intelligence|machine learning)\b', text):
        raise ValueError('Official page does not identify an AI product')
    words = set(re.findall(r'[a-z]{4,}', description.lower())) - {
        'with', 'from', 'into', 'your', 'their', 'that', 'this', 'users', 'helps',
        'creates', 'provides', 'using', 'tools', 'tool', 'allows', 'offers',
    }
    if name.lower() not in text or len(words) < 3 or sum(w in text for w in words) / len(words) < .7:
        raise ValueError('Official page does not sufficiently support name and description')
    return item


def listing_row(item):
    escape = lambda value: html.escape(value, quote=False).replace('|', '&#124;')
    return f'| [{escape(item["name"])}]({item["url"]}) | {escape(item["description"])} |'


def close_listed_issue(repo, issue, readme, receipt):
    if listing_row(receipt) not in readme:
        raise ValueError('Receipt exists but its listing is absent; do not close the Issue')
    if issue.get('state', 'open') == 'open':
        api(f'repos/{repo}/issues/{issue["number"]}', 'PATCH',
            {'state': 'closed', 'state_reason': 'completed'})


def insert(readme, item):
    heading = '### ' + item['category'] + '\n'
    start = readme.index(heading) + len(heading)
    next_heading = re.search(r'^#{2,3} ', readme[start:], re.M)
    end = start + next_heading.start() if next_heading else len(readme)
    section = readme[start:end].rstrip()
    # Input was restricted to plain text; still encode table/HTML metacharacters.
    row = listing_row(item)
    return readme[:start] + section + '\n' + row + '\n\n' + readme[end:]


def run(args):
    policy = json.loads((ROOT / '.github/directory/policy.json').read_text())
    receipts = json.loads((ROOT / '.github/directory/receipts.json').read_text())
    readme = (ROOT / 'README.md').read_text()
    now = datetime.now(timezone.utc)
    approval_event = json.loads(Path(args.approval_event).read_text()) if getattr(args, 'approval_event', None) else None
    approved_queue = getattr(args, 'approved_queue', False)
    reviewed = json.loads((ROOT / '.github/directory/reviewed-entries.json').read_text()) if approval_event or approved_queue else {}
    if args.apply and not policy['enabled']:
        raise ValueError('Automatic writing is disabled by policy')
    issues = json.loads(Path(args.fixtures).read_text()) if args.fixtures else (
        [api(f'repos/{args.repo}/issues/{args.issue}')] if args.issue else
        pages(f'repos/{args.repo}/issues?state=open&sort=created&direction=asc' + ('&labels=approved' if approved_queue else '')))
    class Report(list):
        def append(self, value):
            super().append(value)
            Path(args.report).write_text(json.dumps(self, ensure_ascii=False, indent=2) + '\n')

    report = Report()
    for issue in issues:
        if issue.get('pull_request'):
            continue
        number = issue['number']
        receipt = next((r for r in receipts if r['issue'] == number), None)
        if receipt:
            if args.apply:
                close_listed_issue(args.repo, issue, readme, receipt)
            report.append({'issue': number, 'status': 'already_processed'})
            continue
        try:
            # Parse before requesting submitter data; malformed submissions need no network access.
            approved = (approval_fields(approval_event, issue, args.repo, reviewed) if approval_event else
                        queued_approval(issue, args.repo, reviewed) if approved_queue else None)
            if not approved:
                parse(issue.get('body', ''))
            user = {} if approved else api(f'users/{issue["user"]["login"]}')
            item = assess(issue, readme, receipts, policy, user, now, approved=approved)
            proposed = insert(readme, item)
        except (ValueError, OSError, http.client.HTTPException, subprocess.CalledProcessError) as error:
            report.append({'issue': number, 'status': 'needs_review', 'reason': str(error)[:400]})
            continue
        if args.apply:
            # One immutable branch per Issue revision. Never execute submitted content.
            branch = f'intake/issue-{number}'
            existing = api(f'repos/{args.repo}/pulls?state=all&head={args.repo.split("/")[0]}:{branch}')
            if existing:
                report.append({'issue': number, 'status': 'needs_review',
                               'reason': 'An intake PR already exists; resolve it manually',
                               'pr': existing[0]['html_url']})
                continue
            subprocess.run(['git', 'checkout', '-b', branch], cwd=ROOT, check=True)
            (ROOT / 'README.md').write_text(proposed)
            receipts.append(item)
            (ROOT / '.github/directory/receipts.json').write_text(json.dumps(receipts, indent=2) + '\n')
            subprocess.run(['git', 'add', 'README.md', '.github/directory/receipts.json'], cwd=ROOT, check=True)
            subprocess.run(['git', 'commit', '-m', f'feat: include tool from issue #{number}'], cwd=ROOT, check=True)
            subprocess.run(['git', 'push', 'origin', branch], cwd=ROOT, check=True)
            pr = api(f'repos/{args.repo}/pulls', 'POST', {
                'title': f'Include tool from issue #{number}', 'head': branch, 'base': args.base,
                'body': (f'Maintainer-approved intake by {item["approved_by"]}; mandatory safety and quota checks passed.'
                         if approved else 'Automated intake; structural, policy and official-page checks passed.')
                        + f'\n\nCloses #{number}'})
            # Check the exact branch head. No reliance on recursively triggered PR workflows.
            sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
            latest = api(f'repos/{args.repo}/issues/{number}')
            if (latest['state'] != 'open' or latest.get('body') != issue.get('body')
                    or (approved and 'approved' not in [label['name'] for label in latest.get('labels', [])])):
                raise ValueError('Issue changed during intake; PR requires manual review')
            merged = api(f'repos/{args.repo}/pulls/{pr["number"]}/merge', 'PUT', {
                'sha': sha, 'merge_method': 'squash'})
            if not merged.get('merged'):
                raise ValueError('Branch protection or merge requirements need manual review')
            # Explicit close also works when GitHub does not process bot-merged
            # closing keywords. A committed receipt makes retries idempotent.
            close_listed_issue(args.repo, issue, proposed, item)
            report.append({'issue': number, 'status': 'merged', 'pr': pr['html_url']})
            # Re-read remote base after each merge. Never overwrite a concurrent maintainer change.
            subprocess.run(['git', 'fetch', 'origin', args.base], cwd=ROOT, check=True)
            subprocess.run(['git', 'checkout', '--detach', f'origin/{args.base}'], cwd=ROOT, check=True)
            readme = (ROOT / 'README.md').read_text()
            receipts = json.loads((ROOT / '.github/directory/receipts.json').read_text())
        else:
            readme = proposed
            receipts.append(item)  # Include preview candidates in batch quotas and deduplication.
            report.append({'issue': number, 'status': 'eligible_preview', 'entry': item})
    Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', required=True)
    parser.add_argument('--base', default='main')
    parser.add_argument('--issue', type=int)
    parser.add_argument('--fixtures')
    parser.add_argument('--approval-event', help='Trusted GitHub approved-label webhook file')
    parser.add_argument('--approved-queue', action='store_true', help='Retry active maintainer approvals from durable Issue events')
    parser.add_argument('--report', default='intake-report.json')
    parser.add_argument('--apply', action='store_true')
    run(parser.parse_args())

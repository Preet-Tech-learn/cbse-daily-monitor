"""CBSE one-level announcement crawler. Reports new PDF URLs and new notice pages."""
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urldefrag, urlparse
import requests
from bs4 import BeautifulSoup

SITES = {
    'CBSE Main': 'https://www.cbse.gov.in/cbsenew/cbse.html',
    'CBSE Academic': 'https://cbseacademic.nic.in/',
    'Academic Circulars': 'https://cbseacademic.nic.in/circulars.html',
    'Examination Circulars': 'https://www.cbse.gov.in/cbsenew/examination_Circular.html',
    'CBSE Recruitment': 'https://www.cbse.gov.in/cbsenew/recruitment.html',
}
STATE = Path('seen_pdfs.json')
OUTPUT = Path('latest.json')
DOCS = Path('circular_pdfs')
MAX_FOLLOW = 15
MAX_DOWNLOADS = 25
MAX_PDF_SIZE = 15 * 1024 * 1024
PDF = re.compile(r'\.pdf(?:$|[?#])', re.I)
HTML = re.compile(r'\.(?:html?|aspx?)(?:$|[?#])', re.I)
NOTICE = re.compile(r'recruit|circular|notification|notice|announcement|latest|examination|academic|press.release|results?|vacanc|advertis|deputation|परिपत्र|भर्ती', re.I)
SKIP = re.compile(r'login|privacy|contact|about|tender|gallery|feedback|sitemap|social|facebook|instagram|twitter|youtube', re.I)

def official(url):
    host = (urlparse(url).hostname or '').lower()
    return host in ('cbse.gov.in', 'cbseacademic.nic.in') or host.endswith(('.cbse.gov.in', '.cbseacademic.nic.in'))

def clean_url(url, base):
    u = urldefrag(urljoin(base, url.strip())).url
    return u if urlparse(u).scheme in ('https', 'http') and official(u) else None

def read_json(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else None

def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')

def extract(session, url):
    response = session.get(url, timeout=35)
    response.raise_for_status()
    soup = BeautifulSoup(response.content, 'html.parser')
    pdfs, pages = {}, {}
    for a in soup.select('a[href]'):
        href = a.get('href', '')
        if not href or href.lower().startswith(('javascript:', 'mailto:', 'tel:', '#')):
            continue
        target = clean_url(href, response.url)
        if not target:
            continue
        title = ' '.join(a.get_text(' ', strip=True).split())
        if len(title) < 5:
            title = ' '.join(a.parent.get_text(' ', strip=True).split())[:250] if a.parent else ''
        if len(title) < 5:
            title = target.rsplit('/', 1)[-1]
        item = {'title': title[:250], 'url': target}
        if PDF.search(target):
            pdfs[target] = item
        elif HTML.search(target) or target.rstrip('/').endswith('/recruitment'):
            if NOTICE.search(title + ' ' + target) and not SKIP.search(target):
                pages[target] = item
    return pdfs, pages

def download_pdf(session, url, destination):
    with session.get(url, stream=True, timeout=40) as response:
        response.raise_for_status()
        chunks, size = [], 0
        for chunk in response.iter_content(65536):
            if chunk:
                size += len(chunk)
                if size > MAX_PDF_SIZE:
                    raise ValueError('PDF exceeds 15 MB limit')
                chunks.append(chunk)
    content = b''.join(chunks)
    if not content.startswith(b'%PDF-'):
        raise ValueError('Response was not a PDF')
    destination.write_bytes(content)
    return size

def main():
    session = requests.Session()
    session.headers.update({'User-Agent': 'CBSE-Daily-Circular-Monitor/1.1 (school monitoring; once daily)'})
    previous = read_json(STATE)
    seen = previous or {}
    pdfs, notices, failures, successes = {}, {}, [], []
    to_follow = {}
    # Level 0: the five selected pages
    for source, page in SITES.items():
        try:
            direct, linked = extract(session, page)
            for u, item in direct.items():
                pdfs[u] = dict(item, source=source)
            for u, item in linked.items():
                if u not in SITES.values():
                    to_follow.setdefault(u, dict(item, source=source))
            successes.append({'source': source, 'pdf_links': len(direct)})
        except requests.RequestException as e:
            failures.append({'source': source, 'error': str(e)[:250]})
    if not successes:
        raise RuntimeError('All monitored pages failed; previous state preserved: ' + str(failures))
    # Level 1: follow only relevant notice pages, never crawl their links further.
    for url, parent in list(to_follow.items())[:MAX_FOLLOW]:
        try:
            direct, _ = extract(session, url)
            notices[url] = parent
            for pdf_url, item in direct.items():
                pdfs[pdf_url] = dict(item, source=parent['source'], via=url)
        except requests.RequestException as e:
            failures.append({'source': url, 'error': str(e)[:250]})
    if len(to_follow) > MAX_FOLLOW:
        failures.append({'source': 'Follow limit', 'error': f'Only first {MAX_FOLLOW} of {len(to_follow)} eligible pages followed; review coverage.'})
    # Existing seen_pdfs.json is preserved, and only new URLs are alerted.
    new = [] if previous is None else [v.copy() for u, v in pdfs.items() if u not in seen]
    DOCS.mkdir(exist_ok=True)
    for item in new[:MAX_DOWNLOADS]:
        filename = hashlib.sha256(item['url'].encode()).hexdigest()[:18] + '.pdf'
        try:
            item['pdf_size_bytes'] = download_pdf(session, item['url'], DOCS / filename)
            item['download_url'] = 'circular_pdfs/' + filename
        except (requests.RequestException, ValueError, OSError) as e:
            item['download_error'] = str(e)[:200]
    if len(new) > MAX_DOWNLOADS:
        failures.append({'source': 'Download limit', 'error': f'Only first {MAX_DOWNLOADS} new PDFs downloaded; all {len(new)} links reported.'})
    updated = dict(seen)
    updated.update(pdfs)
    stamp = datetime.now(timezone.utc).isoformat()
    write_json(STATE, updated)
    write_json(OUTPUT, {
        'run_id': stamp, 'checked_at_utc': stamp, 'baseline': previous is None,
        'new': new, 'new_count': len(new), 'changed': [], 'changed_count': 0,
        'downloaded_count': sum('download_url' in x for x in new),
        'followed_pages': list(notices.values()), 'successes': successes, 'failures': failures,
        'note': 'New means first detected PDF URL, not necessarily posted in the last 24 hours. One-level crawl only.'
    })
    print(f'Successful sources: {len(successes)}; followed pages: {len(notices)}; PDF links: {len(pdfs)}; new: {len(new)}; failures: {len(failures)}')

if __name__ == '__main__':
    main()

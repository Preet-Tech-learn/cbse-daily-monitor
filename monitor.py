import json, re, os, hashlib, html
from datetime import datetime, timezone
from urllib.parse import urljoin, urldefrag, urlparse
import requests
from bs4 import BeautifulSoup

SITES = {
    'CBSE Main': 'https://www.cbse.gov.in/cbsenew/cbse.html',
    'CBSE Academic': 'https://cbseacademic.nic.in/',
    'Academic Circulars': 'https://cbseacademic.nic.in/circulars.html',
    'Examination Circulars': 'https://www.cbse.gov.in/cbsenew/examination_Circular.html',
    'Skill Education Circulars': 'https://skilleducation.cbseit.in/#index_card',
}
WORDS = re.compile(r'circular|notification|notice|announcement|academic|examination|exam|curriculum|training|registration|advisory|date.?sheet|assessment|\.pdf|परिपत्र|सूचना', re.I)
STATE = 'seen.json'
OUTPUT = 'latest.json'

def read_json(path, fallback):
    try:
        with open(path, encoding='utf-8') as f: return json.load(f)
    except FileNotFoundError: return fallback

def write_json(path, value):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(value, f, ensure_ascii=False, indent=2)

def main():
    previous = read_json(STATE, None)
    seen = previous or {}
    current, failures, successes = {}, [], []
    session = requests.Session()
    session.headers.update({'User-Agent': 'CBSE-Daily-Updates/1.0 (school circular monitoring)'})
    for source, page in SITES.items():
        try:
            response = session.get(page, timeout=30)
            response.raise_for_status()
            soup = BeautifulSoup(response.content, 'html.parser')
            count = 0
            for a in soup.select('a[href]'):
                href = a.get('href', '').strip()
                if not href or href.startswith(('#', 'javascript:', 'mailto:', 'tel:')): continue
                title = ' '.join(a.get_text(' ', strip=True).split())
                context = ' '.join(a.parent.get_text(' ', strip=True).split()) if a.parent else title
                if len(title) < 5 or not WORDS.search(title + ' ' + context[:200] + ' ' + href): continue
                url = urldefrag(urljoin(response.url, href)).url
                if urlparse(url).scheme not in ('http', 'https'): continue
                current[url] = {'title': title[:200], 'source': source, 'url': url}
                count += 1
            successes.append({'source': source, 'links_found': count})
        except requests.RequestException as e:
            failures.append({'source': source, 'error': str(e)[:250]})
    if not successes:
        raise RuntimeError('All CBSE pages failed; not publishing a misleading report: ' + str(failures))
    baseline = previous is None
    new = [] if baseline else [v for url, v in current.items() if url not in seen]
    changed = [] if baseline else [v for url, v in current.items() if url in seen and seen[url].get('title') != v['title']]
    merged = dict(seen)
    merged.update(current)
    write_json(STATE, merged)
    now = datetime.now(timezone.utc).isoformat()
    write_json(OUTPUT, {
        'run_id': now, 'checked_at_utc': now, 'baseline': baseline,
        'new': new[:100], 'changed': changed[:100],
        'new_count': len(new), 'changed_count': len(changed),
        'successes': successes, 'failures': failures,
        'note': 'Best-effort link detection only. Verify original CBSE notices; blocked pages are reported as failures.'
    })
    print(f'Checked {len(successes)}/{len(SITES)} pages; new {len(new)}, changed {len(changed)}, failed {len(failures)}')

if __name__ == '__main__': main()

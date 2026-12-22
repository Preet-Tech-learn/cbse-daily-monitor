import json, re, hashlib, os
from datetime import datetime, timezone
from urllib.parse import urljoin, urldefrag, urlparse
from pathlib import Path
import requests
from bs4 import BeautifulSoup

SITES = {
 'CBSE Main': 'https://www.cbse.gov.in/cbsenew/cbse.html',
 'CBSE Academic': 'https://cbseacademic.nic.in/',
 'Academic Circulars': 'https://cbseacademic.nic.in/circulars.html',
 'Examination Circulars': 'https://www.cbse.gov.in/cbsenew/examination_Circular.html',
}
STATE = Path('seen_pdfs.json')
OUT = Path('latest.json')
DOCS = Path('circular_pdfs')
MAX_NEW_DOWNLOADS = 25
MAX_PDF_BYTES = 15 * 1024 * 1024
PDF_PATH = re.compile(r'\.pdf(?:$|[?#])', re.I)

def read_state():
    if STATE.exists():
        return json.loads(STATE.read_text(encoding='utf-8'))
    return None

def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')

def fetch_pdf(session, url, destination):
    with session.get(url, timeout=40, stream=True) as response:
        response.raise_for_status()
        total = 0
        chunks = []
        for chunk in response.iter_content(65536):
            if chunk:
                total += len(chunk)
                if total > MAX_PDF_BYTES:
                    raise ValueError('PDF exceeds 15 MB download limit')
                chunks.append(chunk)
    payload = b''.join(chunks)
    if not payload.startswith(b'%PDF-'):
        raise ValueError('Link did not return a PDF file')
    destination.write_bytes(payload)
    return len(payload)

def main():
    session = requests.Session()
    session.headers.update({'User-Agent': 'CBSE-Circular-Monitor/1.0 (educational daily check)'})
    old = read_state()
    seen = old or {}
    current = {}
    successes = []
    failures = []
    for source, page in SITES.items():
        try:
            res = session.get(page, timeout=35)
            res.raise_for_status()
            soup = BeautifulSoup(res.content, 'html.parser')
            found = 0
            for a in soup.select('a[href]'):
                href = a.get('href', '').strip()
                if not href or href.lower().startswith(('javascript:', 'mailto:', '#')):
                    continue
                url = urldefrag(urljoin(res.url, href)).url
                if urlparse(url).scheme not in ('http', 'https') or not PDF_PATH.search(url):
                    continue
                title = ' '.join(a.get_text(' ', strip=True).split())
                if len(title) < 5:
                    title = ' '.join(a.parent.get_text(' ', strip=True).split()) if a.parent else ''
                if len(title) < 5:
                    title = url.rsplit('/', 1)[-1]
                # Restrict to CBSE domains to avoid unrelated linked PDFs.
                host = (urlparse(url).hostname or '').lower()
                if not (host == 'cbse.gov.in' or host.endswith('.cbse.gov.in') or host == 'cbseacademic.nic.in' or host.endswith('.cbseacademic.nic.in')):
                    continue
                current[url] = {'title': title[:250], 'source': source, 'url': url}
                found += 1
            successes.append({'source': source, 'pdf_links': found})
        except requests.RequestException as e:
            failures.append({'source': source, 'error': str(e)[:300]})
    if not successes:
        raise RuntimeError('All pages inaccessible. No state changed. ' + str(failures))
    baseline = old is None
    new = [] if baseline else [item.copy() for url, item in current.items() if url not in seen]
    changed = [] if baseline else [item.copy() for url, item in current.items() if url in seen and seen[url].get('title') != item['title']]
    DOCS.mkdir(exist_ok=True)
    downloaded = []
    for item in new[:MAX_NEW_DOWNLOADS]:
        file_name = hashlib.sha256(item['url'].encode()).hexdigest()[:18] + '.pdf'
        destination = DOCS / file_name
        try:
            size = fetch_pdf(session, item['url'], destination)
            item['download_url'] = f'circular_pdfs/{file_name}'
            item['pdf_size_bytes'] = size
            downloaded.append(file_name)
        except (requests.RequestException, ValueError, OSError) as e:
            item['download_error'] = str(e)[:220]
    if len(new) > MAX_NEW_DOWNLOADS:
        failures.append({'source': 'PDF downloads', 'error': f'Only first {MAX_NEW_DOWNLOADS} new PDFs downloaded; all new PDF links are still listed.'})
    merged = dict(seen)
    merged.update(current)
    stamp = datetime.now(timezone.utc).isoformat()
    report = {'run_id': stamp, 'checked_at_utc': stamp, 'baseline': baseline,
              'new': new, 'changed': changed, 'new_count': len(new),
              'changed_count': len(changed), 'successes': successes,
              'failures': failures, 'downloaded_count': len(downloaded),
              'note': 'New means newly detected PDF URL since last successful run, not proven publication within 24 hours. First run records a baseline. PDFs may be inaccessible.'}
    write_json(STATE, merged)
    write_json(OUT, report)
    print(f'Pages accessible {len(successes)}/{len(SITES)}; new PDF links {len(new)}; downloaded {len(downloaded)}; errors {len(failures)}')

if __name__ == '__main__':
    main()

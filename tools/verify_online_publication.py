"""Compare recently published Daily, parliamentary and oil files after deployment."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import time
from urllib.request import Request, urlopen

MANIFEST = 'publication-verification.json'


def digest(body):
    return hashlib.sha256(body).hexdigest()


def build_manifest(site, revision, days=12):
    index = json.loads((site / 'report-index.json').read_text(encoding='utf-8'))
    latest = date.fromisoformat(max(index['availableDates']))
    first = latest - timedelta(days=days - 1)
    paths = {'report-index.json', 'assembly/report-index.json',
             'assembly-content/manifest.json', 'assembly-content/monitoring/index.html',
             'oil/data/report-index.json', 'oil/index.html'}
    for n in range(days):
        day = (first + timedelta(days=n)).isoformat()
        for prefix in ['reports', 'assembly/reports', 'schedules']:
            candidate = f'{prefix}/{day}.html'
            if (site / candidate).is_file():
                paths.add(candidate)
        for slot in ['morning', 'evening']:
            candidate = f'assembly-content/issues/{day}-{slot}.json'
            if (site / candidate).is_file():
                paths.add(candidate)
        for slot in ['morning', 'evening', 'night']:
            for candidate in [f'oil/data/reports/{day}-{slot}.json', f'oil/reports/{day}-{slot}.html']:
                if (site / candidate).is_file():
                    paths.add(candidate)
    # The first requested Morning also depends on the previous Night.
    night = (first - timedelta(days=1)).isoformat()
    for candidate in [f'oil/data/reports/{night}-night.json', f'oil/reports/{night}-night.html']:
        if (site / candidate).is_file():
            paths.add(candidate)
    return dict(revision=revision, first_date=str(first), last_date=str(latest),
                files={p: digest((site / p).read_bytes()) for p in sorted(paths)})


def download(url):
    with urlopen(Request(url, headers={'Cache-Control': 'no-cache', 'User-Agent': 'PublicationVerifier/1.0'}), timeout=40) as response:
        return response.read()


def verify_once(base, revision):
    suffix = '?publication=' + revision
    manifest = json.loads(download(base.rstrip('/') + '/' + MANIFEST + suffix))
    if manifest.get('revision') != revision or not manifest.get('files'):
        raise ValueError('Deployed revision/manifest mismatch')

    def check(pair):
        path, expected = pair
        if digest(download(base.rstrip('/') + '/' + path + suffix)) != expected:
            raise ValueError('Online file differs: ' + path)
    with ThreadPoolExecutor(max_workers=6) as executor:
        list(executor.map(check, manifest['files'].items()))
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--site', type=Path)
    parser.add_argument('--base-url')
    parser.add_argument('--revision', required=True)
    parser.add_argument('--attempts', type=int, default=9)
    args = parser.parse_args()
    if args.site:
        manifest = build_manifest(args.site, args.revision)
        (args.site / MANIFEST).write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
        print(f"[OK] Publication manifest: {len(manifest['files'])} files, {manifest['first_date']}–{manifest['last_date']}")
        return
    if not args.base_url:
        parser.error('--site or --base-url required')
    for attempt in range(args.attempts):
        try:
            manifest = verify_once(args.base_url, args.revision)
            print(f"[OK] Online publication verified: {len(manifest['files'])} files, revision={args.revision}")
            return
        except Exception as exc:
            if attempt == args.attempts - 1:
                raise
            print(f'[WAIT] CDN publication not yet consistent: {exc}', flush=True)
            time.sleep(20)


if __name__ == '__main__':
    main()

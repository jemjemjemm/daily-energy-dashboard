import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.verify_online_publication import build_manifest, digest, verify_once
from scripts.report_run_status import update_publication_matrix


class OnlinePublicationTests(unittest.TestCase):
    def test_completed_bundle_replaces_pending_matrix_entry_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / 'data/publication/period.status.json'
            path.parent.mkdir(parents=True)
            pending = {'date': '2026-12-29', 'slot': 'evening', 'status': 'pending-cutoff', 'reason': 'wait'}
            other = {'date': '2026-12-29', 'slot': 'morning', 'status': 'complete'}
            path.write_text(json.dumps({'slots': [pending, other]}), encoding='utf-8')
            update_publication_matrix(root, '2026-12-29', 'evening', {'daily': True})
            slots = json.loads(path.read_text(encoding='utf-8'))['slots']
            self.assertEqual(slots[0], {'date': '2026-12-29', 'slot': 'evening', 'status': 'complete', 'bundle': {'daily': True}})
            self.assertEqual(slots[1], other)

    def test_includes_previous_night_and_both_report_views(self):
        with tempfile.TemporaryDirectory() as temp:
            site = Path(temp)
            files = ['report-index.json', 'assembly/report-index.json', 'assembly-content/manifest.json',
                     'oil/data/report-index.json', 'oil/index.html',
                     'assembly-content/monitoring/index.html', 'reports/2026-12-29.html',
                     'assembly/reports/2026-12-29.html', 'oil/data/reports/2026-12-28-night.json',
                     'oil/reports/2026-12-28-night.html', 'assembly-content/issues/2026-12-29-evening.json']
            for name in files:
                path = site / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({'availableDates': ['2026-12-29']}), encoding='utf-8')
            manifest = build_manifest(site, 'revision', days=1)
            self.assertEqual(set(manifest['files']), set(files))

    def test_rejects_stale_revision_and_modified_online_body(self):
        manifest = {'revision': 'new', 'files': {'reports/report.html': digest(b'correct')}}
        def download(url):
            return json.dumps(manifest).encode() if 'publication-verification.json' in url else b'correct'
        with patch('tools.verify_online_publication.download', side_effect=download):
            self.assertEqual(verify_once('https://example.com', 'new'), manifest)
            with self.assertRaises(ValueError):
                verify_once('https://example.com', 'old')
        with patch('tools.verify_online_publication.download', side_effect=[json.dumps(manifest).encode(), b'wrong']):
            with self.assertRaises(ValueError):
                verify_once('https://example.com', 'new')

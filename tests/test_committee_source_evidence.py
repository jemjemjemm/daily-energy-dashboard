import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from tools.collect_committee_news import save


class CommitteeSourceEvidenceTests(unittest.TestCase):
    def test_saved_review_preserves_proof_without_copying_full_text_or_mutating_editorial_input(self):
        article = {'url': 'https://example.com/original', 'body': 'Test source body', 'verified': True}
        review = {'confirmed_candidates': [article], 'articles': [{'summary': 'Policy approval'}]}
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'review.json'
            save(path, review)
            saved = json.loads(path.read_text(encoding='utf-8'))
        evidence = saved['confirmed_candidates'][0]
        self.assertNotIn('body', evidence)
        self.assertEqual(evidence['source_body_sha256'], hashlib.sha256(article['body'].encode()).hexdigest())
        self.assertEqual(evidence['source_body_chars'], len(article['body']))
        self.assertEqual(review['confirmed_candidates'][0]['body'], 'Test source body')
        self.assertEqual(saved['articles'], review['articles'])

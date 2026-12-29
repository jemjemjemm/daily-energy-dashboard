"""Explicitly reviewed wire-service schedules for non-business-day backfills."""
from datetime import date, datetime
import re
from urllib.parse import urlparse

try:
    from scripts.kr_holidays import is_business_day
except ImportError:
    from kr_holidays import is_business_day


def review_errors(data, expected_date):
    errors = []
    review = data.get('source_review', {})
    try:
        if is_business_day(date.fromisoformat(expected_date)):
            errors.append('Reviewed wire fallback is limited to non-business dates')
        published = datetime.fromisoformat(data.get('published_at', ''))
        if published.date().isoformat() != expected_date or published.utcoffset() is None:
            errors.append('Original publication date/time mismatch')
    except (ValueError, TypeError):
        errors.append('Invalid target/publication date')
    url = urlparse(data.get('url', ''))
    if url.scheme != 'https' or url.hostname != 'www.newsis.com' or not re.fullmatch(r'/view/NISX\d{8}_\d+', url.path):
        errors.append('Original Newsis URL required')
    if data.get('success') is not True or data.get('date') != expected_date:
        errors.append('Source success/date mismatch')
    if review.get('method') != 'manual-original-body-and-time-review' or review.get('verified') is not True:
        errors.append('Manual body/time review required')
    if not re.fullmatch(r'[a-f0-9]{64}', review.get('source_body_sha256', '')):
        errors.append('Original body hash required')
    if not review.get('scope') or not review.get('limitation') or not review.get('primary_source_error_file'):
        errors.append('Review scope, limitation and primary-source failure record required')
    facts = review.get('schedule_facts', [])
    if not facts or any(not isinstance(f, dict) or not f.get('actor') or not f.get('fact') or not f.get('relevance_reason') for f in facts):
        errors.append('Reviewed schedule facts and relevance decisions required')
    return errors


def is_reviewed_wire(data):
    return data.get('source_kind') == 'reviewed-newsis-holiday' and not review_errors(data, data.get('date', ''))

"""Validate the newsletter document and turn editor HTML into safe email HTML."""

from __future__ import annotations

import re
from copy import deepcopy
from urllib.parse import urljoin, urlsplit

import bleach
from bleach.css_sanitizer import CSSSanitizer
from bs4 import BeautifulSoup

from email_config import SITE_BASE_URL

LAYOUTS = ('spotlight', 'classic', 'compact')
SECTION_TYPES = ('rich_text', 'image', 'events', 'fixtures', 'results', 'football_wov_45s', 'football_sunday_league')
UNSUBSCRIBE_PLACEHOLDER = '__WOVCC_UNSUBSCRIBE_URL__'
CSS_SANITIZER = CSSSanitizer(allowed_css_properties=[
    'color', 'background-color', 'text-align', 'font-weight', 'font-style',
    'text-decoration', 'width', 'max-width', 'height', 'margin', 'margin-left',
    'margin-right', 'margin-top', 'margin-bottom', 'display', 'border-radius',
    'font-size', 'line-height', 'padding-left',
])

# Optional header/sign-off text. A blank value hides that element; a missing key
# (documents saved before these fields existed) falls back to the default here.
OPTIONAL_TEXT_FIELDS = (('header_label', 40), ('intro', 200), ('closing_heading', 120),
                        ('closing_label', 40))
OPTIONAL_TEXT_DEFAULTS = {
    'header_label': '',
    'intro': '',
    'closing_heading': 'There’s always a place for you at WOVCC.',
    'closing_label': 'Plan your next visit',
    'closing_url': '/events',
}


def default_document():
    return {
        'subject': 'This week at WOVCC · {date}',
        'preheader': 'Your weekly round-up of cricket, club events and good company.',
        'title': 'Your week at WOVCC',
        **OPTIONAL_TEXT_DEFAULTS,
        'layout': 'spotlight',
        'sections': [
            {'id': 'welcome', 'type': 'rich_text', 'title': 'Hello from the clubhouse',
             'enabled': True, 'html': '<p>Here’s what’s coming up at Wickersley Old Village. '
             'Catch the cricket, make a date for your diary, and join us at the club.</p>'},
            {'id': 'events', 'type': 'events', 'title': 'What’s on at the club',
             'enabled': True, 'days': 14, 'limit': 6, 'images': True},
            {'id': 'fixtures', 'type': 'fixtures', 'title': 'Coming up on the pitch',
             'enabled': True, 'days': 14, 'limit': 6, 'images': False},
            {'id': 'results', 'type': 'results', 'title': 'The latest results',
             'enabled': True, 'days': 7, 'limit': 6, 'images': False},
            {'id': 'football_sunday_league', 'type': 'football_sunday_league', 'title': 'Wickersley CC FC',
             'enabled': True, 'days': 7, 'limit': 4, 'images': True, 'show_fixtures': True, 'include_writeup': True, 'custom_html': '', 'custom_only_when_empty': False},
            {'id': 'football_wov_45s', 'type': 'football_wov_45s', 'title': 'WOV 45s Football',
             'enabled': True, 'days': 7, 'limit': 4, 'images': False, 'show_fixtures': True, 'include_writeup': False, 'custom_html': '', 'custom_only_when_empty': False},
        ],
    }


def safe_url(value, *, image=False):
    """Permit web URLs and site-relative paths; never data, script or protocol-relative URLs."""
    raw = str(value or '').strip()
    if not raw or any(ord(char) < 32 for char in raw) or '\\' in raw:
        return ''
    parsed = urlsplit(raw)
    if raw.startswith('/') and not raw.startswith('//'):
        return urljoin(SITE_BASE_URL + '/', raw)
    schemes = ('http', 'https') if image else ('http', 'https', 'mailto', 'tel')
    if parsed.scheme.lower() not in schemes:
        return ''
    if parsed.scheme.lower() in ('http', 'https') and (not parsed.hostname or parsed.username):
        return ''
    return raw


def sanitize_editor_html(value):
    """Keep useful rich text, normalize Quill alignment, and inline image sizing for email."""
    soup = BeautifulSoup(str(value or ''), 'html.parser')
    for node in soup(['script', 'style', 'iframe', 'object', 'svg', 'math', 'form', 'input']):
        node.decompose()
    for node in soup.find_all(True):
        classes = node.get('class', [])
        for alignment in ('center', 'right', 'justify'):
            if f'ql-align-{alignment}' in classes:
                node['style'] = f'{node.get("style", "")};text-align:{alignment}'
        if node.name == 'a':
            href = safe_url(node.get('href'))
            if href:
                node['href'] = href
                node['rel'] = 'noopener noreferrer'
                node['style'] = 'color:#1a5f5f;text-decoration:underline'
            else:
                node.attrs.pop('href', None)
        if node.name == 'img':
            src = safe_url(node.get('src'), image=True)
            if not src:
                node.decompose()
                continue
            node['src'] = src
            width = str(node.get('width', '100%'))
            if not re.fullmatch(r'(?:[1-9]\d{0,3}|(?:25|50|75|100)%)', width):
                width = '100%'
            node['width'] = width
            node['alt'] = str(node.get('alt', ''))[:255]
            node.attrs.pop('height', None)
            node['style'] = f'width:{width if width.endswith("%") else width + "px"};max-width:100%;height:auto;border-radius:8px'
    return bleach.clean(
        str(soup),
        tags=['p', 'br', 'strong', 'b', 'em', 'i', 'u', 's', 'span', 'h2', 'h3',
              'h4', 'ul', 'ol', 'li', 'blockquote', 'a', 'img', 'div', 'sub', 'sup'],
        attributes={'*': ['style'], 'a': ['href', 'title', 'rel'],
                    'img': ['src', 'alt', 'width']},
        protocols=['http', 'https', 'mailto', 'tel'],
        css_sanitizer=CSS_SANITIZER, strip=True,
    )


def clean_text(value, max_length, label):
    if not isinstance(value, str) or len(value) > max_length or '\r' in value or '\n' in value:
        raise ValueError(f'{label} must be text of at most {max_length} characters.')
    return value.strip()


def bounded_integer(value, minimum, maximum, label):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f'{label} must be between {minimum} and {maximum}.')
    return value


def validate_document(raw):
    if not isinstance(raw, dict):
        raise ValueError('A newsletter document is required.')
    document = {key: clean_text(raw.get(key, ''), length, key.capitalize())
                for key, length in [('subject', 180), ('preheader', 250), ('title', 120)]}
    if not document['subject'] or not document['title']:
        raise ValueError('Give the newsletter a subject and a title.')
    labels = {'header_label': 'Header label', 'intro': 'Introduction',
              'closing_heading': 'Closing message', 'closing_label': 'Button text'}
    for key, length in OPTIONAL_TEXT_FIELDS:
        document[key] = clean_text(raw.get(key, OPTIONAL_TEXT_DEFAULTS[key]), length, labels[key])
    closing_url = raw.get('closing_url', OPTIONAL_TEXT_DEFAULTS['closing_url'])
    if not isinstance(closing_url, str) or len(closing_url) > 500:
        raise ValueError('Button link must be at most 500 characters.')
    document['closing_url'] = closing_url.strip()
    if document['closing_url'] and not safe_url(document['closing_url']):
        raise ValueError('Use a web address or a page on this site for the button link.')
    if raw.get('layout') not in LAYOUTS:
        raise ValueError('Choose a valid newsletter layout.')
    document['layout'] = raw['layout']
    sections = raw.get('sections')
    if not isinstance(sections, list) or not 1 <= len(sections) <= 20:
        raise ValueError('Use between 1 and 20 sections.')
    cleaned, seen = [], set()
    for section in sections:
        if not isinstance(section, dict) or section.get('type') not in SECTION_TYPES:
            raise ValueError('Unknown newsletter section type.')
        identifier = clean_text(section.get('id', ''), 80, 'Section ID')
        if not re.fullmatch(r'[\w-]+', identifier) or identifier in seen:
            raise ValueError('Each section needs a unique ID.')
        seen.add(identifier)
        item = {'id': identifier, 'type': section['type'],
                'title': clean_text(section.get('title', ''), 120, 'Section title'),
                'enabled': section.get('enabled', True)}
        if type(item['enabled']) is not bool:
            raise ValueError('Section visibility must be true or false.')
        if item['type'] == 'rich_text':
            html = section.get('html', '')
            if not isinstance(html, str) or len(html) > 60000:
                raise ValueError('Keep each text section below 60,000 characters.')
            item['html'] = sanitize_editor_html(html)
        elif item['type'] == 'image':
            image_url = safe_url(section.get('image_url'), image=True)
            if section.get('image_url') and not image_url:
                raise ValueError('Use an uploaded image or a valid web image URL.')
            item.update(image_url=image_url,
                        alt=clean_text(section.get('alt', ''), 255, 'Image description'),
                        caption=clean_text(section.get('caption', ''), 300, 'Caption'),
                        alignment=section.get('alignment', 'center'),
                        width=bounded_integer(section.get('width', 100), 25, 100, 'Image width'))
            if item['alignment'] not in ('left', 'center', 'right'):
                raise ValueError('Choose a valid image alignment.')
        elif item['type'] in ('football_wov_45s', 'football_sunday_league'):
            is_sunday = item['type'] == 'football_sunday_league'
            custom_html = section.get('custom_html', '')
            if not isinstance(custom_html, str) or len(custom_html) > 60000:
                raise ValueError('Keep each custom football writeup below 60,000 characters.')
            item.update(days=bounded_integer(section.get('days', 7), 1, 60, 'Date range'),
                        limit=bounded_integer(section.get('limit', 4), 1, 20, 'Item count'),
                        images=section.get('images', is_sunday) is True,
                        show_fixtures=section.get('show_fixtures', True) is True,
                        include_writeup=section.get('include_writeup', is_sunday) is True,
                        custom_html=sanitize_editor_html(custom_html) if custom_html else '',
                        custom_only_when_empty=section.get('custom_only_when_empty', False) is True)
        else:
            item.update(days=bounded_integer(section.get('days', 14), 1, 60, 'Date range'),
                        limit=bounded_integer(section.get('limit', 6), 1, 20, 'Item count'),
                        images=section.get('images', True) is True)
        cleaned.append(item)
    document['sections'] = cleaned
    if not any(section['enabled'] for section in cleaned):
        raise ValueError('Include at least one section.')
    return deepcopy(document)

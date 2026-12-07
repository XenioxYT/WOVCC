"""Automated scraper for WOVCC football teams (FA Full-Time) and Facebook match writeups.

Uses Camoufox (Playwright/Firefox) to fetch publicly accessible team pages from
fulltime.thefa.com and public posts/photos from https://www.facebook.com/JokerWickFC/.
Never attempts to solve or bypass CAPTCHAs, Turnstile challenges, or hard login walls.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import io
import json
import logging
import os
import re
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup
from dotenv import load_dotenv
from PIL import Image, ImageOps, UnidentifiedImageError

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
load_dotenv()

from database import FootballScrapedData, SessionLocal, newsletter_utc_now

logger = logging.getLogger(__name__)

FULLTIME_BASE_URL = 'https://fulltime.thefa.com'
FACEBOOK_PAGE_URL = 'https://www.facebook.com/JokerWickFC/'
FOOTBALL_UPLOADS_DIR = Path(__file__).resolve().parent / 'uploads' / 'newsletter' / 'football'
CAMOUFOX_PROFILE_DIR = Path(
    os.environ.get('CAMOUFOX_PROFILE_DIR', Path(__file__).resolve().parent / 'cache' / 'camoufox_profile')
)
FACEBOOK_COOKIES_FILE = Path(
    os.environ.get('FACEBOOK_COOKIES_FILE', Path(__file__).resolve().parent / 'cache' / 'facebook_cookies.json')
)

FULLTIME_TEAMS: dict[str, dict[str, Any]] = {
    'wov_45s': {
        'key': 'wov_45s',
        'team_id': '449686520',
        'label': 'WOV 45s',
        'default_name': "Wickersley Old Village Veterans Over 45'",
        'default_league': 'The Wragg Football League',
        'url': 'https://fulltime.thefa.com/displayTeam.html?id=449686520',
        'aliases': ('wickersley old village veterans', 'wickersley old village', 'wov 45'),
    },
    'wickersley_cc_fc': {
        'key': 'wickersley_cc_fc',
        'team_id': '2585582',
        'label': 'Wickersley CC FC',
        'default_name': 'Wickersley CC',
        'default_league': 'Blades Super Draw Sunday Sports League',
        'url': 'https://fulltime.thefa.com/displayTeam.html?id=2585582',
        'aliases': ('wickersley cc', 'wickersley cc fc'),
    },
}

_COMPETITION_LABELS = {
    'L': 'League',
    'CC': 'County Cup',
    'CUP': 'Cup',
    'C': 'Cup',
    'F': 'Friendly',
}

_PRESERVE_UPPER = {'FC', 'CC', 'AFC', 'MW', 'JFC', 'WOVCC', '3G', '4G', 'O45', 'UK', 'YMC', 'YCL'}

_TRACKING_QUERY_PREFIXES = ('__cft__', '__xts__')
_TRACKING_QUERY_KEYS = {'__tn__', 'fbclid', 'mibextid', 'ref', 'hc_ref', 'fref', 'epa', 'notif_id', 'notif_t'}


def _clean_ws(value: str | None) -> str:
    if not value:
        return ''
    fixed = (
        value.replace('\u00a0', ' ')
        .replace('â€™', '’')
        .replace('â€˜', '‘')
        .replace('â€œ', '“')
        .replace('â€\x9d', '”')
        .replace('â€“', '–')
        .replace('â€”', '—')
        .replace('Â ', ' ')
    )
    return re.sub(r'\s+', ' ', fixed).strip()


def _normalize_team_token(value: str | None) -> str:
    cleaned = _clean_ws(value).replace('\u2019', "'").replace('\u2018', "'")
    return re.sub(r'[^a-z0-9]+', ' ', cleaned.lower()).strip()


def _matches_our_team(candidate: str, parsed_team_name: str, team_cfg: dict[str, Any]) -> bool:
    cand_norm = _normalize_team_token(candidate)
    if not cand_norm:
        return False
    targets = [_normalize_team_token(parsed_team_name), _normalize_team_token(team_cfg.get('default_name'))]
    targets.extend(_normalize_team_token(alias) for alias in team_cfg.get('aliases', ()))
    for target in targets:
        if not target:
            continue
        if cand_norm == target or target in cand_norm or cand_norm in target:
            return True
    return False


def _format_venue(raw: str | None) -> str:
    text = _clean_ws(raw)
    if not text:
        return ''
    letters = [ch for ch in text if ch.isalpha()]
    if letters and sum(1 for ch in letters if ch.isupper()) / len(letters) > 0.75:
        words = []
        for word in text.split(' '):
            upper = word.upper()
            if upper in _PRESERVE_UPPER or re.fullmatch(r'[A-Z0-9]{1,3}\d[A-Z0-9]*', upper):
                words.append(upper)
            else:
                words.append(word.capitalize())
        return ' '.join(words)
    return text


def _parse_fulltime_date(date_raw: str, time_raw: str) -> tuple[str, str, str]:
    date_text = _clean_ws(date_raw)
    time_text = _clean_ws(time_raw)
    if time_text in ('00:00', '0:00', '-'):
        time_text = ''
    date_iso = ''
    for fmt in ('%d/%m/%y', '%d/%m/%Y'):
        try:
            parsed = datetime.strptime(date_text, fmt).date()
            date_iso = parsed.isoformat()
            break
        except ValueError:
            continue
    return date_text, date_iso, time_text


def _extract_fixture_id(href: str | None) -> str:
    if not href:
        return ''
    qs = parse_qs(urlsplit(href).query)
    values = qs.get('id') or []
    return values[0] if values else ''


def _parse_competition(cell) -> tuple[str, str]:
    raw = _clean_ws(cell.get_text(' ', strip=True)) if cell else ''
    code = raw.split(' ')[0] if raw else ''
    label = _COMPETITION_LABELS.get(code.upper(), code or 'Match')
    return code, label


def parse_fulltime_team_html(html: str, team_cfg: dict[str, Any]) -> dict[str, Any]:
    """Parse FA Full-Time displayTeam.html into structured results and fixtures."""
    soup = BeautifulSoup(html, 'html.parser')
    main = soup.find('main')
    team_name = ''
    if main:
        main_h1 = main.find('h1')
        if main_h1:
            team_name = _clean_ws(main_h1.get_text(' ', strip=True))
    if not team_name:
        team_name = team_cfg.get('default_name', '')

    league_name = ''
    for h1 in soup.find_all('h1'):
        if main and main in h1.parents:
            continue
        if main and h1 in main.descendants:
            continue
        candidate = _clean_ws(h1.get_text(' ', strip=True))
        if candidate and candidate != team_name:
            league_name = candidate
            break
    if not league_name:
        league_name = team_cfg.get('default_league', '')

    results: list[dict[str, Any]] = []
    for tr in soup.select('.results-table table tbody tr'):
        tds = tr.find_all('td')
        if len(tds) < 7:
            continue
        comp_code, competition = _parse_competition(tds[0])
        date_spans = tds[1].find_all('span')
        date_raw = date_spans[0].get_text(strip=True) if len(date_spans) >= 1 else tds[1].get_text(' ', strip=True)
        time_raw = date_spans[1].get_text(strip=True) if len(date_spans) >= 2 else ''
        date_display, date_iso, kick_off = _parse_fulltime_date(date_raw, time_raw)
        if not date_iso:
            continue

        home_cell = tr.select_one('td.home-team') or tds[2]
        score_cell = tr.select_one('td.score') or tds[4]
        away_cell = tr.select_one('td.road-team') or tds[6]
        notes = _clean_ws(tds[7].get_text(' ', strip=True)) if len(tds) > 7 else ''

        home_team = _clean_ws(home_cell.get_text(' ', strip=True))
        away_team = _clean_ws(away_cell.get_text(' ', strip=True))
        score_text = _clean_ws(score_cell.get_text(' ', strip=True))

        link_el = score_cell.find('a', href=True) or home_cell.find('a', href=True) or away_cell.find('a', href=True)
        match_url = urljoin(FULLTIME_BASE_URL + '/', link_el['href']) if link_el else team_cfg['url']
        fixture_id = _extract_fixture_id(link_el['href'] if link_el else '')

        # Split leading score from parenthetical notes like "(HT 3-0)" or "(Pens 4-2)"
        main_score = score_text
        paren_notes: list[str] = []
        paren_split = re.match(r'^([^()]+?)\s*(\(.+\))$', score_text)
        if paren_split:
            main_score = _clean_ws(paren_split.group(1))
            paren_notes = [_clean_ws(m) for m in re.findall(r'\(([^()]+)\)', paren_split.group(2)) if _clean_ws(m)]

        score_match = re.match(r'^(\d+)\s*[-–]\s*(\d+)$', main_score)
        home_score = int(score_match.group(1)) if score_match else None
        away_score = int(score_match.group(2)) if score_match else None

        pens_match = re.search(r'pens?\s*(\d+)\s*[-–]\s*(\d+)', ' '.join(paren_notes), re.I)
        pen_home = int(pens_match.group(1)) if pens_match else None
        pen_away = int(pens_match.group(2)) if pens_match else None

        display_score = f'{home_score} - {away_score}' if home_score is not None and away_score is not None else main_score
        combined_notes = [n for n in [notes, *paren_notes] if n]
        notes_out = ' · '.join(dict.fromkeys(combined_notes))

        our_is_home = _matches_our_team(home_team, team_name, team_cfg)
        our_is_away = _matches_our_team(away_team, team_name, team_cfg)
        outcome = 'unknown'
        is_win = False
        is_draw = False
        is_loss = False
        main_upper = re.sub(r'\s+', '', main_score.upper())
        if home_score is not None and away_score is not None and (our_is_home ^ our_is_away):
            our_goals = home_score if our_is_home else away_score
            opp_goals = away_score if our_is_home else home_score
            if our_goals > opp_goals:
                outcome, is_win = 'won', True
            elif our_goals == opp_goals:
                if pen_home is not None and pen_away is not None and pen_home != pen_away:
                    our_pens = pen_home if our_is_home else pen_away
                    opp_pens = pen_away if our_is_home else pen_home
                    if our_pens > opp_pens:
                        outcome, is_win = 'won', True
                    else:
                        outcome, is_loss = 'lost', True
                else:
                    outcome, is_draw = 'draw', True
            else:
                outcome, is_loss = 'lost', True
        elif main_upper in ('H-W', 'HW', 'H-WO') and (our_is_home ^ our_is_away):
            outcome, is_win, is_loss = ('won', True, False) if our_is_home else ('lost', False, True)
        elif main_upper in ('A-W', 'AW', 'A-WO') and (our_is_home ^ our_is_away):
            outcome, is_win, is_loss = ('won', True, False) if our_is_away else ('lost', False, True)
        elif 'walkover' in notes_out.lower() and (our_is_home ^ our_is_away):
            if ('home walkover' in notes_out.lower() and our_is_home) or ('away walkover' in notes_out.lower() and our_is_away):
                outcome, is_win = 'won', True
            elif ('home walkover' in notes_out.lower() and our_is_away) or ('away walkover' in notes_out.lower() and our_is_home):
                outcome, is_loss = 'lost', True

        results.append({
            'fixture_id': fixture_id,
            'competition_code': comp_code,
            'competition': competition,
            'date_display': date_display,
            'date_iso': date_iso,
            'time': kick_off,
            'home_team': home_team,
            'away_team': away_team,
            'score_text': display_score,
            'home_score': home_score,
            'away_score': away_score,
            'notes': notes_out,
            'match_url': match_url,
            'is_home': our_is_home,
            'outcome': outcome,
            'is_win': is_win,
            'is_draw': is_draw,
            'is_loss': is_loss,
        })

    fixtures: list[dict[str, Any]] = []
    for tr in soup.select('.fixtures-table table tbody tr'):
        tds = tr.find_all('td')
        if len(tds) < 7:
            continue
        comp_code, competition = _parse_competition(tds[0])
        date_spans = tds[1].find_all('span')
        date_raw = date_spans[0].get_text(strip=True) if len(date_spans) >= 1 else tds[1].get_text(' ', strip=True)
        time_raw = date_spans[1].get_text(strip=True) if len(date_spans) >= 2 else ''
        date_display, date_iso, kick_off = _parse_fulltime_date(date_raw, time_raw)
        if not date_iso:
            continue

        home_cell = tr.select_one('td.home-team') or tds[2]
        away_cell = tr.select_one('td.road-team') or tds[6]
        venue = _format_venue(tds[7].get_text(' ', strip=True) if len(tds) > 7 else '')
        home_team = _clean_ws(home_cell.get_text(' ', strip=True))
        away_team = _clean_ws(away_cell.get_text(' ', strip=True))

        link_el = home_cell.find('a', href=True) or away_cell.find('a', href=True)
        match_url = urljoin(FULLTIME_BASE_URL + '/', link_el['href']) if link_el else team_cfg['url']
        fixture_id = _extract_fixture_id(link_el['href'] if link_el else '')

        fixtures.append({
            'fixture_id': fixture_id,
            'competition_code': comp_code,
            'competition': competition,
            'date_display': date_display,
            'date_iso': date_iso,
            'time': kick_off,
            'home_team': home_team,
            'away_team': away_team,
            'venue': venue,
            'match_url': match_url,
            'is_home': _matches_our_team(home_team, team_name, team_cfg),
        })

    return {
        'team_id': team_cfg['team_id'],
        'label': team_cfg['label'],
        'team_name': team_name,
        'league_name': league_name,
        'url': team_cfg['url'],
        'results': results,
        'fixtures': fixtures,
        'scraped_at': newsletter_utc_now().isoformat(),
        'error': None,
    }


def clean_facebook_url(url: str | None) -> str:
    """Strip Facebook tracking query parameters while keeping core target identifiers."""
    raw = str(url or '').strip()
    if not raw:
        return ''
    if raw.startswith('/'):
        raw = urljoin('https://www.facebook.com', raw)
    parsed = urlsplit(raw)
    if parsed.scheme.lower() not in ('http', 'https') or not parsed.netloc:
        return ''
    qs = parse_qs(parsed.query, keep_blank_values=False)
    kept: dict[str, list[str]] = {}
    for key, values in qs.items():
        lower_key = key.lower()
        if lower_key in _TRACKING_QUERY_KEYS or any(lower_key.startswith(p) for p in _TRACKING_QUERY_PREFIXES):
            continue
        kept[key] = values
    if parsed.path.rstrip('/') == '/profile.php' and 'id' in kept:
        kept = {'id': kept['id']}
    elif parsed.path.rstrip('/') == '/photo' or parsed.path.rstrip('/') == '/photo.php':
        kept = {k: kept[k] for k in ('fbid', 'set') if k in kept}
    elif 'facebook.com' in parsed.netloc.lower() and not parsed.path.startswith(('/profile.php', '/photo', '/permalink.php', '/story.php')):
        kept = {}
    query_str = urlencode(kept, doseq=True)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query_str, ''))


def parse_facebook_writeup(raw_text: str, mentions: list[dict[str, str]] | None = None) -> dict[str, Any]:
    """Structure a @JokerWickFC match writeup into headline, scoreline, paragraphs, MOM, clubhouse note & sponsors."""
    text = (raw_text or '').replace('\u00a0', ' ').replace('\u200b', '').replace('\r\n', '\n').replace('\r', '\n')
    raw_lines = [_clean_ws(line) for line in text.split('\n')]
    lines = [line for line in raw_lines if line]

    mention_map: dict[str, str] = {}
    for item in (mentions or []):
        name = _clean_ws(item.get('name'))
        href = clean_facebook_url(item.get('url'))
        if name and href and '/hashtag/' not in href.lower():
            mention_map[name.lower()] = href

    headline = ''
    scoreline = ''
    parsed_home = ''
    parsed_away = ''
    parsed_home_score = None
    parsed_away_score = None
    mom = ''
    clubhouse_note = ''
    sponsors: list[dict[str, str]] = []
    paragraphs: list[str] = []

    idx = 0
    if lines:
        first = lines[0]
        if len(first) <= 60 and re.search(r'\b(result|fixture|update|cup|league|match|bsdpl|friendly)\b', first, re.I) and not re.search(r'\d+\s*[-–]\s*\d+', first):
            headline = first
            idx = 1

    if idx < len(lines):
        score_match = re.match(r'^(.+?)\s+(\d+)\s*[-–]\s*(\d+)\s+(.+?)$', lines[idx])
        if score_match and len(lines[idx]) <= 90:
            parsed_home = _clean_ws(score_match.group(1))
            parsed_home_score = int(score_match.group(2))
            parsed_away_score = int(score_match.group(3))
            parsed_away = _clean_ws(score_match.group(4))
            scoreline = f'{parsed_home} {parsed_home_score} - {parsed_away_score} {parsed_away}'
            idx += 1

    in_sponsors = False
    for line in lines[idx:]:
        # Strip inline hashtags for clean newsletter presentation
        line_no_tags = _clean_ws(re.sub(r'(?:^|\s)#[A-Za-z0-9_]+', '', line))
        if not line_no_tags or not re.search(r'[A-Za-z0-9]', line_no_tags):
            continue

        mom_match = re.match(r'^(?:MOM|MOTM|Man\s+of\s+the\s+Match)\s*[:\-–]\s*(.+)$', line_no_tags, re.I)
        if mom_match and not mom:
            mom = _clean_ws(mom_match.group(1))
            continue

        if re.search(r'\b(shout\s*out\s+to\s+our\s+sponsors|our\s+sponsors)\b', line_no_tags, re.I):
            in_sponsors = True
            continue

        if in_sponsors:
            sponsor_name = line_no_tags.strip('·•|- ')
            if sponsor_name:
                matched_url = ''
                lower_name = sponsor_name.lower()
                if lower_name in mention_map:
                    matched_url = mention_map[lower_name]
                else:
                    for m_name, m_url in mention_map.items():
                        if m_name in lower_name or lower_name in m_name:
                            matched_url = m_url
                            break
                sponsors.append({'name': sponsor_name, 'url': matched_url})
            continue

        if re.search(r'\b(pie\s+and\s+peas|thanks\s+to\s+our\s+home|wickersley\s*ovcc)\b', line_no_tags, re.I) and not clubhouse_note:
            clubhouse_note = line_no_tags
            continue

        paragraphs.append(line_no_tags)

    is_match_report = bool(
        scoreline
        or (headline and 'result' in headline.lower())
        or mom
        or re.search(r'\b(?:HT|FT)\s+\d+\s*[-–]\s*\d+', text)
    )

    return {
        'headline': headline,
        'scoreline': scoreline,
        'parsed_home': parsed_home,
        'parsed_away': parsed_away,
        'parsed_home_score': parsed_home_score,
        'parsed_away_score': parsed_away_score,
        'paragraphs': paragraphs,
        'mom': mom,
        'clubhouse_note': clubhouse_note,
        'sponsors': sponsors,
        'is_match_report': is_match_report,
        'raw_text': text.strip(),
    }


def _collect_story_images(node: Any, out: dict[str, dict[str, Any]]) -> None:
    """Recursively collect high-res Facebook photo candidates from a story JSON subtree."""
    if isinstance(node, list):
        for item in node:
            _collect_story_images(item, out)
        return
    if not isinstance(node, dict):
        return

    # Look for media / photo objects carrying an image dict
    photo_id = str(node.get('id') or '')
    accessibility = _clean_ws(node.get('accessibility_caption') or '')
    for key in ('photo_image', 'image', 'full_image'):
        img = node.get(key)
        if isinstance(img, dict) and isinstance(img.get('uri'), str):
            uri = img['uri']
            if 'fbcdn.net' not in uri and 'scontent' not in uri:
                continue
            if 'emoji.php' in uri or '/rsrc.php/' in uri:
                continue
            width = int(img.get('width') or 0)
            height = int(img.get('height') or 0)
            # Ignore tiny avatars / profile icons when dimensions are present
            if width and width < 200 and height and height < 200:
                continue
            dedup_key = photo_id or urlsplit(uri).path
            area = width * height
            existing = out.get(dedup_key)
            if not existing or area > existing['area']:
                out[dedup_key] = {
                    'photo_id': photo_id or hashlib.sha256(uri.encode()).hexdigest()[:12],
                    'url': uri,
                    'width': width,
                    'height': height,
                    'area': area,
                    'alt': accessibility,
                }

    for k, v in node.items():
        if k in ('actor', 'actors', 'author', 'profile_picture', 'feedback'):
            continue
        _collect_story_images(v, out)


def _extract_mentions_from_message(msg: dict[str, Any]) -> list[dict[str, str]]:
    mentions: list[dict[str, str]] = []
    for r in msg.get('ranges') or []:
        if not isinstance(r, dict):
            continue
        entity = r.get('entity')
        if not isinstance(entity, dict):
            continue
        name = entity.get('name') or ''
        url = entity.get('url') or entity.get('wwwURL') or entity.get('profile_url') or ''
        if name and url:
            mentions.append({'name': name, 'url': clean_facebook_url(url)})
    return mentions


def _find_stories_in_json(node: Any, collected: list[dict[str, Any]]) -> None:
    if isinstance(node, list):
        for item in node:
            _find_stories_in_json(item, collected)
        return
    if not isinstance(node, dict):
        return

    # Pattern A: comet_sections.content.story
    comet_story = None
    if isinstance(node.get('comet_sections'), dict):
        content = node['comet_sections'].get('content')
        if isinstance(content, dict) and isinstance(content.get('story'), dict):
            comet_story = content['story']

    candidate = comet_story or (node if isinstance(node.get('message'), dict) and ('attachments' in node or 'wwwURL' in node or 'creation_time' in node or 'post_id' in node) else None)
    if candidate and isinstance(candidate.get('message'), dict):
        msg = candidate['message']
        raw_text = msg.get('text') or ''
        if isinstance(raw_text, str) and raw_text.strip():
            # Creation time may sit on candidate or metadata
            creation_time = candidate.get('creation_time') or node.get('creation_time')
            if not creation_time and isinstance(node.get('comet_sections'), dict):
                ts_sec = node['comet_sections'].get('timestamp') or {}
                if isinstance(ts_sec, dict):
                    story_ts = ts_sec.get('story') if isinstance(ts_sec.get('story'), dict) else {}
                    creation_time = story_ts.get('creation_time')

            permalink = (
                candidate.get('wwwURL')
                or candidate.get('url')
                or node.get('wwwURL')
                or node.get('url')
                or ''
            )
            post_id = str(candidate.get('post_id') or candidate.get('id') or node.get('post_id') or '')
            images_map: dict[str, dict[str, Any]] = {}
            _collect_story_images(candidate.get('attachments') or node.get('attachments') or [], images_map)
            _collect_story_images(candidate.get('attached_story'), images_map)

            collected.append({
                'post_id': post_id,
                'permalink': clean_facebook_url(permalink),
                'creation_time': int(creation_time) if isinstance(creation_time, (int, float)) else 0,
                'raw_text': raw_text.strip(),
                'mentions': _extract_mentions_from_message(msg),
                'image_candidates': list(images_map.values()),
            })

    for v in node.values():
        _find_stories_in_json(v, collected)


def extract_facebook_posts_from_html(html: str, page_url: str = FACEBOOK_PAGE_URL) -> list[dict[str, Any]]:
    """Extract public Facebook posts, writeups and photo candidates from Relay JSON payloads."""
    soup = BeautifulSoup(html, 'html.parser')
    raw_stories: list[dict[str, Any]] = []
    for script in soup.find_all('script', attrs={'type': 'application/json'}):
        body = script.string or script.get_text() or ''
        if not body or ('"message"' not in body and '"comet_sections"' not in body):
            continue
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            continue
        _find_stories_in_json(payload, raw_stories)

    by_key: dict[str, dict[str, Any]] = {}
    alias_to_key: dict[str, str] = {}

    def _text_sig(raw_txt: str) -> str:
        norm = re.sub(r'\s+', ' ', (raw_txt or '').lower()).strip()[:120]
        return 'txt:' + hashlib.sha256(norm.encode('utf-8')).hexdigest()[:20]

    for story in raw_stories:
        aliases: list[str] = []
        if story.get('permalink') and story['permalink'].rstrip('/') != page_url.rstrip('/'):
            aliases.append('url:' + story['permalink'].rstrip('/'))
        if story.get('post_id'):
            aliases.append('pid:' + str(story['post_id']))
        aliases.append(_text_sig(story['raw_text']))

        canon_key = next((alias_to_key[a] for a in aliases if a in alias_to_key), None)
        if not canon_key:
            canon_key = aliases[0]
            by_key[canon_key] = story
            for a in aliases:
                alias_to_key[a] = canon_key
            continue

        existing = by_key[canon_key]
        for a in aliases:
            alias_to_key[a] = canon_key
        if story.get('post_id') and (
            not existing.get('post_id')
            or (str(story['post_id']).isdigit() and not str(existing['post_id']).isdigit())
        ):
            existing['post_id'] = story['post_id']
        if len(story['raw_text']) > len(existing['raw_text']):
            existing['raw_text'] = story['raw_text']
            existing['mentions'] = story['mentions'] or existing['mentions']
        if story['creation_time'] and not existing['creation_time']:
            existing['creation_time'] = story['creation_time']
        if story['permalink'] and (
            not existing['permalink'] or existing['permalink'].rstrip('/') == page_url.rstrip('/')
        ):
            existing['permalink'] = story['permalink']
        seen_ids = {img['photo_id']: img for img in existing['image_candidates']}
        for img in story['image_candidates']:
            prev = seen_ids.get(img['photo_id'])
            if not prev or img['area'] > prev['area']:
                seen_ids[img['photo_id']] = img
        existing['image_candidates'] = list(seen_ids.values())

    posts: list[dict[str, Any]] = []
    for story in by_key.values():
        ct = story['creation_time']
        published_at = ''
        date_iso = ''
        if ct > 0:
            dt = datetime.fromtimestamp(ct, tz=timezone.utc)
            published_at = dt.isoformat()
            date_iso = dt.date().isoformat()
        writeup = parse_facebook_writeup(story['raw_text'], story['mentions'])
        posts.append({
            'post_id': story['post_id'] or hashlib.sha256(story['raw_text'][:80].encode()).hexdigest()[:12],
            'permalink': story['permalink'] or page_url,
            'creation_time': ct,
            'published_at': published_at,
            'date_iso': date_iso,
            'raw_text': story['raw_text'],
            'writeup': writeup,
            'image_candidates': [
                {'photo_id': img['photo_id'], 'url': img['url'], 'alt': img['alt']}
                for img in story['image_candidates']
            ],
            'images': [],
        })

    posts.sort(key=lambda item: item['creation_time'], reverse=True)
    return posts


def save_normalized_image(
    raw_bytes: bytes,
    photo_key: str,
    uploads_dir: Path = FOOTBALL_UPLOADS_DIR,
) -> str | None:
    """Validate, resize, strip EXIF and store a Facebook post image for email use."""
    if not raw_bytes or len(raw_bytes) > 5 * 1024 * 1024:
        return None
    digest = hashlib.sha256(photo_key.encode('utf-8')).hexdigest()[:16]
    uploads_dir.mkdir(parents=True, exist_ok=True)
    for ext in ('jpg', 'png'):
        existing = uploads_dir / f'fb-{digest}.{ext}'
        if existing.is_file() and existing.stat().st_size > 0:
            return f'/uploads/newsletter/football/{existing.name}'
    try:
        with Image.open(io.BytesIO(raw_bytes)) as original:
            if original.width * original.height > 20_000_000:
                return None
            image = ImageOps.exif_transpose(original)
            image.thumbnail((1400, 1400))
            transparent = 'A' in image.getbands() or 'transparency' in image.info
            image = image.convert('RGBA' if transparent else 'RGB')
            ext = 'png' if transparent else 'jpg'
            target = uploads_dir / f'fb-{digest}.{ext}'
            image.save(target, optimize=True, **({'quality': 88} if not transparent else {}))
            return f'/uploads/newsletter/football/{target.name}'
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError):
        return None


def _is_cloudflare_block(html: str, title: str) -> bool:
    low_title = (title or '').lower()
    low_html = (html or '').lower()
    if 'attention required' in low_title and 'cloudflare' in low_html:
        return True
    if 'just a moment' in low_title and ('cf-turnstile' in low_html or 'challenge-platform' in low_html):
        return True
    return False


def _is_facebook_hard_login_wall(page) -> bool:
    try:
        dialogs = page.locator('div[role="dialog"]')
        for idx in range(dialogs.count()):
            dialog = dialogs.nth(idx)
            if not dialog.is_visible():
                continue
            text = (dialog.inner_text(timeout=1500) or '').lower()
            if 'log in' in text or 'see more on facebook' in text or 'create new account' in text:
                close_btn = dialog.locator('[aria-label="Close"], [aria-label="close"]').first
                if close_btn.count() == 0 or not close_btn.is_visible():
                    return True
    except Exception:
        pass
    return False


def _dismiss_facebook_consent_and_banner(page) -> None:
    """Dismiss standard cookie consent and closable initial banner only (never bypass login walls)."""
    for label in ('Decline optional cookies', 'Allow essential and optional cookies', 'Only allow essential cookies'):
        try:
            btn = page.get_by_role('button', name=label).first
            if btn.count() > 0 and btn.is_visible():
                btn.click(timeout=3000)
                page.wait_for_timeout(1200)
                break
        except Exception:
            continue

    try:
        dialogs = page.locator('div[role="dialog"]')
        for idx in range(dialogs.count()):
            dialog = dialogs.nth(idx)
            if not dialog.is_visible():
                continue
            close_btn = dialog.locator('[aria-label="Close"], [aria-label="close"]').first
            if close_btn.count() > 0 and close_btn.is_visible():
                close_btn.click(timeout=2000)
                page.wait_for_timeout(800)
    except Exception:
        pass


def normalize_cookie_entries(raw_payload: Any) -> list[dict[str, Any]]:
    """Normalize Cookie-Editor array or Playwright storage_state dict into Playwright cookies."""
    if isinstance(raw_payload, dict) and isinstance(raw_payload.get('cookies'), list):
        items = raw_payload['cookies']
    elif isinstance(raw_payload, list):
        items = raw_payload
    else:
        return []

    same_site_map = {
        'no_restriction': 'None',
        'none': 'None',
        'lax': 'Lax',
        'strict': 'Strict',
    }
    normalized: list[dict[str, Any]] = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        name = entry.get('name')
        value = entry.get('value')
        domain = entry.get('domain')
        if not name or value is None or not domain:
            continue
        cookie: dict[str, Any] = {
            'name': str(name),
            'value': str(value),
            'domain': str(domain),
            'path': str(entry.get('path') or '/'),
            'httpOnly': bool(entry.get('httpOnly', False)),
            'secure': bool(entry.get('secure', True)),
        }
        raw_exp = entry.get('expires', entry.get('expirationDate'))
        if isinstance(raw_exp, (int, float)) and raw_exp > 0:
            cookie['expires'] = float(raw_exp)
        raw_ss = str(entry.get('sameSite') or '').strip().lower()
        if raw_ss in same_site_map:
            cookie['sameSite'] = same_site_map[raw_ss]
        normalized.append(cookie)
    return normalized


def _load_facebook_cookies(context, cookies_file: Path = FACEBOOK_COOKIES_FILE) -> int:
    if not cookies_file.is_file():
        return 0
    try:
        payload = json.loads(cookies_file.read_text(encoding='utf-8'))
        cookies = normalize_cookie_entries(payload)
        if cookies:
            context.add_cookies(cookies)
            logger.info('Loaded %d Facebook cookies from %s', len(cookies), cookies_file)
        return len(cookies)
    except Exception as exc:
        logger.warning('Could not load Facebook cookies from %s: %s', cookies_file, exc)
        return 0


def _save_facebook_cookies(context, cookies_file: Path = FACEBOOK_COOKIES_FILE) -> None:
    try:
        cookies = context.cookies(['https://www.facebook.com'])
        names = {c.get('name') for c in cookies if isinstance(c, dict)}
        if cookies_file.is_file() or ('c_user' in names and 'xs' in names):
            cookies_file.parent.mkdir(parents=True, exist_ok=True)
            cookies_file.write_text(json.dumps(cookies, indent=2), encoding='utf-8')
            os.chmod(cookies_file, 0o600)
    except Exception as exc:
        logger.warning('Could not persist Facebook cookies to %s: %s', cookies_file, exc)


def _open_camoufox():
    from camoufox.sync_api import Camoufox

    CAMOUFOX_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(CAMOUFOX_PROFILE_DIR, 0o700)
    headless_mode: Any = 'virtual' if shutil.which('Xvfb') else True
    return Camoufox(
        headless=headless_mode,
        humanize=True,
        persistent_context=True,
        user_data_dir=str(CAMOUFOX_PROFILE_DIR),
    )


def scrape_fulltime_team(page, team_cfg: dict[str, Any]) -> dict[str, Any]:
    logger.info('Fetching FA Full-Time page for %s (%s)', team_cfg['label'], team_cfg['url'])
    page.goto(team_cfg['url'], wait_until='domcontentloaded', timeout=45000)
    try:
        page.wait_for_selector('.results-table table, .fixtures-table table', timeout=25000)
    except Exception:
        pass

    html = page.content()
    title = page.title()
    if _is_cloudflare_block(html, title):
        raise RuntimeError(f'Cloudflare challenge/block encountered on {team_cfg["url"]} (title={title!r})')

    parsed = parse_fulltime_team_html(html, team_cfg)
    if not parsed['results'] and not parsed['fixtures']:
        logger.warning('No rows parsed for %s; page title=%r', team_cfg['label'], title)
    else:
        logger.info(
            'Parsed %s: %d results, %d fixtures',
            team_cfg['label'], len(parsed['results']), len(parsed['fixtures']),
        )
    return parsed


def _collect_dom_fallback_posts(page, existing_posts: list[dict[str, Any]]) -> None:
    """Inspect visible public article elements for photo links or image URLs missed in JSON."""
    try:
        articles = page.locator('[role="article"]').all()
    except Exception:
        return
    for idx, article in enumerate(articles[:5]):
        try:
            text = _clean_ws(article.inner_text(timeout=1500))
            if not text:
                continue
            links = [clean_facebook_url(a.get_attribute('href')) for a in article.locator('a[href*="/posts/"]').all()[:3]]
            links = [u for u in links if u]
            imgs = []
            for img in article.locator('img[src*="scontent"], img[src*="fbcdn"]').all():
                src = img.get_attribute('src') or ''
                alt = img.get_attribute('alt') or ''
                box = img.bounding_box()
                if box and box.get('width', 0) >= 180:
                    imgs.append({'photo_id': hashlib.sha256(src.encode()).hexdigest()[:12], 'url': src, 'alt': alt})
            # Attach any discovered permalinks / DOM images to matching parsed post
            for post in existing_posts:
                snippet = post['raw_text'][:60].lower()
                if snippet and snippet[:30] in text.lower():
                    if links and post['permalink'] == FACEBOOK_PAGE_URL:
                        post['permalink'] = links[0]
                    known_ids = {c['photo_id'] for c in post['image_candidates']}
                    for im in imgs:
                        if im['photo_id'] not in known_ids and not any(c['url'] == im['url'] for c in post['image_candidates']):
                            post['image_candidates'].append(im)
                    break
        except Exception:
            continue


def _download_post_images(page, post: dict[str, Any], uploads_dir: Path) -> list[dict[str, str]]:
    saved: list[dict[str, str]] = []
    seen_paths: set[str] = set()
    for candidate in post.get('image_candidates', []):
        url = candidate.get('url') or ''
        if not url:
            continue
        raw = None
        try:
            resp = page.context.request.get(url, timeout=20000)
            if resp.ok:
                raw = resp.body()
        except Exception:
            raw = None
        if not raw:
            try:
                import requests as req
                r = req.get(url, timeout=15)
                if r.ok:
                    raw = r.content
            except Exception:
                raw = None
        if not raw:
            continue
        local_path = save_normalized_image(raw, candidate.get('photo_id') or url, uploads_dir=uploads_dir)
        if local_path and local_path not in seen_paths:
            seen_paths.add(local_path)
            saved.append({'url': local_path, 'alt': candidate.get('alt', '')})
    return saved


def scrape_facebook_page(page, uploads_dir: Path = FOOTBALL_UPLOADS_DIR, max_posts: int = 6) -> tuple[list[dict[str, Any]], str | None]:
    logger.info('Fetching public Facebook page %s', FACEBOOK_PAGE_URL)
    page.goto(FACEBOOK_PAGE_URL, wait_until='domcontentloaded', timeout=45000)
    page.wait_for_timeout(3000)
    _dismiss_facebook_consent_and_banner(page)
    page.wait_for_timeout(1500)

    if _is_facebook_hard_login_wall(page):
        return [], 'Facebook displayed a non-dismissible login wall before showing public posts.'

    posts = extract_facebook_posts_from_html(page.content(), FACEBOOK_PAGE_URL)
    _collect_dom_fallback_posts(page, posts)

    if not posts:
        return [], 'No public Facebook posts could be extracted from the page.'

    # Visit up to 2 recent post permalinks if text looks truncated or lacks images
    enriched = 0
    for post in posts[:3]:
        if enriched >= 2:
            break
        permalink = post.get('permalink') or ''
        if not permalink or permalink == FACEBOOK_PAGE_URL:
            continue
        needs_detail = post['raw_text'].endswith('...') or post['raw_text'].endswith('…') or not post['image_candidates']
        if not needs_detail:
            continue
        try:
            page.goto(permalink, wait_until='domcontentloaded', timeout=35000)
            page.wait_for_timeout(2500)
            _dismiss_facebook_consent_and_banner(page)
            if _is_facebook_hard_login_wall(page):
                logger.info('Facebook permalink %s showed login wall; keeping feed copy', permalink)
                break
            detail_posts = extract_facebook_posts_from_html(page.content(), permalink)
            for dp in detail_posts:
                if dp['post_id'] == post['post_id'] or dp['permalink'] == permalink or dp['raw_text'][:40] == post['raw_text'][:40]:
                    if len(dp['raw_text']) > len(post['raw_text']):
                        post['raw_text'] = dp['raw_text']
                        post['writeup'] = dp['writeup']
                    seen = {c['photo_id'] for c in post['image_candidates']}
                    for c in dp['image_candidates']:
                        if c['photo_id'] not in seen:
                            post['image_candidates'].append(c)
                            seen.add(c['photo_id'])
                    break
            enriched += 1
        except Exception as exc:
            logger.warning('Could not inspect Facebook post permalink %s: %s', permalink, exc)

    kept = posts[:max_posts]
    for post in kept:
        post['images'] = _download_post_images(page, post, uploads_dir=uploads_dir)
        post.pop('image_candidates', None)

    logger.info('Extracted %d Facebook posts (%d with images)', len(kept), sum(1 for p in kept if p['images']))
    return kept, None


def scrape_all() -> dict[str, Any]:
    lock_path = CAMOUFOX_PROFILE_DIR.parent / '.football_scraper.lock'
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, 'w') as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        return _scrape_all_locked()


def _scrape_all_locked() -> dict[str, Any]:
    teams: dict[str, Any] = {}
    fb_posts: list[dict[str, Any]] | None = None
    errors: list[str] = []

    with _open_camoufox() as context:
        _load_facebook_cookies(context)
        page = context.pages[0] if context.pages else context.new_page()
        for key, cfg in FULLTIME_TEAMS.items():
            try:
                teams[key] = scrape_fulltime_team(page, cfg)
            except Exception as exc:
                logger.error('Failed scraping %s: %s', cfg['label'], exc)
                errors.append(f'{cfg["label"]}: {exc}')
                teams[key] = {
                    'team_id': cfg['team_id'],
                    'label': cfg['label'],
                    'team_name': cfg['default_name'],
                    'league_name': cfg['default_league'],
                    'url': cfg['url'],
                    'error': str(exc),
                }

        try:
            posts, fb_err = scrape_facebook_page(page)
            if fb_err:
                errors.append(f'Facebook: {fb_err}')
                logger.warning('Facebook scrape note: %s', fb_err)
                if posts:
                    fb_posts = posts
            else:
                fb_posts = posts
        except Exception as exc:
            logger.error('Failed scraping Facebook page: %s', exc)
            errors.append(f'Facebook: {exc}')
        finally:
            _save_facebook_cookies(context)

    return {
        'teams': teams,
        'facebook_posts': fb_posts,
        'errors': errors,
    }


def scrape_to_database(*, clear_refresh: bool = True) -> bool:
    logger.info('Starting football & Facebook scrape to PostgreSQL...')
    try:
        outcome = scrape_all()
        errors = outcome['errors']
        success = len(errors) == 0
        error_msg = '; '.join(errors) if errors else None
        with SessionLocal() as db:
            FootballScrapedData.update_from_scrape(
                db,
                teams=outcome['teams'],
                facebook_posts=outcome['facebook_posts'],
                success=success,
                error_message=error_msg,
                clear_refresh=clear_refresh,
            )
        if success:
            logger.info('Football & Facebook scrape saved to database successfully')
        else:
            logger.warning('Football & Facebook scrape finished with partial errors: %s', error_msg)
        return success
    except Exception as exc:
        logger.error('Football scrape failed fatally: %s', exc, exc_info=True)
        try:
            with SessionLocal() as db:
                FootballScrapedData.update_from_scrape(
                    db,
                    success=False,
                    error_message=str(exc),
                    clear_refresh=clear_refresh,
                )
        except Exception:
            logger.exception('Also failed recording scrape error to database')
        return False


def _refresh_requested() -> bool:
    try:
        with SessionLocal() as db:
            row = db.query(FootballScrapedData).filter(FootballScrapedData.id == 1).first()
            return bool(row and row.refresh_requested_at is not None)
    except Exception:
        return False


def run_daemon(interval_hours: float = 6.0) -> None:
    logger.info('=' * 60)
    logger.info('WOVCC Football & Facebook Scraper - Daemon Mode')
    logger.info('Interval: %.2f hours | Checking refresh requests every 15s', interval_hours)
    logger.info('=' * 60)

    scrape_to_database(clear_refresh=True)
    last_run = time.monotonic()
    interval_seconds = max(60.0, interval_hours * 3600.0)

    try:
        while True:
            time.sleep(15)
            elapsed = time.monotonic() - last_run
            if _refresh_requested():
                logger.info('On-demand football refresh requested via admin studio')
                scrape_to_database(clear_refresh=True)
                last_run = time.monotonic()
            elif elapsed >= interval_seconds:
                logger.info('Running scheduled football & Facebook scrape...')
                scrape_to_database(clear_refresh=True)
                last_run = time.monotonic()
    except KeyboardInterrupt:
        logger.info('Football scraper daemon stopped by user')


if __name__ == '__main__':
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    )
    parser = argparse.ArgumentParser(description='WOVCC Football & Facebook Scraper')
    parser.add_argument('--daemon', action='store_true', help='Run continuously in daemon mode')
    parser.add_argument('--db', action='store_true', help='Run once and save to database')
    parser.add_argument('--json', action='store_true', help='Run once and print JSON to stdout')
    parser.add_argument('--interval', type=float, default=6.0, help='Scrape interval in hours (default: 6)')
    args = parser.parse_args()

    if args.daemon:
        run_daemon(interval_hours=args.interval)
    elif args.db:
        ok = scrape_to_database(clear_refresh=True)
        sys.exit(0 if ok else 1)
    elif args.json:
        print(json.dumps(scrape_all(), indent=2, default=str))
    else:
        ok = scrape_to_database(clear_refresh=True)
        sys.exit(0 if ok else 1)

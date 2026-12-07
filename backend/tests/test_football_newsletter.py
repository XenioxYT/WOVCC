"""Unit & integration tests for FA Full-Time scraping, @JokerWickFC writeup parsing, and newsletter rendering."""

import io
import json
import os
from datetime import date, datetime, timezone
from pathlib import Path

os.environ.setdefault('JWT_SECRET_KEY', 'newsletter-tests-only-secret')

import pytest
from flask import Flask
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import database
import football_scraper as fb_scraper
import newsletter_audience as audience
import newsletter_service as service
import routes_api_newsletter as routes
from auth import generate_token
from database import Base, FootballScrapedData, User
from email_config import EmailConfig
from newsletter_content import default_document, validate_document


SAMPLE_WOV45_HTML = """
<html>
<header><h1>The Wragg Football League</h1></header>
<main>
  <h1>Wickersley Old Village Veterans Over 45'</h1>
  <div class="tab-1">
    <div class="results-table table-scroll">
      <table><tbody>
        <tr>
          <td>L</td>
          <td><span class="spacer-right">21/11/26</span> <span class="color-dark-grey">00:00</span></td>
          <td class="home-team right"><a href="/displayFixture.html?id=31077220">Wickersley Old Village Veterans Over 45'</a></td>
          <td class="team-logo"></td>
          <td class="score"><a href="/displayFixture.html?id=31077220">0 - 3</a></td>
          <td class="team-logo"></td>
          <td class="road-team left"><a href="/displayFixture.html?id=31077220">Elsecar Dynamoes Veterans O45's</a></td>
          <td></td>
        </tr>
      </tbody></table>
    </div>
    <div class="fixtures-table table-scroll">
      <table><tbody>
        <tr>
          <td>L</td>
          <td><span class="spacer-right">28/11/26</span> <span class="color-dark-grey">00:00</span></td>
          <td class="home-team right"><a href="/displayFixture.html?id=31077383">Sheffield FC Veterans Over 45s</a></td>
          <td class="team-logo"></td>
          <td class="score">VS</td>
          <td class="team-logo"></td>
          <td class="road-team left"><a href="/displayFixture.html?id=31077383">Wickersley Old Village Veterans Over 45'</a></td>
          <td class="left">BASLOW SPORTS FIELD</td>
        </tr>
      </tbody></table>
    </div>
  </div>
</main>
</html>
"""

SAMPLE_SUNDAY_HTML = """
<html>
<header><h1>Blades Super Draw Sunday Sports League</h1></header>
<main>
  <h1>Wickersley CC</h1>
  <div class="tab-1">
    <div class="results-table table-scroll">
      <table><tbody>
        <tr>
          <td>L</td>
          <td><span class="spacer-right">22/11/26</span> <span class="color-dark-grey">11:00</span></td>
          <td class="home-team right"><a href="/displayFixture.html?id=31096482">Eckington MW</a></td>
          <td class="team-logo"></td>
          <td class="score"><a href="/displayFixture.html?id=31096482">1 - 2</a></td>
          <td class="team-logo"></td>
          <td class="road-team left"><a href="/displayFixture.html?id=31096482">Wickersley CC</a></td>
          <td></td>
        </tr>
        <tr>
          <td><span>CC</span></td>
          <td><span class="spacer-right">15/11/26</span> <span class="color-dark-grey">10:30</span></td>
          <td class="home-team right"><a href="/displayCountyFixture.html?id=31041400">Wickersley CC</a></td>
          <td class="team-logo"></td>
          <td class="score"><a href="/displayCountyFixture.html?id=31041400">P - P</a></td>
          <td class="team-logo"></td>
          <td class="road-team left"><a href="/displayCountyFixture.html?id=31041400">Rivals FC</a></td>
          <td>Home Walkover</td>
        </tr>
      </tbody></table>
    </div>
    <div class="fixtures-table table-scroll">
      <table><tbody>
        <tr>
          <td>L</td>
          <td><span class="spacer-right">29/11/26</span> <span class="color-dark-grey">11:00</span></td>
          <td class="home-team right"><a href="/displayFixture.html?id=31096500">Wickersley CC</a></td>
          <td class="team-logo"></td>
          <td class="score">VS</td>
          <td class="team-logo"></td>
          <td class="road-team left"><a href="/displayFixture.html?id=31096500">WB Sixers</a></td>
          <td class="left">BOB MASON RECREATION GROUNDS</td>
        </tr>
      </tbody></table>
    </div>
  </div>
</main>
</html>
"""

SAMPLE_WRITEUP = """BSDPL Result
Eckington MW FC 1 - 2 Wickersley CC
Had to dig deep the boys today in another proper battling performance where we just about deserved the 3 points
We started miles off it in all areas of the pitch. HT 1-1
After a chat at HT we hammered home the winner late on. FT 1-2
MOM: Will Race Covered every blade of grass, broke up play well.
Thanks to our home Wickersley OVCC as always for our pie and peas after
And massive shout out to our sponsors as always please give their pages a follow #thebest
Pristine Building Solutions LTD
DPAutos Daz
#UTCC
"""


@pytest.fixture
def football_app(monkeypatch, tmp_path):
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)
    for mod in (database, audience, service, routes):
        monkeypatch.setattr(mod, 'SessionLocal', factory)
    monkeypatch.setattr(service, 'engine', engine)
    monkeypatch.setattr(EmailConfig, 'is_configured', classmethod(lambda cls: True))
    with factory() as db:
        admin = User(name='Admin', email='admin@example.com', password_hash='unused', is_admin=True)
        db.add(admin)
        db.flush()
        admin_id = admin.id
        service.get_settings(db)
        db.commit()
    app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / 'templates'))
    app.config['TESTING'] = True
    app.register_blueprint(routes.newsletter_bp)
    headers = {
        'Authorization': 'Bearer ' + generate_token(admin_id, 'admin@example.com')['access_token'],
        'X-Newsletter-Admin': '1',
    }
    yield {'db': factory, 'client': app.test_client(), 'headers': headers, 'tmp_path': tmp_path}
    engine.dispose()


def test_parse_fulltime_wov45_and_sunday():
    wov = fb_scraper.parse_fulltime_team_html(SAMPLE_WOV45_HTML, fb_scraper.FULLTIME_TEAMS['wov_45s'])
    assert wov['league_name'] == 'The Wragg Football League'
    assert len(wov['results']) == 1
    res = wov['results'][0]
    assert res['date_iso'] == '2026-11-21'
    assert res['time'] == ''  # 00:00 normalized away
    assert res['home_score'] == 0 and res['away_score'] == 3
    assert res['is_loss'] is True and res['is_win'] is False
    assert res['competition'] == 'League'
    assert len(wov['fixtures']) == 1
    assert wov['fixtures'][0]['venue'] == 'Baslow Sports Field'

    sun = fb_scraper.parse_fulltime_team_html(SAMPLE_SUNDAY_HTML, fb_scraper.FULLTIME_TEAMS['wickersley_cc_fc'])
    assert sun['league_name'] == 'Blades Super Draw Sunday Sports League'
    assert sun['results'][0]['is_win'] is True
    assert sun['results'][0]['time'] == '11:00'
    assert sun['results'][1]['competition'] == 'County Cup'
    assert sun['results'][1]['is_win'] is True  # Home Walkover
    assert sun['fixtures'][0]['venue'] == 'Bob Mason Recreation Grounds'


def test_parse_facebook_writeup_and_clean_url():
    mentions = [
        {'name': 'Pristine Building Solutions LTD', 'url': 'https://www.facebook.com/PristineBuilding?__cft__[0]=abc&__tn__=-]K-R'},
        {'name': 'DPAutos Daz', 'url': 'https://www.facebook.com/dpautos.daz?__cft__[0]=xyz'},
    ]
    parsed = fb_scraper.parse_facebook_writeup(SAMPLE_WRITEUP, mentions=mentions)
    assert parsed['headline'] == 'BSDPL Result'
    assert parsed['scoreline'] == 'Eckington MW FC 1 - 2 Wickersley CC'
    assert parsed['parsed_home_score'] == 1 and parsed['parsed_away_score'] == 2
    assert len(parsed['paragraphs']) == 3
    assert parsed['mom'].startswith('Will Race')
    assert 'pie and peas' in parsed['clubhouse_note']
    assert parsed['sponsors'] == [
        {'name': 'Pristine Building Solutions LTD', 'url': 'https://www.facebook.com/PristineBuilding'},
        {'name': 'DPAutos Daz', 'url': 'https://www.facebook.com/dpautos.daz'},
    ]
    assert parsed['is_match_report'] is True


def test_extract_facebook_posts_from_relay_json():
    ts = int(datetime(2026, 11, 22, 16, 0, tzinfo=timezone.utc).timestamp())
    relay = {
        'require': [[{
            'comet_sections': {
                'content': {
                    'story': {
                        'post_id': '1123197060506973',
                        'wwwURL': 'https://www.facebook.com/JokerWickFC/posts/pfbid02test?__cft__[0]=secret',
                        'creation_time': ts,
                        'message': {
                            'text': SAMPLE_WRITEUP,
                            'ranges': [
                                {'entity': {'name': 'Pristine Building Solutions LTD', 'url': 'https://www.facebook.com/PristineBuilding?__cft__[0]=z'}},
                            ],
                        },
                        'attachments': [{
                            'all_subattachments': {
                                'nodes': [
                                    {'media': {'id': '111', 'accessibility_caption': 'Photo 1', 'image': {'uri': 'https://scontent.xx.fbcdn.net/v/photo1.jpg', 'width': 960, 'height': 720}}},
                                    {'media': {'id': '222', 'accessibility_caption': 'Photo 2', 'image': {'uri': 'https://scontent.xx.fbcdn.net/v/photo2.jpg', 'width': 960, 'height': 720}}},
                                ],
                            },
                        }],
                    }
                }
            }
        }]]
    }
    html = f'<html><script type="application/json">{json.dumps(relay)}</script></html>'
    posts = fb_scraper.extract_facebook_posts_from_html(html)
    assert len(posts) == 1
    assert posts[0]['permalink'] == 'https://www.facebook.com/JokerWickFC/posts/pfbid02test'
    assert posts[0]['date_iso'] == '2026-11-22'
    assert len(posts[0]['image_candidates']) == 2


def test_save_normalized_image_dedup(tmp_path):
    buf = io.BytesIO()
    Image.new('RGB', (800, 600), color=(26, 95, 95)).save(buf, format='PNG')
    raw = buf.getvalue()
    first = fb_scraper.save_normalized_image(raw, 'photo-123', uploads_dir=tmp_path)
    second = fb_scraper.save_normalized_image(raw, 'photo-123', uploads_dir=tmp_path)
    assert first == second
    assert first.startswith('/uploads/newsletter/football/fb-')
    assert (tmp_path / Path(first).name).is_file()


def test_render_newsletter_includes_football_sections_and_refresh_endpoint(football_app):
    wov = fb_scraper.parse_fulltime_team_html(SAMPLE_WOV45_HTML, fb_scraper.FULLTIME_TEAMS['wov_45s'])
    sun = fb_scraper.parse_fulltime_team_html(SAMPLE_SUNDAY_HTML, fb_scraper.FULLTIME_TEAMS['wickersley_cc_fc'])
    fb_post = {
        'post_id': '1123197060506973',
        'permalink': 'https://www.facebook.com/JokerWickFC/posts/pfbid02test',
        'date_iso': '2026-11-22',
        'raw_text': SAMPLE_WRITEUP,
        'writeup': fb_scraper.parse_facebook_writeup(SAMPLE_WRITEUP),
        'images': [
            {'url': 'https://wickersleycricket.com/uploads/newsletter/football/fb-a.jpg', 'alt': 'Celebration'},
            {'url': 'https://wickersleycricket.com/uploads/newsletter/football/fb-b.jpg', 'alt': 'Match action'},
        ],
    }

    with football_app['db']() as db:
        FootballScrapedData.update_from_scrape(
            db,
            teams={'wov_45s': wov, 'wickersley_cc_fc': sun},
            facebook_posts=[fb_post],
            success=True,
        )
        doc = validate_document(default_document())
        rendered = service.render_newsletter(db, doc, date(2026, 11, 24))
        assert rendered['counts']['football_wov_45s'] == 2  # 1 result + 1 fixture
        assert rendered['counts']['football_sunday_league'] == 2  # 1 result (days=7) + 1 fixture
        assert 'Elsecar Dynamoes' in rendered['html']
        assert 'Baslow Sports Field' in rendered['html']
        assert 'Will Race' in rendered['html']
        assert 'Man of the Match' in rendered['html']
        assert 'Pristine Building Solutions LTD' in rendered['html']
        assert 'fb-a.jpg' in rendered['html'] and 'fb-b.jpg' in rendered['html']
        assert 'WB Sixers' in rendered['html']

    resp = football_app['client'].post('/api/admin/newsletter/football/refresh', headers=football_app['headers'])
    assert resp.status_code == 200
    with football_app['db']() as db:
        row = db.get(FootballScrapedData, 1)
        assert row.refresh_requested_at is not None


def test_normalize_cookie_entries_formats():
    cookie_editor = [
        {
            'name': 'c_user',
            'value': '12345',
            'domain': '.facebook.com',
            'path': '/',
            'expirationDate': 1800000000.5,
            'httpOnly': False,
            'secure': True,
            'sameSite': 'no_restriction',
        },
        {'name': 'xs', 'value': 'abc', 'domain': '.facebook.com', 'httpOnly': True, 'sameSite': 'lax'},
        {'name': 'bad_no_domain', 'value': '1'},
    ]
    norm = fb_scraper.normalize_cookie_entries(cookie_editor)
    assert len(norm) == 2
    assert norm[0]['sameSite'] == 'None' and norm[0]['expires'] == 1800000000.5
    assert norm[1]['sameSite'] == 'Lax' and norm[1]['httpOnly'] is True

    storage_state = {'cookies': [{'name': 'sb', 'value': 'xyz', 'domain': '.facebook.com', 'sameSite': 'Strict'}]}
    norm2 = fb_scraper.normalize_cookie_entries(storage_state)
    assert len(norm2) == 1 and norm2[0]['sameSite'] == 'Strict'


def test_mojibake_and_relay_duplicate_collapsing():
    assert fb_scraper._clean_ws('West End Terriers FC Menâ€™s Over 45s') == 'West End Terriers FC Men’s Over 45s'
    ts = int(datetime(2026, 11, 22, 16, 0, tzinfo=timezone.utc).timestamp())
    relay = {
        'require': [
            [{
                'comet_sections': {
                    'content': {
                        'story': {
                            'post_id': '1123197060506973',
                            'wwwURL': 'https://www.facebook.com/JokerWickFC/posts/pfbid02dup',
                            'creation_time': ts,
                            'message': {'text': SAMPLE_WRITEUP},
                            'attachments': [{'media': {'id': '111', 'image': {'uri': 'https://scontent.xx.fbcdn.net/v/p1.jpg', 'width': 800, 'height': 600}}}],
                        }
                    }
                }
            }],
            [{
                'post_id': 'UzpfSTEwMDA4NDUwMDY4NzYwNDoxMTIzMTk3MDYwNTA2OTczOjExMjMxOTcwNjA1MDY5NzM=',
                'url': 'https://www.facebook.com/JokerWickFC/',
                'message': {'text': SAMPLE_WRITEUP},
                'attachments': [{'media': {'id': '222', 'image': {'uri': 'https://scontent.xx.fbcdn.net/v/p2.jpg', 'width': 800, 'height': 600}}}],
            }],
        ]
    }
    html = f'<html><script type="application/json">{json.dumps(relay)}</script></html>'
    posts = fb_scraper.extract_facebook_posts_from_html(html)
    assert len(posts) == 1
    assert posts[0]['post_id'] == '1123197060506973'
    assert posts[0]['date_iso'] == '2026-11-22'
    assert len(posts[0]['image_candidates']) == 2


def test_strict_edition_date_windows_and_fb_archive_merge(football_app):
    wov = fb_scraper.parse_fulltime_team_html(SAMPLE_WOV45_HTML, fb_scraper.FULLTIME_TEAMS['wov_45s'])
    sun = fb_scraper.parse_fulltime_team_html(SAMPLE_SUNDAY_HTML, fb_scraper.FULLTIME_TEAMS['wickersley_cc_fc'])
    old_post = {
        'post_id': '100',
        'permalink': 'https://www.facebook.com/JokerWickFC/posts/old',
        'creation_time': int(datetime(2026, 11, 15, 16, 0, tzinfo=timezone.utc).timestamp()),
        'date_iso': '2026-11-15',
        'raw_text': 'BSDPL Result\nWickersley CC 1 - 0 Hackenthorpe FC\nGreat win.',
        'writeup': fb_scraper.parse_facebook_writeup('BSDPL Result\nWickersley CC 1 - 0 Hackenthorpe FC\nGreat win.'),
        'images': [],
    }
    new_post = {
        'post_id': '200',
        'permalink': 'https://www.facebook.com/JokerWickFC/posts/new',
        'creation_time': int(datetime(2026, 11, 22, 16, 0, tzinfo=timezone.utc).timestamp()),
        'date_iso': '2026-11-22',
        'raw_text': SAMPLE_WRITEUP,
        'writeup': fb_scraper.parse_facebook_writeup(SAMPLE_WRITEUP),
        'images': [{'url': 'https://wickersleycricket.com/uploads/newsletter/football/fb-a.jpg', 'alt': 'Match'}],
    }

    with football_app['db']() as db:
        FootballScrapedData.update_from_scrape(db, teams={'wov_45s': wov, 'wickersley_cc_fc': sun}, facebook_posts=[old_post], success=True)
        FootballScrapedData.update_from_scrape(db, facebook_posts=[new_post], success=True)
        stored = db.get(FootballScrapedData, 1).to_dict()
        assert len(stored['facebook_posts']) == 2

        doc = validate_document(default_document())
        # Edition Nov 24: results in [Nov 17..Nov 24], fixtures in [Nov 24..Dec 01)
        rendered_nov24 = service.render_newsletter(db, doc, date(2026, 11, 24))
        assert rendered_nov24['counts']['football_wov_45s'] == 2
        assert rendered_nov24['counts']['football_sunday_league'] == 2
        assert 'Elsecar Dynamoes' in rendered_nov24['html']
        assert 'Sheffield FC Veterans' in rendered_nov24['html']
        assert 'Will Race' in rendered_nov24['html']
        assert 'WB Sixers' in rendered_nov24['html']
        assert 'fb-a.jpg' in rendered_nov24['html']

        # Edition Nov 30: results strictly in [Nov 23..Nov 30], fixtures in [Nov 30..Dec 07)
        rendered_nov30 = service.render_newsletter(db, doc, date(2026, 11, 30))
        assert 'Elsecar Dynamoes' not in rendered_nov30['html']
        assert 'Sheffield FC Veterans' not in rendered_nov30['html']


def test_walkover_ht_and_penalty_shootout_parsing():
    html = '''
    <html>
    <header><h1>The Wragg Football League</h1></header>
    <main>
      <h1>Wickersley Old Village Veterans Over 45'</h1>
      <div class="tab-1">
        <div class="results-table table-scroll">
          <table><tbody>
            <tr>
              <td>L</td>
              <td><span class="spacer-right">07/11/26</span> <span class="color-dark-grey">00:00</span></td>
              <td class="home-team right"><a href="/displayFixture.html?id=1">Wickersley Old Village Veterans Over 45'</a></td>
              <td class="team-logo"></td>
              <td class="score"><a href="/displayFixture.html?id=1">2 - 2 (Pens 4-2)</a></td>
              <td class="team-logo"></td>
              <td class="road-team left"><a href="/displayFixture.html?id=1">Elsecar Dynamoes Veterans O45's</a></td>
              <td></td>
            </tr>
            <tr>
              <td>L</td>
              <td><span class="spacer-right">01/11/26</span> <span class="color-dark-grey">11:00</span></td>
              <td class="home-team right"><a href="/displayFixture.html?id=2">Wickersley Old Village Veterans Over 45'</a></td>
              <td class="team-logo"></td>
              <td class="score"><a href="/displayFixture.html?id=2">H - W (HT 3-0)</a></td>
              <td class="team-logo"></td>
              <td class="road-team left"><a href="/displayFixture.html?id=2">Mosborough Reds</a></td>
              <td></td>
            </tr>
          </tbody></table>
        </div>
      </div>
    </main>
    </html>
    '''
    parsed = fb_scraper.parse_fulltime_team_html(html, fb_scraper.FULLTIME_TEAMS['wov_45s'])
    pens_res, hw_res = parsed['results']
    assert pens_res['home_score'] == 2 and pens_res['away_score'] == 2
    assert pens_res['score_text'] == '2 - 2'
    assert pens_res['is_win'] is True and pens_res['outcome'] == 'won'
    assert 'Pens 4-2' in pens_res['notes']

    assert hw_res['home_score'] is None and hw_res['away_score'] is None
    assert hw_res['score_text'] == 'H - W'
    assert hw_res['is_win'] is True and hw_res['outcome'] == 'won'
    assert 'HT 3-0' in hw_res['notes']


def test_delayed_5_day_facebook_post_and_custom_football_content(football_app):
    sun = fb_scraper.parse_fulltime_team_html(SAMPLE_SUNDAY_HTML, fb_scraper.FULLTIME_TEAMS['wickersley_cc_fc'])
    delayed_post = {
        'post_id': '300',
        'permalink': 'https://www.facebook.com/JokerWickFC/posts/delayed',
        'creation_time': int(datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc).timestamp()),
        'date_iso': '2026-11-27',
        'raw_text': SAMPLE_WRITEUP,
        'writeup': fb_scraper.parse_facebook_writeup(SAMPLE_WRITEUP),
        'images': [{'url': 'https://wickersleycricket.com/uploads/newsletter/football/fb-a.jpg', 'alt': 'Celebration'}],
    }

    with football_app['db']() as db:
        FootballScrapedData.update_from_scrape(
            db,
            teams={'wov_45s': {'results': [], 'fixtures': []}, 'wickersley_cc_fc': sun},
            facebook_posts=[delayed_post],
            success=True,
        )
        doc = default_document()
        for sec in doc['sections']:
            if sec['type'] == 'football_wov_45s':
                sec['custom_html'] = '<p><strong>WOV 45s 4 - 1 Sheffield FC</strong></p><p><img src="/uploads/newsletter/football/fb-a.jpg" width="100%" alt="Vets"></p>'
                sec['custom_only_when_empty'] = False
            if sec['type'] == 'football_sunday_league':
                sec['custom_html'] = '<p>Fallback note that should hide when FB writeup exists.</p>'
                sec['custom_only_when_empty'] = True
        doc = validate_document(doc)
        rendered = service.render_newsletter(db, doc, date(2026, 11, 27))
        # Delayed 5-day post attached to Nov 22 result without creating a second card
        assert rendered['counts']['football_sunday_league'] == 2
        assert 'Will Race' in rendered['html']
        assert 'Fallback note that should hide' not in rendered['html']
        # WOV 45s had zero scraped results/fixtures but renders because custom_html is present
        assert rendered['counts']['football_wov_45s'] == 1
        assert 'WOV 45s 4 - 1 Sheffield FC' in rendered['html']


def test_cancel_frees_run_key_and_zeroes_pending_and_future_nonbatch_schedules_ahead(football_app, monkeypatch):
    from datetime import timedelta
    from newsletter_analytics import campaign_metrics
    from database import NewsletterDelivery, NewsletterSubscriber

    sent_calls = []
    monkeypatch.setattr(EmailConfig, 'send_email', lambda *a, **k: sent_calls.append(a) or True)

    with football_app['db']() as db:
        sub = NewsletterSubscriber(email='fan@example.com', name='Fan', status='active', source='website')
        db.add(sub)
        db.flush()
        settings = service.get_settings(db)
        settings.batch_mode = False
        settings.daily_limit = 0
        settings.send_weekday = 0  # Monday
        settings.send_time = '14:00'
        db.commit()

        # Future Monday relative to utc_now
        now = service.utc_now()
        days_ahead = (0 - now.weekday()) % 7 or 7
        future_mon = now.date() + timedelta(days=days_ahead)

        c1 = service.queue_campaign(db, settings, default_document(), future_mon)
        db.commit()
        assert c1.scheduled_at > now
        # Must NOT send early
        service.process_campaign(db, c1, settings)
        assert len(sent_calls) == 0

    cancel_resp = football_app['client'].post(f'/api/admin/newsletter/campaigns/{c1.id}/cancel', headers=football_app['headers'])
    assert cancel_resp.status_code == 200

    with football_app['db']() as db:
        c1_after = db.get(service.NewsletterCampaign, c1.id)
        assert c1_after.status == 'cancelled'
        assert ':cancelled:' in c1_after.run_key
        assert campaign_metrics(db, c1_after)['pending'] == 0
        assert db.query(NewsletterDelivery).filter_by(campaign_id=c1.id, status='pending').count() == 0

        # Re-queueing the same future Monday must create a fresh campaign instead of returning cancelled c1
        settings = service.get_settings(db)
        c2 = service.queue_campaign(db, settings, default_document(), future_mon)
        db.commit()
        assert c2.id != c1.id
        assert c2.status == 'queued'

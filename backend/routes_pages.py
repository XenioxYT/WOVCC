"""
WOVCC Flask Application - Page Routes
Handles serving all HTML-rendered pages.

Route authentication/authorization overview:

- `/` (Home): Public
- `/login`: Public (login page)
- `/membership`: Requires login (member content)
- `/members`: Legacy page (kept for backwards compatibility)
- `/matches`: Public
- `/join`: Public
- `/join/activate`: Public (used after payment)
- `/join/cancel`: Public (used after payment cancellation)
- `/admin`: Requires admin authentication
- `/events`: Public
- `/events/<int:event_id>`: Public
- `/contact`: Public
 """

from flask import Blueprint, Response, render_template
from datetime import datetime, timedelta, timezone
import os
import logging
import re
from urllib.parse import quote
from xml.sax.saxutils import escape as xml_escape
from event_schema import build_event_structured_data

logger = logging.getLogger(__name__)
pages_bp = Blueprint('pages', __name__)


SERVICE_PAGES = {
    'senior-cricket-wickersley': {
        'title': 'Senior Cricket in Wickersley | WOVCC',
        'description': 'Senior cricket in Wickersley for players and supporters, with three WOVCC teams competing in the Yorkshire Cricket Southern Premier League.',
        'heading': 'Senior cricket in Wickersley',
        'subheading': 'Competitive cricket and a strong club community in South Yorkshire',
        'intro': 'Wickersley Old Village Cricket Club runs three senior teams competing in the Yorkshire Cricket Southern Premier League. Follow fixtures and results, or contact the club to ask about playing for WOVCC.',
        'service_type': 'Senior cricket club',
        'facts': ['Three senior teams', 'Championship, Division 1 and Division 5 cricket', 'Fixtures and results published through Play-Cricket'],
        'sections': [
            {'title': 'League cricket', 'body': 'Our senior teams compete across the Championship, Division 1 and Division 5 of the Yorkshire Cricket Southern Premier League.'},
            {'title': 'More than match day', 'body': 'WOVCC is a community club in Wickersley, with cricket, events and a clubhouse for members, players and supporters.'},
        ],
        'faqs': [
            {'question': 'Where does WOVCC senior cricket take place?', 'answer': 'Home cricket is played at Wickersley Old Village Cricket Club on Northfield Lane, Wickersley, Rotherham S66 2HL.'},
            {'question': 'How can I ask about playing senior cricket?', 'answer': 'Use the contact page and include your name, playing background and the best way to reach you.'},
        ],
        'cta_title': 'Ask about senior cricket',
        'cta_text': 'Contact the club about playing, volunteering or supporting a senior team.',
        'cta_href': '/contact',
        'cta_label': 'Contact WOVCC',
    },
    'womens-cricket-rotherham': {
        'title': "Women's Cricket in Rotherham | WOVCC",
        'description': "Women's cricket in Rotherham with WOVCC's Vixens teams competing in the Yorkshire Women's Cricket League across hardball and softball divisions.",
        'heading': "Women's cricket in Rotherham",
        'subheading': 'The Vixens: cricket for women and girls in the WOVCC community',
        'intro': "Wickersley Old Village Cricket Club's Vixens run three teams in the Yorkshire Women's Cricket League across hardball and softball divisions. Follow the fixtures, results and club events, or contact us to find out more.",
        'service_type': "Women's cricket club",
        'facts': ['Three Vixens teams', 'Hardball and softball divisions', "Yorkshire Women's Cricket League"],
        'sections': [
            {'title': 'A pathway into club cricket', 'body': 'The Vixens give women and girls a route into organised cricket within an established local club and a welcoming community.'},
            {'title': 'Follow the season', 'body': 'Check the Matches page for current fixtures and results, then contact WOVCC if you want to ask about training, playing or volunteering.'},
        ],
        'faqs': [
            {'question': 'What women’s cricket does WOVCC offer?', 'answer': "The Vixens field three teams in the Yorkshire Women's Cricket League across hardball and softball divisions."},
            {'question': 'How do I enquire about women’s cricket?', 'answer': 'Contact WOVCC with your age group, cricket experience and preferred contact details so the club can direct your enquiry.'},
        ],
        'cta_title': 'Join the Vixens community',
        'cta_text': 'Contact WOVCC to ask about women’s cricket, training and playing opportunities.',
        'cta_href': '/contact',
        'cta_label': 'Enquire about women’s cricket',
    },
    'junior-cricket-wickersley': {
        'title': 'Junior Cricket in Wickersley | WOVCC',
        'description': 'Junior cricket in Wickersley for U9, U11, U13, U15 and U18 teams, plus All Stars and Dynamos programmes at Wickersley Old Village Cricket Club.',
        'heading': 'Junior cricket in Wickersley',
        'subheading': 'A local cricket pathway for children and young players',
        'intro': 'WOVCC supports junior cricket across U9, U11, U13, U15 and U18 age groups, alongside All Stars and Dynamos programmes. It is a practical route for local families looking for cricket in Wickersley and Rotherham.',
        'service_type': 'Junior cricket programme',
        'facts': ['U9, U11, U13, U15 and U18 teams', 'All Stars and Dynamos programmes', 'Ben Jessop Junior Cricket League'],
        'sections': [
            {'title': 'Age-group cricket', 'body': 'Our junior teams play in the Ben Jessop Junior Cricket League across the established age groups from U9 to U18.'},
            {'title': 'Starting cricket', 'body': 'All Stars and Dynamos programmes give younger children a way to begin playing cricket, build confidence and become part of the club.'},
        ],
        'faqs': [
            {'question': 'Which junior age groups are available?', 'answer': 'WOVCC currently lists U9, U11, U13, U15 and U18 teams, as well as All Stars and Dynamos programmes.'},
            {'question': 'How can I ask about junior cricket?', 'answer': 'Contact the club with your child’s age and your preferred contact details. The club can confirm current availability and the right programme.'},
        ],
        'cta_title': 'Find the right junior programme',
        'cta_text': 'Contact WOVCC about junior cricket, All Stars and Dynamos availability.',
        'cta_href': '/contact',
        'cta_label': 'Ask about junior cricket',
    },
    'clubhouse-hire-wickersley': {
        'title': 'Clubhouse Hire in Wickersley | WOVCC',
        'description': 'Ask about clubhouse hire in Wickersley for private functions, celebrations and community events at Wickersley Old Village Cricket Club.',
        'heading': 'Clubhouse hire in Wickersley',
        'subheading': 'A local venue for private functions and celebrations',
        'intro': 'The WOVCC clubhouse on Northfield Lane is available for private functions and celebrations. Contact the club to discuss your date, event type, availability and current hire arrangements.',
        'service_type': 'Clubhouse hire',
        'facts': ['Northfield Lane, Wickersley', 'Suitable for private functions and celebrations', 'Enquiries handled directly by the club'],
        'sections': [
            {'title': 'A community venue', 'body': 'The clubhouse provides a local setting for parties, celebrations and other private gatherings, subject to availability.'},
            {'title': 'Ask for current details', 'body': 'Hire arrangements, availability and pricing can change. Contact WOVCC with your preferred date and event details for the current information.'},
        ],
        'faqs': [
            {'question': 'Where is the WOVCC clubhouse?', 'answer': 'Wickersley Old Village Cricket Club is on Northfield Lane, Wickersley, Rotherham S66 2HL.'},
            {'question': 'How do I enquire about clubhouse hire?', 'answer': 'Use the Contact page or call 01709 700536 with the date, type of function and approximate numbers.'},
        ],
        'cta_title': 'Check clubhouse availability',
        'cta_text': 'Tell the club what you are planning and ask about the current hire arrangements.',
        'cta_href': '/contact',
        'cta_label': 'Enquire about clubhouse hire',
    },
}

# Page routes
@pages_bp.route('/')
def index():
    """Home page with upcoming events for dynamic content"""
    from database import get_db, Event
    from time_utils import local_day_bounds
    
    upcoming_events = []
    today_events = []
    
    try:
        db = next(get_db())
        try:
            today_start, today_end = local_day_bounds()

            # Event.date represents the club-local calendar date. Keep all
            # events dated today in the Today section, then show future days
            # separately so the homepage never duplicates an event.
            today = db.query(Event).filter(
                Event.is_published == True,
                Event.date >= today_start,
                Event.date < today_end
            ).order_by(Event.date.asc()).limit(3).all()
            today_events = [e.to_dict(summary=True) for e in today]

            upcoming = db.query(Event).filter(
                Event.is_published == True,
                Event.date >= today_end
            ).order_by(Event.date.asc()).limit(3).all()
            upcoming_events = [e.to_dict(summary=True) for e in upcoming]
            
        finally:
            db.close()
    except Exception as e:
        logger.error(f"Error fetching events for homepage: {e}")
    
    return render_template(
        'index.html',
        upcoming_events=upcoming_events,
        today_events=today_events,
        homepage_events=(today_events + upcoming_events)[:3],
        has_upcoming_events=len(upcoming_events) > 0,
        has_today_events=len(today_events) > 0
    )


@pages_bp.route('/members')
def members():
    """Legacy members page - redirects to appropriate page"""
    # This route is kept for backwards compatibility
    # It redirects to login or membership based on context
    return render_template('members.html')


@pages_bp.route('/login')
def login():
    """Login page"""
    return render_template('login.html')


@pages_bp.route('/membership')
def membership():
    """Membership page - requires authentication"""
    return render_template('membership.html')


@pages_bp.route('/matches')
def matches():
    """Matches page with server-side data for SEO"""
    from routes_api_cricket import get_scraped_data
    
    # Get cricket data for SEO
    cricket_data = None
    teams = []
    fixtures_count = 0
    results_count = 0
    
    try:
        data = get_scraped_data()
        teams = data.get('teams', [])
        fixtures_count = len(data.get('fixtures', []))
        results_count = len(data.get('results', []))
        cricket_data = {
            'teams': teams,
            'fixtures_count': fixtures_count,
            'results_count': results_count,
            'last_updated': data.get('last_updated')
        }
    except Exception as e:
        logger.error(f"Error fetching cricket data for SEO: {e}")
    
    return render_template('matches.html', cricket_data=cricket_data, teams=teams)


@pages_bp.route('/join')
def join():
    """Join membership page"""
    return render_template('join.html')


def _render_service_page(slug):
    service = SERVICE_PAGES[slug]
    return render_template('service-page.html', service=service)


@pages_bp.route('/senior-cricket-wickersley')
def senior_cricket():
    """Dedicated landing page for WOVCC senior cricket."""
    return _render_service_page('senior-cricket-wickersley')


@pages_bp.route('/womens-cricket-rotherham')
def womens_cricket():
    """Dedicated landing page for WOVCC women's cricket."""
    return _render_service_page('womens-cricket-rotherham')


@pages_bp.route('/junior-cricket-wickersley')
def junior_cricket():
    """Dedicated landing page for WOVCC junior cricket."""
    return _render_service_page('junior-cricket-wickersley')


@pages_bp.route('/clubhouse-hire-wickersley')
def clubhouse_hire():
    """Dedicated landing page for clubhouse hire enquiries."""
    return _render_service_page('clubhouse-hire-wickersley')


@pages_bp.route('/join/activate')
def activate():
    """Account activation page after payment"""
    return render_template('activate.html')


@pages_bp.route('/join/cancel')
def cancel():
    """Payment cancellation page"""
    return render_template('cancel.html')


@pages_bp.route('/admin')
def admin():
    """Admin page - requires authentication"""
    return render_template('admin.html')


@pages_bp.route('/events')
def events():
    """Events page - SSR provides a small dataset for SEO schema.org only.
    The full paginated event list is loaded client-side via the /api/events endpoint.
    """
    from database import get_db, Event
    from time_utils import local_day_bounds

    upcoming_events = []
    past_events = []
    today_events = []
    upcoming_count = 0
    past_count = 0
    today_count = 0
    event_categories = []

    # SEO_LIMIT: Only embed this many events in the HTML for schema.org markup.
    # Keeping this small prevents the page from growing to hundreds of KB and
    # crashing nginx workers when proxy buffer limits are exceeded.
    SEO_LIMIT = 5

    try:
        db = next(get_db())
        try:
            today_start, today_end = local_day_bounds()

            # Use calendar-day boundaries rather than the current instant.
            # Events dated today are rendered server-side in the "Happening
            # Today" section so the page does not reflow when the client
            # hydrates; events from tomorrow on go to "Next at WOVCC".
            upcoming_query = db.query(Event).filter(
                Event.is_published == True,
                Event.date >= today_start
            )
            event_categories = sorted(
                {
                    row[0].strip()
                    for row in upcoming_query.with_entities(Event.category).distinct().all()
                    if row[0] and row[0].strip()
                },
                key=str.casefold
            )[:12]

            today_query = upcoming_query.filter(Event.date < today_end)
            today_count = today_query.count()
            today = today_query.order_by(Event.date.asc()).limit(SEO_LIMIT).all()
            today_events = [e.to_dict(summary=True) for e in today]

            future_query = upcoming_query.filter(Event.date >= today_end)
            upcoming_count = future_query.count()
            upcoming = future_query.order_by(Event.date.asc()).limit(SEO_LIMIT).all()
            upcoming_events = [e.to_dict(summary=True) for e in upcoming]

            past_query = db.query(Event).filter(
                Event.is_published == True,
                Event.date < today_start
            )
            past_count = past_query.count()
            past = past_query.order_by(Event.date.desc()).limit(SEO_LIMIT).all()
            past_events = [e.to_dict(summary=True) for e in past]

        finally:
            db.close()
    except Exception as e:
        logger.error(f"Error fetching events for SEO: {e}")

    # Combine for page-side data, but only upcoming events receive Event JSON-LD.
    all_events = today_events + upcoming_events + past_events
    site_base_url = os.environ.get('SITE_BASE_URL', 'https://wickersleycricket.com').rstrip('/')
    schema_events = [
        build_event_structured_data(event, site_base_url, include_context=False)
        for event in (today_events + upcoming_events)
    ]

    return render_template(
        'events.html',
        upcoming_events=upcoming_events,
        past_events=past_events,
        today_events=today_events,
        all_events=all_events,
        schema_events=schema_events,
        event_categories=event_categories,
        upcoming_count=upcoming_count,
        past_count=past_count,
        today_count=today_count
    )


@pages_bp.route('/events/<int:event_id>')
def event_detail_by_id(event_id):
    """
    Legacy route: Redirect numeric event IDs to SEO-friendly slug URLs.
    This preserves backward compatibility for old links and helps Google update its index.
    """
    from flask import redirect, url_for
    from database import get_db, Event
    
    try:
        db = next(get_db())
        try:
            event = db.query(Event).filter(Event.id == event_id).first()
            
            if event and event.slug:
                # 301 permanent redirect to slug URL (tells Google the new URL is canonical)
                return redirect(url_for('pages.event_detail', event_slug=event.slug), code=301)
            elif event:
                # Event exists but no slug yet - render page directly
                return _render_event_detail(event, event_id)
            else:
                # Event not found - return 404
                return render_template('event-detail.html', event_id=event_id, event=None, google_maps_api_key=''), 404
        finally:
            db.close()
    except Exception as e:
        logger.error(f"Error in event redirect for ID {event_id}: {e}")
        return render_template('event-detail.html', event_id=event_id, event=None, google_maps_api_key=''), 404


@pages_bp.route('/events/<event_slug>')
def event_detail(event_slug):
    """
    Primary route: SEO-friendly event detail page with slug URLs.
    Example: /events/christmas-party-dec-2024
    """
    from database import get_db, Event
    
    google_maps_api_key = os.environ.get('GOOGLE_MAPS_API_KEY', '')
    
    try:
        db = next(get_db())
        try:
            # Look up by slug
            event = db.query(Event).filter(
                Event.slug == event_slug,
                Event.is_published == True
            ).first()
            
            if event:
                return _render_event_detail(event, event.id, google_maps_api_key)
            else:
                # Event not found
                return render_template(
                    'event-detail.html',
                    event_id=None,
                    event=None,
                    google_maps_api_key=google_maps_api_key
                ), 404
        finally:
            db.close()
    except Exception as e:
        logger.error(f"Error fetching event by slug '{event_slug}' for SEO: {e}")
        return render_template(
            'event-detail.html',
            event_id=None,
            event=None,
            google_maps_api_key=google_maps_api_key
        ), 404


def _render_event_detail(event, event_id, google_maps_api_key=''):
    """Render event content server-side, then let JavaScript hydrate interactions."""
    from time_utils import calendar_date, local_today

    event_data = event.to_dict()
    event_data['user_interested'] = False
    today = local_today()
    stale_cutoff = today - timedelta(days=90)
    event_day = calendar_date(event.date)
    event_data['is_past'] = bool(event_day and event_day < today)
    last_changed = event.updated_at or event.created_at
    last_changed_day = calendar_date(last_changed)
    event_data['is_stale'] = bool(
        event_day
        and event_day < stale_cutoff
        and (last_changed_day or event_day) < stale_cutoff
    )
    event_schema = None
    if not event_data['is_past'] and not event_data['is_stale']:
        site_base_url = os.environ.get('SITE_BASE_URL', 'https://wickersleycricket.com').rstrip('/')
        event_schema = build_event_structured_data(event_data, site_base_url)

    if not google_maps_api_key:
        google_maps_api_key = os.environ.get('GOOGLE_MAPS_API_KEY', '')

    return render_template(
        'event-detail.html',
        event_id=event_id,
        event=event_data,
        event_schema=event_schema,
        google_maps_api_key=google_maps_api_key
    )


@pages_bp.route('/contact')
def contact():
    """Contact page"""
    return render_template('contact.html')


def _feed_timestamp(value):
    """Return an RFC 3339 timestamp for the Atom feed."""
    if value is None:
        value = datetime.now(timezone.utc)
    elif value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def _feed_text(value):
    """Collapse stored descriptions to safe plain text for Atom summaries."""
    return re.sub(r'\s+', ' ', (value or '').strip())


def _xml_attribute(value):
    """Escape XML text used inside a double-quoted attribute."""
    return xml_escape(str(value), {'"': '&quot;'})


@pages_bp.route('/feed.xml')
def feed():
    """Atom feed containing upcoming and recently updated club events."""
    from database import get_db, Event
    from time_utils import local_day_bounds

    base_url = os.environ.get('SITE_BASE_URL', 'https://wickersleycricket.com').rstrip('/')
    entries = []
    try:
        db = next(get_db())
        try:
            today_start, _today_end = local_day_bounds()
            recent_cutoff = today_start - timedelta(days=90)
            events = db.query(Event).filter(
                Event.is_published == True,
                (
                    (Event.date >= recent_cutoff)
                    | (Event.updated_at >= recent_cutoff)
                    | (Event.created_at >= recent_cutoff)
                )
            ).order_by(Event.date.asc()).limit(50).all()

            for event in events:
                identifier = quote(str(event.slug or event.id), safe='')
                event_url = f'{base_url}/events/{identifier}'
                title = _feed_text(event.title) or 'WOVCC event'
                summary = _feed_text(event.short_description) or title
                updated = event.updated_at or event.created_at or event.date
                entries.append(
                    '  <entry>\n'
                    f'    <title>{xml_escape(title)}</title>\n'
                    f'    <id>{xml_escape(event_url)}</id>\n'
                    f'    <link rel="alternate" href="{_xml_attribute(event_url)}" />\n'
                    f'    <updated>{_feed_timestamp(updated)}</updated>\n'
                    f'    <summary type="text">{xml_escape(summary)}</summary>\n'
                    '  </entry>'
                )
        finally:
            db.close()
    except Exception as exc:
        logger.error(f'Error building Atom feed: {exc}', exc_info=True)

    feed_updated = _feed_timestamp(datetime.now(timezone.utc))
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<feed xmlns="http://www.w3.org/2005/Atom">\n'
        '  <title>WOVCC news and events</title>\n'
        f'  <id>{xml_escape(base_url)}/</id>\n'
        f'  <link rel="alternate" href="{_xml_attribute(base_url)}/" />\n'
        f'  <link rel="self" href="{_xml_attribute(base_url)}/feed.xml" />\n'
        f'  <updated>{feed_updated}</updated>\n'
        '  <subtitle>News, fixtures and events from Wickersley Old Village Cricket Club.</subtitle>\n'
        + ('\n'.join(entries) + '\n' if entries else '')
        + '</feed>\n'
    )
    response = Response(xml, status=200, mimetype='application/atom+xml')
    response.cache_control.max_age = 300
    response.cache_control.public = True
    return response


@pages_bp.route('/privacy')
def privacy():
    """Privacy policy page"""
    return render_template('privacy.html')
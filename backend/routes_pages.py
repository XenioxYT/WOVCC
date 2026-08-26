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

from flask import Blueprint, render_template
import os
import logging

logger = logging.getLogger(__name__)
pages_bp = Blueprint('pages', __name__)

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
    upcoming_count = 0
    past_count = 0

    # SEO_LIMIT: Only embed this many events in the HTML for schema.org markup.
    # Keeping this small prevents the page from growing to hundreds of KB and
    # crashing nginx workers when proxy buffer limits are exceeded.
    SEO_LIMIT = 5

    try:
        db = next(get_db())
        try:
            today_start, _today_end = local_day_bounds()

            # Use calendar-day boundaries rather than the current instant.
            # Events dated today belong in the upcoming dataset all day.
            upcoming_query = db.query(Event).filter(
                Event.is_published == True,
                Event.date >= today_start
            )
            upcoming_count = upcoming_query.count()
            upcoming = upcoming_query.order_by(Event.date.asc()).limit(SEO_LIMIT).all()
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

    # Combine for schema.org (limited set)
    all_events = upcoming_events + past_events

    return render_template(
        'events.html',
        upcoming_events=upcoming_events,
        past_events=past_events,
        all_events=all_events,
        upcoming_count=upcoming_count,
        past_count=past_count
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
    event_data = event.to_dict()
    event_data['user_interested'] = False

    if not google_maps_api_key:
        google_maps_api_key = os.environ.get('GOOGLE_MAPS_API_KEY', '')

    return render_template(
        'event-detail.html',
        event_id=event_id,
        event=event_data,
        google_maps_api_key=google_maps_api_key
    )


@pages_bp.route('/contact')
def contact():
    """Contact page"""
    return render_template('contact.html')


@pages_bp.route('/privacy')
def privacy():
    """Privacy policy page"""
    return render_template('privacy.html')
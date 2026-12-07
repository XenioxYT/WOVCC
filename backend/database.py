"""
WOVCC Database Models and Connection
SQLite database for user management
"""

from sqlalchemy import create_engine, Column, Integer, String, Boolean, DateTime, Text, ForeignKey, Numeric, UniqueConstraint
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, relationship
from datetime import datetime, timezone
import os
import logging
import secrets

logger = logging.getLogger(__name__)

# Database configuration
DATABASE_URL = os.environ.get('DATABASE_URL', 'sqlite:///wovcc.db')
Base = declarative_base()

# Create engine
engine = create_engine(DATABASE_URL, connect_args={'check_same_thread': False} if 'sqlite' in DATABASE_URL else {})

# Create session factory
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class User(Base):
    """User model for authentication and membership"""
    __tablename__ = 'users'
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    email = Column(String(255), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    activation_token = Column(String(255), unique=True, index=True, nullable=True)  # Temporary token for first-time activation (cleared after use)
    membership_tier = Column(String(100), default='Social Member')
    is_member = Column(Boolean, default=True)
    is_admin = Column(Boolean, default=False)
    newsletter = Column(Boolean, default=False)
    stripe_customer_id = Column(String(255), nullable=True, index=True)
    payment_status = Column(String(50), default='pending')  # pending, active, expired, cancelled
    has_spouse_card = Column(Boolean, default=False)  # Whether user has purchased spouse card addon
    # Additional card holder details
    spouse_card_name = Column(String(255), nullable=True)
    spouse_card_email = Column(String(255), nullable=True)
    spouse_card_phone = Column(String(50), nullable=True)
    spouse_card_address_line1 = Column(String(255), nullable=True)
    spouse_card_address_line2 = Column(String(255), nullable=True)
    spouse_card_city = Column(String(100), nullable=True)
    spouse_card_postal_code = Column(String(50), nullable=True)
    spouse_card_country = Column(String(2), nullable=True)
    membership_start_date = Column(DateTime, nullable=True)  # When membership started
    membership_expiry_date = Column(DateTime, nullable=True)  # Legacy field; memberships no longer expire
    # Contact details captured via Stripe Checkout
    phone = Column(String(50), nullable=True)
    address_line1 = Column(String(255), nullable=True)
    address_line2 = Column(String(255), nullable=True)
    city = Column(String(100), nullable=True)
    postal_code = Column(String(50), nullable=True)
    country = Column(String(2), nullable=True)  # ISO country code from Stripe
    join_date = Column(DateTime, default=datetime.utcnow)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relationships
    created_events = relationship('Event', back_populates='creator', foreign_keys='Event.created_by_user_id')
    event_interests = relationship('EventInterest', back_populates='user', foreign_keys='EventInterest.user_id')
    membership = relationship(
        'Membership', back_populates='owner', uselist=False,
        cascade='all, delete-orphan', foreign_keys='Membership.owner_user_id'
    )
    recorded_membership_renewals = relationship(
        'MembershipRenewal', back_populates='recorded_by', foreign_keys='MembershipRenewal.recorded_by_user_id'
    )
    
    def to_dict(self, include_sensitive=False):
        """Convert user to dictionary, optionally excluding sensitive data"""
        data = {
            'id': self.id,
            'name': self.name,
            'email': self.email,
            'membership_tier': self.membership_tier,
            'is_member': self.is_member,
            'is_admin': self.is_admin,
            'newsletter': self.newsletter,
            'payment_status': self.payment_status,
            'has_spouse_card': self.has_spouse_card,
            'spouse_card_name': self.spouse_card_name,
            'spouse_card_email': self.spouse_card_email,
            'spouse_card_phone': self.spouse_card_phone,
            'spouse_card_address_line1': self.spouse_card_address_line1,
            'spouse_card_address_line2': self.spouse_card_address_line2,
            'spouse_card_city': self.spouse_card_city,
            'spouse_card_postal_code': self.spouse_card_postal_code,
            'spouse_card_country': self.spouse_card_country,
            'membership_start_date': self.membership_start_date.isoformat() if self.membership_start_date else None,
            'membership_expiry_date': self.membership_expiry_date.isoformat() if self.membership_expiry_date else None,
            'phone': self.phone,
            'address_line1': self.address_line1,
            'address_line2': self.address_line2,
            'city': self.city,
            'postal_code': self.postal_code,
            'country': self.country,
            'join_date': self.join_date.isoformat() if self.join_date else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
        
        if include_sensitive:
            data['stripe_customer_id'] = self.stripe_customer_id
        
        return data


class Membership(Base):
    """Canonical club membership entitlement (number-less, spouse flag lives on User)."""
    __tablename__ = 'memberships'

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, unique=True, index=True)
    tier = Column(String(100), nullable=False, default='Annual Member', server_default='Annual Member')
    # Memberships never expire online; state only represents an explicit pending/cancelled override.
    state = Column(String(32), nullable=False, default='active', server_default='active', index=True)
    valid_from = Column(DateTime, nullable=True)
    valid_until = Column(DateTime, nullable=True, index=True)  # Legacy field; kept null
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    owner = relationship('User', back_populates='membership', foreign_keys=[owner_user_id])
    renewals = relationship('MembershipRenewal', back_populates='membership', cascade='all, delete-orphan', order_by='MembershipRenewal.created_at')


class MembershipRenewal(Base):
    """Staff-recorded in-club renewal audit entry. Members cannot create these online."""
    __tablename__ = 'membership_renewals'

    id = Column(Integer, primary_key=True, index=True)
    membership_id = Column(Integer, ForeignKey('memberships.id', ondelete='CASCADE'), nullable=False, index=True)
    recorded_by_user_id = Column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True)
    source = Column(String(32), nullable=False, default='club', server_default='club')
    renewed_at = Column(DateTime, nullable=False)
    valid_until = Column(DateTime, nullable=False, index=True)
    note = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    membership = relationship('Membership', back_populates='renewals', foreign_keys=[membership_id])
    recorded_by = relationship('User', back_populates='recorded_membership_renewals', foreign_keys=[recorded_by_user_id])


class PendingRegistration(Base):
    """Temporary pending registration stored until payment completes"""
    __tablename__ = 'pending_registrations'

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    email = Column(String(255), index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    activation_token = Column(String(255), unique=True, index=True, nullable=False)  # Secure token for account activation
    newsletter = Column(Boolean, default=False)
    # Main member contact details (collected on signup form)
    phone = Column(String(50), nullable=True)
    address_line1 = Column(String(255), nullable=True)
    address_line2 = Column(String(255), nullable=True)
    city = Column(String(100), nullable=True)
    postal_code = Column(String(50), nullable=True)
    country = Column(String(2), nullable=True)
    include_spouse_card = Column(Boolean, default=False)  # Whether user wants spouse card addon
    # Additional card holder details
    spouse_card_name = Column(String(255), nullable=True)
    spouse_card_email = Column(String(255), nullable=True)
    spouse_card_phone = Column(String(50), nullable=True)
    spouse_card_address_line1 = Column(String(255), nullable=True)
    spouse_card_address_line2 = Column(String(255), nullable=True)
    spouse_card_city = Column(String(100), nullable=True)
    spouse_card_postal_code = Column(String(50), nullable=True)
    spouse_card_country = Column(String(2), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'email': self.email,
            'newsletter': self.newsletter,
            'phone': self.phone,
            'address_line1': self.address_line1,
            'address_line2': self.address_line2,
            'city': self.city,
            'postal_code': self.postal_code,
            'country': self.country,
            'include_spouse_card': self.include_spouse_card,
            'spouse_card_name': self.spouse_card_name,
            'spouse_card_email': self.spouse_card_email,
            'spouse_card_phone': self.spouse_card_phone,
            'spouse_card_address_line1': self.spouse_card_address_line1,
            'spouse_card_address_line2': self.spouse_card_address_line2,
            'spouse_card_city': self.spouse_card_city,
            'spouse_card_postal_code': self.spouse_card_postal_code,
            'spouse_card_country': self.spouse_card_country,
            'created_at': self.created_at.isoformat() if self.created_at else None
        }


class Event(Base):
    """Event model for club events"""
    __tablename__ = 'events'
    
    id = Column(Integer, primary_key=True, index=True)
    slug = Column(String(300), unique=True, index=True, nullable=True)  # SEO-friendly URL slug
    title = Column(String(255), nullable=False)
    short_description = Column(String(255), nullable=False)
    long_description = Column(Text, nullable=False)
    date = Column(DateTime, nullable=False, index=True)
    time = Column(String(50), nullable=True)
    image_url = Column(String(500), nullable=True)
    location = Column(String(255), nullable=True)
    category = Column(String(100), nullable=True, index=True)

    # Event lifecycle and optional Google Event metadata
    event_status = Column(String(32), nullable=False, default='scheduled', server_default='scheduled')
    status_note = Column(String(500), nullable=True)
    end_date = Column(DateTime, nullable=True)
    end_time = Column(String(50), nullable=True)
    performer_name = Column(String(255), nullable=True)
    offer_price = Column(Numeric(10, 2), nullable=True)
    offer_currency = Column(String(3), nullable=True)
    offer_url = Column(String(500), nullable=True)
    attendance_mode = Column(String(24), nullable=False, default='offline', server_default='offline')
    virtual_location_url = Column(String(500), nullable=True)
    
    # Football match fields (for TNT Sports-style auto-generated images)
    is_football_match = Column(Boolean, default=False, index=True)
    home_team = Column(String(100), nullable=True)
    away_team = Column(String(100), nullable=True)
    football_competition = Column(String(100), nullable=True)  # e.g., "FA Cup", "Champions League"
    
    # Recurring event fields
    is_recurring = Column(Boolean, default=False)
    recurrence_pattern = Column(String(50), nullable=True)  # 'daily', 'weekly', 'monthly'
    recurrence_end_date = Column(DateTime, nullable=True)
    parent_event_id = Column(Integer, ForeignKey('events.id'), nullable=True, index=True)  # For tracking recurring instances
    
    # Publishing and tracking
    is_published = Column(Boolean, default=False, index=True)
    interested_count = Column(Integer, default=0)
    
    # Metadata
    created_by_user_id = Column(Integer, ForeignKey('users.id'), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relationships
    creator = relationship('User', back_populates='created_events', foreign_keys=[created_by_user_id])
    interests = relationship('EventInterest', back_populates='event', cascade='all, delete-orphan')
    
    # Self-referential relationship for recurring events
    parent_event = relationship('Event', remote_side=[id], backref='recurring_instances')

    def _event_start_iso(self):
        """Return the event start in the club timezone for structured data."""
        from time_utils import event_start_iso
        return event_start_iso(self.date, self.time)

    def _event_end_iso(self):
        """Return the optional event end in the club timezone for structured data."""
        from time_utils import event_end_iso
        return event_end_iso(self.date, self.end_date, self.end_time)
    
    def to_dict(self, include_sensitive=False, summary=False):
        """Convert event to a public or administrative dictionary.

        Public event cards do not need the full Markdown body. Keeping that
        field out of list responses materially reduces HTML/API payloads while
        preserving the full shape for event detail and admin callers.
        """
        data = {
            'id': self.id,
            'slug': self.slug,
            'title': self.title,
            'short_description': self.short_description,
            'date': self.date.isoformat() if self.date else None,
            'start_datetime_iso': self._event_start_iso(),
            'end_datetime_iso': self._event_end_iso(),
            'date_display': self.date.strftime('%A, %d %B %Y') if self.date else None,
            'time': self.time,
            'end_date': self.end_date.isoformat() if self.end_date else None,
            'end_date_display': self.end_date.strftime('%A, %d %B %Y') if self.end_date else None,
            'end_time': self.end_time,
            'image_url': self.image_url,
            'location': self.location,
            'category': self.category,
            'event_status': self.event_status or 'scheduled',
            'status_note': self.status_note,
            'performer_name': self.performer_name,
            'offer_price': float(self.offer_price) if self.offer_price is not None else None,
            'offer_currency': self.offer_currency,
            'offer_url': self.offer_url,
            'attendance_mode': self.attendance_mode or 'offline',
            'virtual_location_url': self.virtual_location_url,
            'is_football_match': self.is_football_match,
            'home_team': self.home_team,
            'away_team': self.away_team,
            'football_competition': self.football_competition,
            'is_recurring': self.is_recurring,
            'recurrence_pattern': self.recurrence_pattern,
            'recurrence_end_date': self.recurrence_end_date.isoformat() if self.recurrence_end_date else None,
            'parent_event_id': self.parent_event_id,
            'is_published': self.is_published,
            'interested_count': self.interested_count,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }

        if not summary:
            data['long_description'] = self.long_description
        
        if include_sensitive:
            data['created_by_user_id'] = self.created_by_user_id
        
        return data


class EventInterest(Base):
    """Track which users are interested in which events"""
    __tablename__ = 'event_interests'
    
    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(Integer, ForeignKey('events.id'), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=True, index=True)  # Nullable for anonymous interest
    user_email = Column(String(255), nullable=True)  # For non-members
    user_name = Column(String(255), nullable=True)  # For non-members
    created_at = Column(DateTime, default=datetime.utcnow)
    
    # Relationships
    event = relationship('Event', back_populates='interests')
    user = relationship('User', back_populates='event_interests', foreign_keys=[user_id])
    
    def to_dict(self):
        """Convert event interest to dictionary"""
        return {
            'id': self.id,
            'event_id': self.event_id,
            'user_id': self.user_id,
            'user_email': self.user_email,
            'user_name': self.user_name,
            'created_at': self.created_at.isoformat() if self.created_at else None
        }


class ContentSnippet(Base):
    """Content snippets for CMS - editable text content on the site"""
    __tablename__ = 'content_snippets'
    
    key = Column(String(100), primary_key=True)  # e.g., 'homepage_welcome'
    content = Column(Text, nullable=False)  # The actual content
    description = Column(String(255), nullable=True)  # Description of what this snippet is for
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    def to_dict(self):
        """Convert content snippet to dictionary"""
        return {
            'key': self.key,
            'content': self.content,
            'description': self.description,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }


class Sponsor(Base):
    """Sponsor model for club sponsors displayed in footer"""
    __tablename__ = 'sponsors'
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    logo_url = Column(String(500), nullable=False)  # WebP image path
    website_url = Column(String(500), nullable=True)
    display_order = Column(Integer, default=0, index=True)  # Manual ordering (lower = first)
    is_active = Column(Boolean, default=True, index=True)  # Show/hide toggle
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    def to_dict(self):
        """Convert sponsor to dictionary"""
        return {
            'id': self.id,
            'name': self.name,
            'logo_url': self.logo_url,
            'website_url': self.website_url,
            'display_order': self.display_order,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }


class BeerImage(Base):
    """Beer image model for homepage carousel"""
    __tablename__ = 'beer_images'
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)  # Description/name of the beer image
    image_url = Column(String(500), nullable=False)  # WebP image path
    display_order = Column(Integer, default=0, index=True)  # Manual ordering (lower = first)
    is_active = Column(Boolean, default=True, index=True)  # Show/hide toggle
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    def to_dict(self):
        """Convert beer image to dictionary"""
        return {
            'id': self.id,
            'name': self.name,
            'image_url': self.image_url,
            'display_order': self.display_order,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }


class LiveConfig(Base):
    """Live match streaming configuration - stored in database for persistence across container restarts"""
    __tablename__ = 'live_config'
    
    id = Column(Integer, primary_key=True, default=1)  # Single row configuration
    is_live = Column(Boolean, default=False, nullable=False)
    livestream_url = Column(String(500), default='', nullable=False)
    selected_match_data = Column(Text, nullable=True)  # JSON string for match object
    last_updated = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    def to_dict(self):
        """Convert live config to dictionary"""
        import json
        selected_match = None
        if self.selected_match_data:
            try:
                selected_match = json.loads(self.selected_match_data)
            except json.JSONDecodeError:
                selected_match = None
        
        return {
            'is_live': self.is_live,
            'livestream_url': self.livestream_url,
            'selected_match': selected_match,
            'last_updated': self.last_updated.isoformat() if self.last_updated else None
        }
    
    @classmethod
    def from_dict(cls, data):
        """Create or update from dictionary"""
        import json
        selected_match_data = None
        if data.get('selected_match'):
            selected_match_data = json.dumps(data['selected_match'])
        
        return cls(
            id=1,  # Always use id=1 for single-row config
            is_live=data.get('is_live', False),
            livestream_url=data.get('livestream_url', ''),
            selected_match_data=selected_match_data
        )


class ScrapedData(Base):
    """
    Cached cricket data from Play-Cricket scraper.
    Stored in database for persistence across container restarts.
    Implements stale-while-revalidate pattern: old data is preserved if scraper fails.
    """
    __tablename__ = 'scraped_data'
    
    id = Column(Integer, primary_key=True, default=1)  # Single row for all data
    teams_data = Column(Text, nullable=True)  # JSON array of teams
    fixtures_data = Column(Text, nullable=True)  # JSON array of fixtures
    results_data = Column(Text, nullable=True)  # JSON array of results
    last_updated = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    last_scrape_success = Column(Boolean, default=True)  # Track if last scrape was successful
    scrape_error_message = Column(Text, nullable=True)  # Store error message if scrape failed
    
    def to_dict(self):
        """Convert scraped data to dictionary format matching the old JSON file structure"""
        import json
        
        teams = []
        fixtures = []
        results = []
        
        if self.teams_data:
            try:
                teams = json.loads(self.teams_data)
            except json.JSONDecodeError:
                pass
        
        if self.fixtures_data:
            try:
                fixtures = json.loads(self.fixtures_data)
            except json.JSONDecodeError:
                pass
        
        if self.results_data:
            try:
                results = json.loads(self.results_data)
            except json.JSONDecodeError:
                pass
        
        return {
            'teams': teams,
            'fixtures': fixtures,
            'results': results,
            'last_updated': self.last_updated.isoformat() if self.last_updated else None,
            'last_scrape_success': self.last_scrape_success,
            'scrape_error_message': self.scrape_error_message
        }
    
    @classmethod
    def update_from_scrape(cls, db_session, teams=None, fixtures=None, results=None, 
                           success=True, error_message=None):
        """
        Update scraped data in database with stale-while-revalidate logic.
        If scrape failed, keeps old data and logs the error.
        """
        import json
        
        # Get or create the single row
        data_row = db_session.query(cls).filter(cls.id == 1).first()
        if not data_row:
            data_row = cls(id=1)
            db_session.add(data_row)
        
        # Only update data if scrape was successful
        if success:
            if teams is not None:
                data_row.teams_data = json.dumps(teams)
            if fixtures is not None:
                data_row.fixtures_data = json.dumps(fixtures)
            if results is not None:
                data_row.results_data = json.dumps(results)
            data_row.last_scrape_success = True
            data_row.scrape_error_message = None
        else:
            # Scrape failed - keep old data, log error
            data_row.last_scrape_success = False
            data_row.scrape_error_message = error_message
        
        data_row.last_updated = datetime.utcnow()
        db_session.commit()
        
        return data_row


def newsletter_utc_now():
    """UTC timestamps for the newsletter's existing timezone-naive database columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class NewsletterSubscriber(Base):
    """The club's own audience, including explicit unsubscribe/bounce suppressions."""
    __tablename__ = 'newsletter_subscribers'

    id = Column(Integer, primary_key=True)
    email = Column(String(255), nullable=False, unique=True, index=True)
    name = Column(String(255), nullable=False, default='')
    status = Column(String(24), nullable=False, default='active', index=True)
    source = Column(String(32), nullable=False, default='website')
    batch_index = Column(Integer, nullable=True)
    suppression_reason = Column(String(500), nullable=True)
    soft_bounce_count = Column(Integer, nullable=False, default=0)
    last_bounce_campaign_id = Column(Integer, nullable=True)
    last_bounce_at = Column(DateTime, nullable=True)
    consent_at = Column(DateTime, nullable=True)
    unsubscribed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=newsletter_utc_now)
    updated_at = Column(DateTime, nullable=False, default=newsletter_utc_now, onupdate=newsletter_utc_now)


class NewsletterSettings(Base):
    """One reusable newsletter design and one weekly schedule, in club local time."""
    __tablename__ = 'newsletter_settings'

    id = Column(Integer, primary_key=True, default=1)
    document = Column(Text, nullable=False, default='{}')
    enabled = Column(Boolean, nullable=False, default=False)
    send_weekday = Column(Integer, nullable=False, default=0)  # Monday = 0
    send_time = Column(String(5), nullable=False, default='10:00')
    daily_limit = Column(Integer, nullable=False, default=300)  # 0 = paid plan, no daily cap
    daily_reserve = Column(Integer, nullable=False, default=25)
    batch_mode = Column(Boolean, nullable=False, default=True)
    tracking_enabled = Column(Boolean, nullable=False, default=True)
    audience_cleaned_at = Column(DateTime, nullable=True)
    mailchimp_disconnected_at = Column(DateTime, nullable=True)
    webhook_last_event_at = Column(DateTime, nullable=True)
    next_send_at = Column(DateTime, nullable=True)  # UTC, unlike Event.date
    audience_imported_at = Column(DateTime, nullable=True)
    revision = Column(Integer, nullable=False, default=1)
    updated_at = Column(DateTime, nullable=False, default=newsletter_utc_now, onupdate=newsletter_utc_now)


class NewsletterCampaign(Base):
    """Immutable email snapshot and delivery totals for a single edition."""
    __tablename__ = 'newsletter_campaigns'

    id = Column(Integer, primary_key=True)
    run_key = Column(String(100), nullable=False, unique=True)
    subject = Column(String(255), nullable=False)
    html = Column(Text, nullable=False)
    plain_text = Column(Text, nullable=False)
    status = Column(String(24), nullable=False, default='queued', index=True)
    scheduled_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, nullable=False, default=newsletter_utc_now)
    completed_at = Column(DateTime, nullable=True)
    recipient_count = Column(Integer, nullable=False, default=0)
    sent_count = Column(Integer, nullable=False, default=0)
    failed_count = Column(Integer, nullable=False, default=0)
    skipped_count = Column(Integer, nullable=False, default=0)
    error = Column(String(500), nullable=True)

    next_attempt_at = Column(DateTime, nullable=True, index=True)
    expires_at = Column(DateTime, nullable=True)
    tracking_enabled = Column(Boolean, nullable=False, default=True)


class NewsletterDelivery(Base):
    """Recipient-level delivery ledger; accepted or uncertain mail is never retried."""
    __tablename__ = 'newsletter_deliveries'
    __table_args__ = (UniqueConstraint('campaign_id', 'subscriber_id', name='uq_newsletter_delivery'),)

    id = Column(Integer, primary_key=True)
    campaign_id = Column(Integer, ForeignKey('newsletter_campaigns.id'), nullable=False, index=True)
    subscriber_id = Column(Integer, ForeignKey('newsletter_subscribers.id'), nullable=False, index=True)
    email = Column(String(255), nullable=False)
    status = Column(String(24), nullable=False, default='pending', index=True)
    attempted_at = Column(DateTime, nullable=True)
    sent_at = Column(DateTime, nullable=True, index=True)
    error = Column(String(500), nullable=True)
    tracking_token = Column(String(64), nullable=True, unique=True, index=True,
                            default=lambda: secrets.token_urlsafe(24))
    provider_status = Column(String(32), nullable=False, default='pending')
    delivered_at = Column(DateTime, nullable=True)
    bounced_at = Column(DateTime, nullable=True)
    first_opened_at = Column(DateTime, nullable=True)
    last_opened_at = Column(DateTime, nullable=True)
    open_count = Column(Integer, nullable=False, default=0)
    first_clicked_at = Column(DateTime, nullable=True)
    click_count = Column(Integer, nullable=False, default=0)
    attempt_count = Column(Integer, nullable=False, default=0)
    batch_index = Column(Integer, nullable=True)
    not_before = Column(DateTime, nullable=True, index=True)
    send_by = Column(DateTime, nullable=True)


class NewsletterContactSource(Base):
    """Complete imported contact records, retained after the provider is disconnected."""
    __tablename__ = 'newsletter_contact_sources'
    __table_args__ = (UniqueConstraint('audience_id', 'contact_id', name='uq_newsletter_contact_source'),)
    id = Column(Integer, primary_key=True)
    subscriber_id = Column(Integer, ForeignKey('newsletter_subscribers.id'), nullable=True, index=True)
    audience_id = Column(String(80), nullable=False)
    audience_name = Column(String(255), nullable=False)
    contact_id = Column(String(100), nullable=False)
    original_status = Column(String(32), nullable=False)
    record_json = Column(Text, nullable=False)
    imported_at = Column(DateTime, nullable=False, default=newsletter_utc_now)


class NewsletterLegacyCampaign(Base):
    """Historical campaign reports imported once; no live Mailchimp connection."""
    __tablename__ = 'newsletter_legacy_campaigns'
    id = Column(Integer, primary_key=True)
    provider_id = Column(String(100), nullable=False, unique=True)
    subject = Column(String(255), nullable=False)
    sent_at = Column(DateTime, nullable=True, index=True)
    recipient_count = Column(Integer, nullable=False, default=0)
    delivered_count = Column(Integer, nullable=False, default=0)
    unique_opens = Column(Integer, nullable=False, default=0)
    total_opens = Column(Integer, nullable=False, default=0)
    unique_clicks = Column(Integer, nullable=False, default=0)
    total_clicks = Column(Integer, nullable=False, default=0)
    hard_bounces = Column(Integer, nullable=False, default=0)
    soft_bounces = Column(Integer, nullable=False, default=0)
    report_json = Column(Text, nullable=False)


class NewsletterProviderEvent(Base):
    """Deduplicated callback events; SMTP acceptance and final delivery are distinct."""
    __tablename__ = 'newsletter_provider_events'
    id = Column(Integer, primary_key=True)
    delivery_id = Column(Integer, ForeignKey('newsletter_deliveries.id'), nullable=False, index=True)
    event_key = Column(String(64), nullable=False, unique=True)
    kind = Column(String(32), nullable=False)
    occurred_at = Column(DateTime, nullable=False)


class NewsletterReadSession(Base):
    """Active time on the web edition only; inbox reading duration is unavailable."""
    __tablename__ = 'newsletter_read_sessions'
    id = Column(Integer, primary_key=True)
    delivery_id = Column(Integer, ForeignKey('newsletter_deliveries.id'), nullable=False, index=True)
    session_key = Column(String(36), nullable=False)
    active_seconds = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=newsletter_utc_now)
    last_seen_at = Column(DateTime, nullable=False, default=newsletter_utc_now)
    __table_args__ = (UniqueConstraint('delivery_id', 'session_key', name='uq_newsletter_read_session'),)


class EmailSendLog(Base):
    """Successful SMTP submissions, for estimating the website's daily allowance."""
    __tablename__ = 'email_send_log'

    id = Column(Integer, primary_key=True)
    category = Column(String(32), nullable=False, default='transactional')
    sent_at = Column(DateTime, nullable=False, default=newsletter_utc_now, index=True)


class FootballScrapedData(Base):
    """Cached football results, fixtures and Facebook match reports for the newsletter."""
    __tablename__ = 'football_scraped_data'

    id = Column(Integer, primary_key=True, default=1)
    teams_data = Column(Text, nullable=True)
    facebook_posts_data = Column(Text, nullable=True)
    last_updated = Column(DateTime, default=newsletter_utc_now, onupdate=newsletter_utc_now)
    last_scrape_success = Column(Boolean, default=True, nullable=False)
    scrape_error_message = Column(Text, nullable=True)
    refresh_requested_at = Column(DateTime, nullable=True)

    def to_dict(self):
        import json

        teams = {}
        facebook_posts = []
        if self.teams_data:
            try:
                parsed = json.loads(self.teams_data)
                if isinstance(parsed, dict):
                    teams = parsed
            except json.JSONDecodeError:
                pass
        if self.facebook_posts_data:
            try:
                parsed = json.loads(self.facebook_posts_data)
                if isinstance(parsed, list):
                    facebook_posts = parsed
            except json.JSONDecodeError:
                pass
        return {
            'teams': teams,
            'facebook_posts': facebook_posts,
            'last_updated': self.last_updated.isoformat() if self.last_updated else None,
            'last_scrape_success': self.last_scrape_success,
            'scrape_error_message': self.scrape_error_message,
            'refresh_requested_at': self.refresh_requested_at.isoformat() if self.refresh_requested_at else None,
        }

    @classmethod
    def update_from_scrape(
        cls,
        db_session,
        *,
        teams=None,
        facebook_posts=None,
        success=True,
        error_message=None,
        clear_refresh=False,
    ):
        """Per-source stale-while-revalidate persistence for football & Facebook data."""
        import json

        row = db_session.query(cls).filter(cls.id == 1).first()
        if not row:
            row = cls(id=1)
            db_session.add(row)

        existing = row.to_dict()
        merged_teams = dict(existing.get('teams') or {})
        if isinstance(teams, dict):
            for key, payload in teams.items():
                if not isinstance(payload, dict):
                    continue
                prev = merged_teams.get(key) if isinstance(merged_teams.get(key), dict) else {}
                if payload.get('error'):
                    # Preserve previous results/fixtures on error, record error metadata
                    preserved = dict(prev)
                    preserved['error'] = payload['error']
                    if 'team_name' in payload and not preserved.get('team_name'):
                        preserved['team_name'] = payload['team_name']
                    if 'league_name' in payload and not preserved.get('league_name'):
                        preserved['league_name'] = payload['league_name']
                    if 'url' in payload:
                        preserved['url'] = payload['url']
                    merged_teams[key] = preserved
                else:
                    merged_teams[key] = payload
            row.teams_data = json.dumps(merged_teams)

        if facebook_posts is not None:
            import re as _re
            existing_posts = existing.get('facebook_posts') or []

            def _fb_key(post):
                link = str(post.get('permalink') or '').strip().rstrip('/')
                if link and not link.endswith('/JokerWickFC'):
                    return 'url:' + link
                pid = str(post.get('post_id') or '').strip()
                if pid and pid.isdigit():
                    return 'pid:' + pid
                txt = _re.sub(r'\s+', ' ', str(post.get('raw_text') or '').lower()).strip()[:120]
                return 'txt:' + txt if txt else 'pid:' + pid

            merged_posts = {}
            for old_p in existing_posts:
                if isinstance(old_p, dict):
                    merged_posts[_fb_key(old_p)] = old_p
            for new_p in facebook_posts:
                if not isinstance(new_p, dict):
                    continue
                k = _fb_key(new_p)
                prev_p = merged_posts.get(k)
                if prev_p and not new_p.get('images') and prev_p.get('images'):
                    new_p = {**new_p, 'images': prev_p['images']}
                if prev_p and not new_p.get('date_iso') and prev_p.get('date_iso'):
                    new_p = {**new_p, 'date_iso': prev_p['date_iso'], 'creation_time': prev_p.get('creation_time', 0)}
                merged_posts[k] = new_p

            ordered = sorted(
                merged_posts.values(),
                key=lambda item: (int(item.get('creation_time') or 0), str(item.get('date_iso') or '')),
                reverse=True,
            )[:25]
            if ordered or not existing_posts:
                row.facebook_posts_data = json.dumps(ordered)

        row.last_scrape_success = bool(success)
        row.scrape_error_message = error_message if not success else (error_message or None)
        row.last_updated = newsletter_utc_now()
        if clear_refresh:
            row.refresh_requested_at = None
        db_session.commit()
        return row


def init_db():
    """Initialize database - create all tables"""
    try:
        Base.metadata.create_all(bind=engine, checkfirst=True)
        logger.info("Database initialized successfully")
    except Exception as e:
        # Handle race condition where multiple workers try to create tables simultaneously
        if "already exists" in str(e).lower() or "duplicate" in str(e).lower():
            logger.info("Database tables already exist (race condition handled)")
        else:
            raise


def get_db():
    """Get database session"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def migrate_from_localstorage():
    """Migrate users from localStorage to database (one-time migration)"""
    # This will be called manually if needed
    # Reads from a JSON file or directly from frontend localStorage export
    pass


if __name__ == '__main__':
    # Initialize database when run directly
    init_db()
    print(f"Database created at: {DATABASE_URL}")





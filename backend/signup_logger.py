"""
Signup Activity Model and Weekly Report System
Tracks all new member signups and generates weekly summary reports.
"""

from sqlalchemy import Column, Integer, String, Boolean, DateTime, Float
from database import Base, engine, get_db, User
from datetime import datetime, timezone, timedelta
from email_config import EmailConfig, render_email_template
import logging

logger = logging.getLogger(__name__)


class SignupActivity(Base):
    """Log every signup with payment details for weekly reporting"""
    __tablename__ = 'signup_activities'
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=True, index=True)  # Link to User table
    name = Column(String(255), nullable=False)
    email = Column(String(255), nullable=False, index=True)
    has_spouse_card = Column(Boolean, default=False)
    amount_paid = Column(Float, nullable=False)  # Amount in dollars/pounds
    currency = Column(String(10), default='GBP')
    stripe_session_id = Column(String(255), nullable=True)
    stripe_customer_id = Column(String(255), nullable=True)
    membership_type = Column(String(100), default='Annual Member')
    signup_date = Column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)
    newsletter_subscribed = Column(Boolean, default=False)
    
    # Weekly report tracking
    included_in_report = Column(Boolean, default=False, index=True)
    report_sent_date = Column(DateTime, nullable=True)
    
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    
    def to_dict(self):
        """Convert to dictionary"""
        return {
            'id': self.id,
            'user_id': self.user_id,
            'name': self.name,
            'email': self.email,
            'has_spouse_card': self.has_spouse_card,
            'amount_paid': self.amount_paid,
            'currency': self.currency,
            'membership_type': self.membership_type,
            'signup_date': self.signup_date.isoformat() if self.signup_date else None,
            'newsletter_subscribed': self.newsletter_subscribed,
            'included_in_report': self.included_in_report,
            'report_sent_date': self.report_sent_date.isoformat() if self.report_sent_date else None
        }


def init_signup_activity_table():
    """Initialize the signup_activities table"""
    Base.metadata.create_all(bind=engine)
    logger.info("SignupActivity table created/verified")


def log_signup(
    user_id: int,
    name: str,
    email: str,
    has_spouse_card: bool,
    amount_paid: float,
    currency: str = 'GBP',
    stripe_session_id: str = None,
    stripe_customer_id: str = None,
    newsletter_subscribed: bool = False
) -> bool:
    """
    Log a new signup to the database.
    
    Args:
        user_id: The created user's ID
        name: User's name
        email: User's email
        has_spouse_card: Whether they purchased spouse card
        amount_paid: Amount paid in currency units (e.g., 50.00 for £50)
        currency: Currency code (default: GBP)
        stripe_session_id: Stripe checkout session ID
        stripe_customer_id: Stripe customer ID
        newsletter_subscribed: Whether subscribed to newsletter
        
    Returns:
        bool: True if logged successfully
    """
    try:
        db = next(get_db())
        try:
            activity = SignupActivity(
                user_id=user_id,
                name=name,
                email=email,
                has_spouse_card=has_spouse_card,
                amount_paid=amount_paid,
                currency=currency,
                stripe_session_id=stripe_session_id,
                stripe_customer_id=stripe_customer_id,
                newsletter_subscribed=newsletter_subscribed
            )
            db.add(activity)
            db.commit()
            logger.info(f"Logged signup for {email} - £{amount_paid} - Additional card: {has_spouse_card}")
            return True
        finally:
            db.close()
    except Exception as e:
        logger.error(f"Failed to log signup for {email}: {e}", exc_info=True)
        return False


def get_weekly_signups(include_reported: bool = False):
    """
    Get all signups from the past week.
    
    Args:
        include_reported: If True, include signups already included in reports
        
    Returns:
        list: List of SignupActivity records
    """
    try:
        db = next(get_db())
        try:
            # Calculate date range (last 7 days)
            now = datetime.now(timezone.utc)
            week_ago = now - timedelta(days=7)
            
            query = db.query(SignupActivity).filter(
                SignupActivity.signup_date >= week_ago
            )
            
            if not include_reported:
                query = query.filter(SignupActivity.included_in_report == False)
            
            signups = query.order_by(SignupActivity.signup_date.desc()).all()
            return signups
        finally:
            db.close()
    except Exception as e:
        logger.error(f"Failed to get weekly signups: {e}", exc_info=True)
        return []


def generate_weekly_report_email(signups: list) -> tuple:
    """
    Generate HTML and text email for weekly signup report.
    
    Args:
        signups: List of SignupActivity records
        
    Returns:
        tuple: (subject, body_text, body_html)
    """
    if not signups:
        return None, None, None
    
    # Preload associated users so we can include contact details in the report
    users_by_id = {}
    db = None
    try:
        db = next(get_db())
        user_ids = [s.user_id for s in signups if s.user_id]
        if user_ids:
            users = db.query(User).filter(User.id.in_(user_ids)).all()
            users_by_id = {user.id: user for user in users}
    except Exception as e:
        logger.warning(f"Failed to load user contact details for weekly report: {e}")
    finally:
        if db:
            db.close()
    
    # Calculate totals
    total_signups = len(signups)
    total_revenue = sum(s.amount_paid for s in signups)
    spouse_cards = sum(1 for s in signups if s.has_spouse_card)
    newsletter_subs = sum(1 for s in signups if s.newsletter_subscribed)
    
    # Get date range
    oldest_signup = min(s.signup_date for s in signups)
    newest_signup = max(s.signup_date for s in signups)
    
    subject = f"Weekly Signup Report - {total_signups} New Members (£{total_revenue:.2f})"
    
    # Plain text version
    body_text = f"""
WOVCC Weekly Signup Report
{'=' * 60}

Report Period: {oldest_signup.strftime('%d %B %Y')} - {newest_signup.strftime('%d %B %Y')}

Summary:
- Total New Members: {total_signups}
- Total Revenue: £{total_revenue:.2f}
- Additional Cards: {spouse_cards}
- Newsletter Subscriptions: {newsletter_subs}

{'=' * 60}

Member Details:
"""
    
    def _format_address_lines(user):
        if not user:
            return []
        return [
            line for line in [
                user.address_line1,
                user.address_line2,
                user.city,
                user.postal_code,
                user.country
            ] if line
        ]
    
    def _format_expiry(user):
        if user and user.membership_expiry_date:
            return user.membership_expiry_date.strftime('%d %B %Y')
        return None
    
    def _membership_label(user, signup_obj):
        if user and user.membership_tier:
            return user.membership_tier
        if signup_obj.membership_type:
            return signup_obj.membership_type
        return "Member"
    
    for i, signup in enumerate(signups, 1):
        user = users_by_id.get(signup.user_id)
        phone = user.phone if user and user.phone else None
        address_lines = _format_address_lines(user)
        membership_label = _membership_label(user, signup)
        expiry_display = _format_expiry(user)
        
        phone_text = phone or "N/A"
        if address_lines:
            address_text = address_lines[0]
            if len(address_lines) > 1:
                address_text += "\n      " + "\n      ".join(address_lines[1:])
        else:
            address_text = "N/A"
        
        spouse_text = ''
        if signup.has_spouse_card and user and user.spouse_card_name:
            sc_addr_parts = [p for p in [
                user.spouse_card_address_line1,
                user.spouse_card_address_line2,
                user.spouse_card_city,
                user.spouse_card_postal_code,
                user.spouse_card_country,
            ] if p]
            sc_addr = ', '.join(sc_addr_parts) if sc_addr_parts else 'N/A'
            spouse_text = f"""
   Additional Card Holder:
     Name:    {user.spouse_card_name}
     Email:   {user.spouse_card_email or 'N/A'}
     Phone:   {user.spouse_card_phone or 'N/A'}
     Address: {sc_addr}"""

        body_text += f"""
{i}. {signup.name}
   Email: {signup.email}
   Phone: {phone_text}
   Address: {address_text}
   Membership: {membership_label}
   Expiry: {expiry_display or 'N/A'}
   Amount Paid: £{signup.amount_paid:.2f}
   Additional Card: {'Yes' if signup.has_spouse_card else 'No'}{spouse_text}
   Newsletter: {'Yes' if signup.newsletter_subscribed else 'No'}
   Signup Date: {signup.signup_date.strftime('%d %B %Y at %H:%M')}
   {'─' * 60}
"""
    
    body_text += f"""
{'=' * 60}

This report was automatically generated.
To view member details, log in to the admin dashboard.
"""
    
    # Prepare signup data for template
    signups_data = []
    for signup in signups:
        user = users_by_id.get(signup.user_id)
        address_lines = _format_address_lines(user)

        # Additional card holder details (only present when has_spouse_card=True)
        spouse_card_data = None
        if signup.has_spouse_card and user and user.spouse_card_name:
            sc_addr_lines = [p for p in [
                user.spouse_card_address_line1,
                user.spouse_card_address_line2,
                user.spouse_card_city,
                user.spouse_card_postal_code,
                user.spouse_card_country,
            ] if p]
            spouse_card_data = {
                'name':         user.spouse_card_name,
                'email':        user.spouse_card_email,
                'phone':        user.spouse_card_phone,
                'address_lines': sc_addr_lines,
            }

        signups_data.append({
            'name': signup.name,
            'email': signup.email,
            'phone': user.phone if user and user.phone else None,
            'address_lines': address_lines,
            'membership_tier': _membership_label(user, signup),
            'membership_expiry': _format_expiry(user),
            'amount_paid': f"{signup.amount_paid:.2f}",
            'has_spouse_card': signup.has_spouse_card,
            'spouse_card': spouse_card_data,
            'newsletter_subscribed': signup.newsletter_subscribed,
            'signup_date': signup.signup_date.strftime('%d %B %Y at %H:%M')
        })
    
    # HTML version using template
    body_html = render_email_template(
        'emails/weekly_report.html',
        date_range=f"{oldest_signup.strftime('%d %B %Y')} - {newest_signup.strftime('%d %B %Y')}",
        total_signups=total_signups,
        total_revenue=f"{total_revenue:.2f}",
        spouse_cards=spouse_cards,
        newsletter_subs=newsletter_subs,
        signups=signups_data
    )
    
    return subject, body_text, body_html


def send_weekly_report(recipient_email: str = None) -> bool:
    """
    Generate and send weekly signup report.
    
    Args:
        recipient_email: Email to send report to (defaults to CONTACT_RECIPIENT)
        
    Returns:
        bool: True if report sent successfully
    """
    try:
        # Get unreported signups from the past week
        signups = get_weekly_signups(include_reported=False)
        
        if not signups:
            logger.info("No new signups this week - skipping report")
            return True
        
        # Generate report email
        subject, body_text, body_html = generate_weekly_report_email(signups)
        
        if not subject:
            logger.warning("Failed to generate report email")
            return False
        
        # Send email
        recipient = recipient_email or EmailConfig.CONTACT_RECIPIENT
        success = EmailConfig.send_email(
            to_email=recipient,
            subject=subject,
            body=body_text,
            body_html=body_html,
            from_name="WOVCC Membership System"
        )
        
        if success:
            # Mark signups as reported
            db = next(get_db())
            try:
                now = datetime.now(timezone.utc)
                signup_ids = [signup.id for signup in signups]
                db.query(SignupActivity).filter(
                    SignupActivity.id.in_(signup_ids)
                ).update({
                    'included_in_report': True,
                    'report_sent_date': now
                }, synchronize_session=False)
                db.commit()
                logger.info(f"Weekly report sent successfully to {recipient} - {len(signups)} signups")
            finally:
                db.close()
        
        return success
        
    except Exception as e:
        logger.error(f"Failed to send weekly report: {e}", exc_info=True)
        return False


if __name__ == '__main__':
    # Initialize table when run directly
    init_signup_activity_table()
    print("SignupActivity table initialized")

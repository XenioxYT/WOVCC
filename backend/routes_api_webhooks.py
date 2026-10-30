"""
WOVCC Flask Application - Webhooks API Routes
Handles all incoming webhooks, e.g., from Stripe.
"""

from flask import Blueprint, jsonify, request
import logging
from datetime import datetime, timezone
import os

from database import get_db, User, PendingRegistration
from membership_service import ensure_membership_for_user, utcnow_naive
from stripe_config import verify_webhook_signature, STRIPE_WEBHOOK_SECRET
from newsletter_audience import set_subscription
from dateutil.relativedelta import relativedelta
from signup_logger import log_signup
from email_config import EmailConfig

logger = logging.getLogger(__name__)
webhooks_api_bp = Blueprint('webhooks_api', __name__, url_prefix='/api/payments')

# ----- Stripe Payment API -----

@webhooks_api_bp.route('/webhook', methods=['POST'])
def stripe_webhook():
    """Handle Stripe webhook events"""
    payload = request.data
    sig_header = request.headers.get('Stripe-Signature')
    
    # Verify webhook signature - ALWAYS required for production security
    if not STRIPE_WEBHOOK_SECRET:
        logger.critical("[WEBHOOK] STRIPE_WEBHOOK_SECRET is not configured - webhooks disabled for security")
        return jsonify({
            'success': False,
            'error': 'Webhook endpoint not configured'
        }), 503
    
    event = verify_webhook_signature(payload, sig_header)
    if not event:
        logger.error("[WEBHOOK] Invalid webhook signature")
        return jsonify({
            'success': False,
            'error': 'Invalid webhook signature'
        }), 400
    
    event_type = event.get('type', 'unknown')
    
    try:
        # Handle checkout session completed
        if event_type == 'checkout.session.completed':
            session = event['data']['object']
            session_id = session.get('id')
            payment_status = session.get('payment_status')
            pending_id_str = session.get('metadata', {}).get('pending_id')
            user_id_str = session.get('metadata', {}).get('user_id')
            spouse_card_only = session.get('metadata', {}).get('spouse_card_only') == 'true'
            # Additional card holder details from Stripe session metadata
            def _meta(key): return session.get('metadata', {}).get(key) or None
            meta_spouse_card_name     = _meta('spouse_card_name')
            meta_spouse_card_email    = _meta('spouse_card_email')
            meta_spouse_card_phone    = _meta('spouse_card_phone')
            meta_spouse_card_addr1    = _meta('spouse_card_address1')
            meta_spouse_card_addr2    = _meta('spouse_card_address2')
            meta_spouse_card_city     = _meta('spouse_card_city')
            meta_spouse_card_postcode = _meta('spouse_card_postcode')
            meta_spouse_card_country  = _meta('spouse_card_country')
            customer_details = session.get('customer_details') or {}
            address = customer_details.get('address') or {}
            phone = customer_details.get('phone')
            
            logger.info(f"[WEBHOOK] Checkout session {session_id}: payment_status={payment_status}, pending_id={pending_id_str}, user_id={user_id_str}, spouse_card_only={spouse_card_only}")

            # Handle additional card only purchase (for existing members)
            if payment_status == 'paid' and spouse_card_only and user_id_str:
                try:
                    user_id = int(user_id_str)
                except (ValueError, TypeError):
                    logger.error(f"[WEBHOOK] Invalid user_id in spouse card purchase: {user_id_str}")
                    return jsonify({'success': False, 'error': 'Invalid user_id'}), 400
                
                db = next(get_db())
                try:
                    user = db.query(User).filter(User.id == user_id).first()
                    if not user:
                        logger.error(f"[WEBHOOK] User not found for ID: {user_id}")
                        return jsonify({'success': False, 'error': 'User not found'}), 404
                    
                    # Update contact details from Stripe (if provided)
                    if phone:
                        user.phone = phone
                    if address:
                        user.address_line1 = address.get('line1')
                        user.address_line2 = address.get('line2')
                        user.city = address.get('city')
                        user.postal_code = address.get('postal_code')
                        user.country = address.get('country')

                    logger.info(f"[WEBHOOK] Setting additional card flag for user {user.email}")
                    user.has_spouse_card = True
                    # Save all additional card holder details
                    if meta_spouse_card_name:     user.spouse_card_name = meta_spouse_card_name
                    if meta_spouse_card_email:    user.spouse_card_email = meta_spouse_card_email
                    if meta_spouse_card_phone:    user.spouse_card_phone = meta_spouse_card_phone
                    if meta_spouse_card_addr1:    user.spouse_card_address_line1 = meta_spouse_card_addr1
                    if meta_spouse_card_addr2:    user.spouse_card_address_line2 = meta_spouse_card_addr2
                    if meta_spouse_card_city:     user.spouse_card_city = meta_spouse_card_city
                    if meta_spouse_card_postcode: user.spouse_card_postal_code = meta_spouse_card_postcode
                    if meta_spouse_card_country:  user.spouse_card_country = meta_spouse_card_country
                    # The physical card has been paid for but has not yet been
                    # numbered/issued by the club. This call is idempotent.
                    ensure_membership_for_user(db, user)
                    user.updated_at = datetime.now(timezone.utc)
                    db.commit()
                    logger.info(f"[WEBHOOK] Successfully added additional card for {user.email}")
                    
                    amount = session.get('amount_total', 0) / 100  # Convert from cents
                    # Send extra card receipt email
                    try:
                        email_sent = EmailConfig.send_extra_card_receipt_email(
                            to_email=user.email,
                            to_name=user.name,
                            amount_paid=amount,
                            currency=session.get('currency', 'gbp').upper(),
                            spouse_card_name=meta_spouse_card_name,
                            spouse_card_email=meta_spouse_card_email
                        )
                        
                        if email_sent:
                            logger.info(f"[WEBHOOK] Extra card receipt email sent to {user.email}")
                        else:
                            logger.warning(f"[WEBHOOK] Failed to send extra card receipt email to {user.email}")
                    except Exception as e:
                        logger.error(f"[WEBHOOK] Error sending extra card receipt email: {e}", exc_info=True)
                        # Don't fail the webhook if email fails
                finally:
                    db.close()
            
            # Create user account after successful payment
            elif payment_status == 'paid' and pending_id_str:
                try:
                    pending_id = int(pending_id_str)
                except (ValueError, TypeError):
                    return jsonify({'success': False, 'error': 'Invalid pending_id'}), 400

                db = next(get_db())
                try:
                    pending = db.query(PendingRegistration).filter(PendingRegistration.id == pending_id).first()
                    if not pending:
                        logger.error(f"[WEBHOOK] Pending registration not found for ID: {pending_id}")
                        return jsonify({'success': False, 'error': 'Pending registration not found'}), 404
                    
                    logger.info(f"[WEBHOOK] Found pending registration for {pending.email}")
                    
                    # Calculate amount paid from session
                    amount = session.get('amount_total', 0) / 100  # Convert from cents
                    
                    now = utcnow_naive()
                    expiry = now + relativedelta(years=1)
                    
                    # Check if user already exists (edge case)
                    existing_user = db.query(User).filter(User.email == pending.email).first()
                    created_user = None  # Track which user was created/updated
                    
                    if existing_user:
                        logger.warning(f"[WEBHOOK] User {pending.email} already exists, updating membership")
                        # Update existing user's membership
                        existing_user.is_member = True
                        existing_user.payment_status = 'active'
                        existing_user.membership_start_date = now
                        existing_user.membership_expiry_date = expiry
                        existing_user.updated_at = now
                        existing_user.has_spouse_card = existing_user.has_spouse_card or pending.include_spouse_card
                        existing_user.stripe_customer_id = session.get('customer')
                        # Save all additional card holder details if card was included
                        if pending.include_spouse_card:
                            if pending.spouse_card_name:          existing_user.spouse_card_name = pending.spouse_card_name
                            if pending.spouse_card_email:         existing_user.spouse_card_email = pending.spouse_card_email
                            if pending.spouse_card_phone:         existing_user.spouse_card_phone = pending.spouse_card_phone
                            if pending.spouse_card_address_line1: existing_user.spouse_card_address_line1 = pending.spouse_card_address_line1
                            if pending.spouse_card_address_line2: existing_user.spouse_card_address_line2 = pending.spouse_card_address_line2
                            if pending.spouse_card_city:          existing_user.spouse_card_city = pending.spouse_card_city
                            if pending.spouse_card_postal_code:   existing_user.spouse_card_postal_code = pending.spouse_card_postal_code
                            if pending.spouse_card_country:       existing_user.spouse_card_country = pending.spouse_card_country
                        # Update contact details from PendingRegistration (collected on signup form)
                        # Falls back to Stripe customer_details if not set
                        existing_user.phone = pending.phone or phone
                        existing_user.address_line1 = pending.address_line1 or address.get('line1')
                        existing_user.address_line2 = pending.address_line2 or address.get('line2')
                        existing_user.city = pending.city or address.get('city')
                        existing_user.postal_code = pending.postal_code or address.get('postal_code')
                        existing_user.country = pending.country or address.get('country')
                        created_user = existing_user
                        
                        # Subscribe to newsletter if requested and not already subscribed
                        if pending.newsletter:
                            try:
                                set_subscription(db, existing_user.email, True, existing_user.name, source='signup')
                                logger.info(f"Subscribed {existing_user.email} to newsletter after payment")
                            except Exception as e:
                                logger.error(f"Failed to subscribe {existing_user.email} to newsletter: {e}")
                    else:
                        # Create new user account with activation token for secure first login
                        logger.info(f"[WEBHOOK] Creating new user account for {pending.email}")
                        new_user = User(
                            name=pending.name,
                            email=pending.email,
                            password_hash=pending.password_hash,
                            activation_token=pending.activation_token,  # Transfer token for secure activation
                            newsletter=pending.newsletter,
                            membership_tier='Annual Member',
                            is_member=True,
                            is_admin=False,
                            payment_status='active',
                            has_spouse_card=pending.include_spouse_card,
                            spouse_card_name=pending.spouse_card_name if pending.include_spouse_card else None,
                            spouse_card_email=pending.spouse_card_email if pending.include_spouse_card else None,
                            spouse_card_phone=pending.spouse_card_phone if pending.include_spouse_card else None,
                            spouse_card_address_line1=pending.spouse_card_address_line1 if pending.include_spouse_card else None,
                            spouse_card_address_line2=pending.spouse_card_address_line2 if pending.include_spouse_card else None,
                            spouse_card_city=pending.spouse_card_city if pending.include_spouse_card else None,
                            spouse_card_postal_code=pending.spouse_card_postal_code if pending.include_spouse_card else None,
                            spouse_card_country=pending.spouse_card_country if pending.include_spouse_card else None,
                            membership_start_date=now,
                            membership_expiry_date=expiry,
                            stripe_customer_id=session.get('customer'),
                            # Contact details from signup form, fallback to Stripe
                            phone=pending.phone or phone,
                            address_line1=pending.address_line1 or address.get('line1'),
                            address_line2=pending.address_line2 or address.get('line2'),
                            city=pending.city or address.get('city'),
                            postal_code=pending.postal_code or address.get('postal_code'),
                            country=pending.country or address.get('country')
                        )
                        db.add(new_user)
                        db.flush()  # Flush to get the user ID before committing
                        logger.info(f"[WEBHOOK] User created with ID: {new_user.id}")
                        created_user = new_user
                        
                        # Subscribe to newsletter if requested
                        if pending.newsletter:
                            try:
                                set_subscription(db, new_user.email, True, new_user.name, source='signup')
                                logger.info(f"[WEBHOOK] Subscribed {new_user.email} to newsletter")
                            except Exception as e:
                                logger.error(f"[WEBHOOK] Failed to subscribe {new_user.email} to newsletter: {e}")
                        
                    # Create or synchronise the canonical membership and its
                    # pending physical-card records before removing the checkout
                    # staging record. Renewal remains a staff-only club action.
                    membership = ensure_membership_for_user(db, created_user)
                    membership.tier = created_user.membership_tier or membership.tier
                    membership.state = 'active'
                    membership.valid_from = now
                    membership.valid_until = expiry

                    # Remove pending registration
                    db.delete(pending)
                    db.commit()
                    logger.info(f"[WEBHOOK] Successfully activated account for {pending.email}")
                    
                    # Log the new signup (after commit to ensure user exists)
                    # Uses created_user which is set to either new_user or existing_user
                    try:
                        log_signup(
                            user_id=created_user.id,
                            name=created_user.name,
                            email=pending.email,
                            has_spouse_card=pending.include_spouse_card,
                            amount_paid=amount,
                            currency=session.get('currency', 'gbp').upper(),
                            stripe_session_id=session_id,
                            stripe_customer_id=created_user.stripe_customer_id,
                            newsletter_subscribed=pending.newsletter
                        )
                        logger.info(f"[WEBHOOK] Signup logged for {pending.email}")
                    except Exception as e:
                        logger.error(f"[WEBHOOK] Failed to log signup for {pending.email}: {e}", exc_info=True)
                        # Don't fail the webhook if logging fails
                    
                    # Send welcome and receipt email (uses created_user for both new and existing users)
                    try:
                        # Format expiry date nicely
                        expiry_formatted = expiry.strftime('%B %d, %Y') if expiry else None
                        
                        email_sent = EmailConfig.send_welcome_receipt_email(
                            to_email=created_user.email,
                            to_name=created_user.name,
                            amount_paid=amount,
                            currency=session.get('currency', 'gbp').upper(),
                            has_spouse_card=pending.include_spouse_card,
                            membership_expiry=expiry_formatted,
                            spouse_card_name=pending.spouse_card_name if pending.include_spouse_card else None,
                            spouse_card_email=pending.spouse_card_email if pending.include_spouse_card else None,
                            newsletter_subscribed=pending.newsletter
                        )
                        
                        if email_sent:
                            logger.info(f"[WEBHOOK] Welcome receipt email sent to {created_user.email}")
                        else:
                            logger.warning(f"[WEBHOOK] Failed to send welcome receipt email to {created_user.email}")
                    except Exception as e:
                        logger.error(f"[WEBHOOK] Error sending welcome receipt email: {e}", exc_info=True)
                        # Don't fail the webhook if email fails
                finally:
                    db.close()
        
        # Handle payment intent succeeded (alternative)
        elif event_type == 'payment_intent.succeeded':
            pass  # No action needed for Checkout mode
        
        # Handle checkout session expired
        elif event_type == 'checkout.session.expired':
            session = event['data']['object']
            session_id = session.get('id')
            pending_id_str = session.get('metadata', {}).get('pending_id')
            
            # Clean up expired pending registration
            if pending_id_str:
                try:
                    pending_id = int(pending_id_str)
                    db = next(get_db())
                    try:
                        pending = db.query(PendingRegistration).filter(PendingRegistration.id == pending_id).first()
                        if pending:
                            db.delete(pending)
                            db.commit()
                    finally:
                        db.close()
                except (ValueError, TypeError) as e:
                    logger.error(f"Invalid pending_id in expired session metadata: {pending_id_str}, error: {e}")
        
        return jsonify({'success': True, 'received': True})
        
    except Exception as e:
        logger.error(f"Error processing webhook: {type(e).__name__}: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

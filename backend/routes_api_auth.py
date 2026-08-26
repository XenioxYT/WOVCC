"""
WOVCC Flask Application - Auth API Routes
Handles all endpoints related to user authentication and management.
"""

from flask import Blueprint, jsonify, request
import logging
from datetime import datetime, timezone
import os
import secrets
import stripe

from database import get_db, User, PendingRegistration, Membership, MembershipCard
from membership_service import (
    ensure_membership_for_user,
    link_membership_cards_to_user,
    membership_can_be_linked_by_user,
    membership_summary,
    normalise_card_number,
    utcnow_naive,
)
from auth import (
    hash_password, verify_password, generate_token, require_auth, 
    get_refresh_token_from_request, verify_token, validate_password_strength
)
from stripe_config import create_checkout_session, create_spouse_card_checkout_session, STRIPE_SECRET_KEY, delete_stripe_customer
from mailchimp import unsubscribe_from_newsletter, subscribe_to_newsletter
from email_validator import validate_email, EmailNotValidError

logger = logging.getLogger(__name__)
auth_api_bp = Blueprint('auth_api', __name__, url_prefix='/api')

# ----- Authentication API -----

@auth_api_bp.route('/auth/check-email', methods=['POST'])
def check_email():
    """Lightweight check whether an email is already registered."""
    data = request.get_json()
    email = (data or {}).get('email', '').strip().lower()
    if not email:
        return jsonify({'available': False, 'error': 'Email is required'}), 400

    db = next(get_db())
    try:
        exists = db.query(User).filter(User.email == email).first() is not None
        return jsonify({'available': not exists})
    finally:
        db.close()


@auth_api_bp.route('/auth/pre-register', methods=['POST'])
def pre_register():
    """Create a pending registration and return a Stripe Checkout session"""
    logger.info("[PRE-REGISTER] Starting pre-registration process")
    try:
        data = request.get_json()
        logger.info(f"[PRE-REGISTER] Received data: name={data.get('name')}, email={data.get('email')}, newsletter={data.get('newsletter')}")
        
        if not data or not data.get('email') or not data.get('password') or not data.get('name'):
            logger.error("[PRE-REGISTER] Missing required fields")
            return jsonify({'success': False, 'error': 'Name, email, and password are required'}), 400
        
        # Validate password strength
        password = data.get('password')
        is_valid, error_msg = validate_password_strength(password)
        if not is_valid:
            logger.warning(f"[PRE-REGISTER] Weak password rejected: {error_msg}")
            return jsonify({'success': False, 'error': error_msg}), 400

        db = next(get_db())
        try:
            # Ensure email is not already registered
            existing_user = db.query(User).filter(User.email == data['email']).first()
            if existing_user:
                logger.warning(f"[PRE-REGISTER] Email already exists: {data['email']}")
                return jsonify({'success': False, 'error': 'An account with this email already exists'}), 400

            logger.info("[PRE-REGISTER] Creating pending registration...")

            # Main member contact details (collected on signup form)
            def _d(key): return data.get(key, '').strip()
            member_phone    = _d('phone')
            member_addr1    = _d('addressLine1')
            member_addr2    = _d('addressLine2')
            member_city     = _d('city')
            member_post     = _d('postalCode')
            member_country  = _d('country').upper() if _d('country') else ''

            # Create pending registration with secure activation token
            include_spouse_card = data.get('includeSpouseCard', False)

            def _sc(key): return data.get(key, '').strip() if include_spouse_card else ''
            spouse_card_name    = _sc('spouseCardName')
            spouse_card_email   = _sc('spouseCardEmail')
            spouse_card_phone   = _sc('spouseCardPhone')
            spouse_card_addr1   = _sc('spouseCardAddress1')
            spouse_card_addr2   = _sc('spouseCardAddress2')
            spouse_card_city    = _sc('spouseCardCity')
            spouse_card_post    = _sc('spouseCardPostcode')
            spouse_card_country = _sc('spouseCardCountry').upper() if _sc('spouseCardCountry') else ''

            # Generate a cryptographically secure random token (32 bytes = 64 hex chars)
            activation_token = secrets.token_urlsafe(32)
            logger.info(f"[PRE-REGISTER] Generated secure activation token")
            
            pending = PendingRegistration(
                name=data['name'],
                email=data['email'],
                password_hash=hash_password(data['password']),
                activation_token=activation_token,
                newsletter=data.get('newsletter', False),
                phone=member_phone or None,
                address_line1=member_addr1 or None,
                address_line2=member_addr2 or None,
                city=member_city or None,
                postal_code=member_post or None,
                country=member_country or None,
                include_spouse_card=include_spouse_card,
                spouse_card_name=spouse_card_name or None,
                spouse_card_email=spouse_card_email or None,
                spouse_card_phone=spouse_card_phone or None,
                spouse_card_address_line1=spouse_card_addr1 or None,
                spouse_card_address_line2=spouse_card_addr2 or None,
                spouse_card_city=spouse_card_city or None,
                spouse_card_postal_code=spouse_card_post or None,
                spouse_card_country=spouse_card_country or None
            )
            db.add(pending)
            db.commit()
            db.refresh(pending)
            logger.info(f"[PRE-REGISTER] Pending registration created with ID: {pending.id}")

            # Create checkout session with activation token in success URL
            logger.info(f"[PRE-REGISTER] Creating Stripe checkout session (spouse card: {include_spouse_card})...")
            session = create_checkout_session(
                customer_id=None,
                email=data['email'],
                user_id=None,
                include_spouse_card=include_spouse_card,
                activation_token=activation_token,
                spouse_card_name=spouse_card_name or None,
                spouse_card_email=spouse_card_email or None,
                spouse_card_phone=spouse_card_phone or None,
                spouse_card_address1=spouse_card_addr1 or None,
                spouse_card_address2=spouse_card_addr2 or None,
                spouse_card_city=spouse_card_city or None,
                spouse_card_postcode=spouse_card_post or None,
                spouse_card_country=spouse_card_country or None
            )
            logger.info(f"[PRE-REGISTER] Stripe session created: {session.id}")

            # Attach pending_id and activation_token to session metadata
            try:
                stripe.api_key = STRIPE_SECRET_KEY
                logger.info(f"[PRE-REGISTER] Updating session metadata with pending_id={pending.id}")
                stripe.checkout.Session.modify(
                    session.id, 
                    metadata={
                        'pending_id': str(pending.id),
                        'activation_token': activation_token
                    }
                )
                logger.info("[PRE-REGISTER] Session metadata updated successfully")
            except Exception as e:
                # If modifying fails, still return session; webhook can match by customer_email
                logger.error(f"[PRE-REGISTER] Failed to update session metadata: {e}")

            logger.info(f"[PRE-REGISTER] SUCCESS - Returning checkout URL: {session.url}")
            return jsonify({'success': True, 'checkout_url': session.url, 'session_id': session.id, 'pending_id': pending.id})
        finally:
            db.close()

    except Exception as e:
        logger.error(f"[PRE-REGISTER] ERROR: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@auth_api_bp.route('/auth/login', methods=['POST'])
def login():
    """Login user"""
    try:
        data = request.get_json()
        
        if not data or not data.get('email') or not data.get('password'):
            return jsonify({
                'success': False,
                'error': 'Email and password are required'
            }), 400
        
        db = next(get_db())
        try:
            user = db.query(User).filter(User.email == data['email']).first()
            
            if not user:
                # Perform a dummy password hash to mitigate timing attacks
                verify_password('dummy_password_for_timing_attack_prevention', '$2b$12$DbmIZ/a5L5D2p0S21G9j5.UPX.z4wG1E.G8LCE123456789012345O')
                logger.warning(f"[LOGIN] User not found: {data['email']}")
                return jsonify({
                    'success': False,
                    'error': 'Invalid email or password'
                }), 401
            
            if not verify_password(data['password'], user.password_hash):
                return jsonify({
                    'success': False,
                    'error': 'Invalid email or password'
                }), 401
            
            # Generate tokens
            tokens = generate_token(user.id, user.email, user.is_admin, include_refresh=True)
            
            # Separate refresh token for cookie
            refresh_token = tokens.pop('refresh_token')
            
            # Create response
            response = jsonify({
                'success': True,
                'message': 'Login successful',
                'user': user.to_dict(),
                **tokens
            })
            
            # Set refresh token as httpOnly, secure cookie
            response.set_cookie(
                'refresh_token',
                refresh_token,
                httponly=True,
                secure=not (os.environ.get('DEBUG', 'False').lower() == 'true'),  # Only use secure in production (HTTPS)
                samesite='Lax',  # Lax allows cookie on top-level navigation
                path='/',
                max_age=30 * 24 * 60 * 60  # 30 days in seconds
            )
            
            return response
            
        finally:
            db.close()
            
    except Exception as e:
        logger.error(f"Login error: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@auth_api_bp.route('/auth/activate', methods=['POST'])
def activate_account():
    """
    Activate account using secure activation token (no password required)
    This endpoint is called after successful payment to check activation status and auto-login
    
    Flow:
    1. User completes payment, redirected with activation_token in URL
    2. Frontend calls this endpoint with the token
    3. If pending still exists -> account being created (webhook processing), return 'pending'
    4. If user found with token -> account created, issue auth tokens and clear activation_token
    5. Otherwise -> token invalid/expired
    """
    try:
        data = request.get_json()
        
        if not data or not data.get('activation_token'):
            return jsonify({
                'success': False,
                'error': 'Activation token is required'
            }), 400
        
        activation_token = data['activation_token']
        
        db = next(get_db())
        try:
            # First check if pending registration still exists with this token
            pending = db.query(PendingRegistration).filter(
                PendingRegistration.activation_token == activation_token
            ).first()
            
            if pending:
                # Account hasn't been created yet (webhook hasn't been processed)
                logger.info(f"[ACTIVATE] Pending registration found for {pending.email}, account not yet created")
                return jsonify({
                    'success': False,
                    'status': 'pending',
                    'message': 'Your account is being created. Please wait...'
                }), 202  # 202 Accepted - processing
            
            # Look up user by activation token
            user = db.query(User).filter(User.activation_token == activation_token).first()
            
            if not user:
                logger.warning(f"[ACTIVATE] No user found with activation token")
                return jsonify({
                    'success': False,
                    'error': 'Invalid or expired activation token'
                }), 404
            
            # User found! Generate auth tokens and clear the activation token
            logger.info(f"[ACTIVATE] Activating account for user {user.email}")
            
            # Generate tokens
            tokens = generate_token(user.id, user.email, user.is_admin, include_refresh=True)
            
            # Separate refresh token for cookie
            refresh_token = tokens.pop('refresh_token')
            
            # Clear the activation token (single use only)
            user.activation_token = None
            user.updated_at = datetime.now(timezone.utc)
            db.commit()
            db.refresh(user)
            
            logger.info(f"[ACTIVATE] Successfully activated account for {user.email}")
            
            # Create response with auth tokens
            response = jsonify({
                'success': True,
                'message': 'Account activated successfully',
                'user': user.to_dict(),
                **tokens
            })
            
            # Set refresh token as httpOnly, secure cookie
            response.set_cookie(
                'refresh_token',
                refresh_token,
                httponly=True,
                secure=not (os.environ.get('DEBUG', 'False').lower() == 'true'),
                samesite='Lax',
                path='/',
                max_age=30 * 24 * 60 * 60  # 30 days
            )
            
            return response
            
        finally:
            db.close()
            
    except Exception as e:
        logger.error(f"[ACTIVATE] Activation error: {e}", exc_info=True)
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@auth_api_bp.route('/auth/logout', methods=['POST'])
@require_auth
def logout(user):
    """Logout user (token invalidation handled client-side)"""
    response = jsonify({
        'success': True,
        'message': 'Logged out successfully'
    })
    
    # Clear refresh token cookie
    response.set_cookie(
        'refresh_token',
        '',
        httponly=True,
        secure=not (os.environ.get('DEBUG', 'False').lower() == 'true'),
        samesite='Lax',
        path='/',
        max_age=0  # Expire immediately
    )
    
    return response


@auth_api_bp.route('/auth/refresh', methods=['POST'])
def refresh_token():
    """Refresh access token using httpOnly cookie refresh token"""
    try:
        # Get refresh token from httpOnly cookie
        refresh_token = get_refresh_token_from_request()
        
        if not refresh_token:
            return jsonify({
                'success': False,
                'error': 'No refresh token provided'
            }), 401
        
        # Verify refresh token
        payload = verify_token(refresh_token)
        
        if 'error' in payload:
            return jsonify({
                'success': False,
                'error': payload['error']
            }), 401
        
        # Verify token type
        if payload.get('type') != 'refresh':
            return jsonify({
                'success': False,
                'error': 'Invalid token type'
            }), 401
        
        # Get user from database
        db = next(get_db())
        try:
            user = db.query(User).filter(User.id == payload['user_id']).first()
            
            if not user:
                return jsonify({
                    'success': False,
                    'error': 'User not found'
                }), 401
            
            # Generate new access token (no refresh token needed)
            tokens = generate_token(user.id, user.email, user.is_admin, include_refresh=False)
            
            return jsonify({
                'success': True,
                'message': 'Token refreshed',
                **tokens
            })
            
        finally:
            db.close()
            
    except Exception as e:
        logger.error(f"Token refresh error: {e}")
        return jsonify({
            'success': False,
            'error': 'Failed to refresh token'
        }), 500


@auth_api_bp.route('/user/profile', methods=['GET'])
@require_auth
def get_profile(user):
    """Get current user profile"""
    
    resp = jsonify({
        'success': True,
        'user': user.to_dict()
    })
    # No caching for user profile to prevent stale data
    resp.headers['Vary'] = 'Authorization'
    return resp


@auth_api_bp.route('/user/membership', methods=['GET'])
@require_auth
def get_membership(user):
    """Return the verified physical-club membership view for the signed-in user."""
    db = next(get_db())
    try:
        db_user = db.query(User).filter(User.id == user.id).first()
        if not db_user:
            return jsonify({'success': False, 'error': 'Account not found.'}), 404

        membership = db.query(Membership).filter(Membership.owner_user_id == db_user.id).first()
        if membership is None:
            # Defensive support for a post-migration edge case. Normal reads do
            # not alter an existing membership, but an old account that somehow
            # missed the backfill receives its legacy-equivalent record once.
            if not db_user.is_member:
                return jsonify({'success': False, 'error': 'No club membership is available for this account.'}), 404
            membership = ensure_membership_for_user(db, db_user)
            db.commit()
            db.refresh(membership)

        response = jsonify({'success': True, 'membership': membership_summary(membership, include_full_card_numbers=True)})
        response.headers['Vary'] = 'Authorization'
        response.headers['Cache-Control'] = 'no-store'
        return response
    finally:
        db.close()


@auth_api_bp.route('/user/membership/cards/link', methods=['POST'])
@require_auth
def link_membership_card(user):
    """Link a membership (and every card on it) to its eligible website account.

    Card entry is intentionally not a renewal or entitlement action. It only
    records which existing membership belongs to this signed-in user. One
    membership number is printed on every card of the membership, so entering
    it once links the primary and additional cards together.
    """
    data = request.get_json() or {}
    raw_number = data.get('card_number') or data.get('membership_number')
    try:
        card_number = normalise_card_number(raw_number)
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400

    db = next(get_db())
    try:
        db_user = db.query(User).filter(User.id == user.id).first()
        if not db_user:
            return jsonify({'success': False, 'error': 'Account not found.'}), 404

        membership = db.query(Membership).filter(Membership.owner_user_id == db_user.id).first()
        if membership is None and not db_user.is_member:
            return jsonify({'success': False, 'error': 'No club membership is available for this account.'}), 404

        unavailable_error = 'We could not link that number to this account. Please check it or ask at the club.'

        # The shared membership number is canonical; card_number lookup keeps
        # historical records linked while staff complete the rollout.
        target = db.query(Membership).filter(Membership.membership_number == card_number).first()
        if target is None:
            card = db.query(MembershipCard).filter(MembershipCard.card_number == card_number).first()
            if card:
                target = card.membership
        if target is None:
            return jsonify({'success': False, 'error': unavailable_error}), 400

        if not membership_can_be_linked_by_user(target, db_user):
            logger.warning('[MEMBERSHIP] Rejected membership link for user_id=%s membership_id=%s', db_user.id, target.id)
            return jsonify({'success': False, 'error': unavailable_error}), 400

        target, already_linked = link_membership_cards_to_user(db, target, db_user)

        return jsonify({
            'success': True,
            'message': 'That membership is already linked to this account — every card is included.' if already_linked
            else 'Your membership number is now linked to this account. Every card on this membership is included.',
            'membership': membership_summary(target, include_full_card_numbers=True),
        })
    except Exception as exc:
        db.rollback()
        logger.error('[MEMBERSHIP] Failed to link card: %s', exc, exc_info=True)
        return jsonify({'success': False, 'error': 'We could not link that card at the moment. Please try again.'}), 500
    finally:
        db.close()


@auth_api_bp.route('/user/update', methods=['POST'])
@require_auth
def update_profile(user):
    """Update user profile"""
    try:
        data = request.get_json()
        if not data:
            return jsonify({'success': False, 'error': 'No data provided'}), 400
        
        db = next(get_db())
        try:
            # Re-query user in the current session to avoid detached instance error
            user = db.query(User).filter(User.id == user.id).first()
            if not user:
                return jsonify({'success': False, 'error': 'User not found'}), 404
            
            def _clean(value, max_len=255):
                if value is None:
                    return None
                cleaned = str(value).strip()
                if not cleaned:
                    return None
                return cleaned[:max_len]

            # Basic profile fields
            if 'name' in data:
                cleaned_name = _clean(data.get('name'), 255)
                if cleaned_name:
                    user.name = cleaned_name
            if 'newsletter' in data:
                user.newsletter = bool(data.get('newsletter'))

            # Contact fields (phone + address). If any contact field is provided,
            # require the core ones to avoid partial/blank updates.
            contact_payload_keys = {'phone', 'address_line1', 'address_line2', 'city', 'postal_code', 'country'}
            if contact_payload_keys.intersection(data.keys()):
                required_contact = ['phone', 'address_line1', 'city', 'postal_code', 'country']
                cleaned_contact = {}
                for field, max_len in [
                    ('phone', 50),
                    ('address_line1', 255),
                    ('address_line2', 255),
                    ('city', 100),
                    ('postal_code', 50),
                    ('country', 2),
                ]:
                    cleaned_contact[field] = _clean(data.get(field), max_len)

                missing_required = [f for f in required_contact if not cleaned_contact.get(f)]
                if missing_required:
                    return jsonify({
                        'success': False,
                        'error': f"Missing required contact fields: {', '.join(missing_required)}"
                    }), 400

                # Normalize country to upper-case ISO code
                if cleaned_contact.get('country'):
                    cleaned_contact['country'] = cleaned_contact['country'].upper()

                user.phone = cleaned_contact.get('phone')
                user.address_line1 = cleaned_contact.get('address_line1')
                user.address_line2 = cleaned_contact.get('address_line2')
                user.city = cleaned_contact.get('city')
                user.postal_code = cleaned_contact.get('postal_code')
                user.country = cleaned_contact.get('country')
            
            user.updated_at = datetime.now(timezone.utc)
            db.commit()
            db.refresh(user)
            
            return jsonify({
                'success': True,
                'message': 'Profile updated successfully',
                'user': user.to_dict()
            })
        finally:
            db.close()
            
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@auth_api_bp.route('/user/purchase-spouse-card', methods=['POST'])
@require_auth
def purchase_spouse_card(user):
    """Create checkout session for additional card (for existing members only)"""
    logger.info(f"[SPOUSE-CARD] User {user.id} ({user.email}) requesting additional card purchase")
    
    try:
        data = request.get_json() or {}
        def _d(key): return data.get(key, '').strip()
        spouse_card_name    = _d('spouseCardName')
        spouse_card_email   = _d('spouseCardEmail')
        spouse_card_phone   = _d('spouseCardPhone')
        spouse_card_addr1   = _d('spouseCardAddress1')
        spouse_card_addr2   = _d('spouseCardAddress2')
        spouse_card_city    = _d('spouseCardCity')
        spouse_card_post    = _d('spouseCardPostcode')
        spouse_card_country = _d('spouseCardCountry').upper()

        if not spouse_card_name:
            return jsonify({'success': False, 'error': 'Additional card holder\'s name is required'}), 400
        if not spouse_card_email:
            return jsonify({'success': False, 'error': 'Additional card holder\'s email address is required'}), 400
        if not spouse_card_phone:
            return jsonify({'success': False, 'error': 'Additional card holder\'s phone number is required'}), 400
        if not spouse_card_addr1:
            return jsonify({'success': False, 'error': 'Additional card holder\'s address is required'}), 400
        if not spouse_card_city:
            return jsonify({'success': False, 'error': 'Additional card holder\'s town/city is required'}), 400
        if not spouse_card_post:
            return jsonify({'success': False, 'error': 'Additional card holder\'s postcode is required'}), 400
        if not spouse_card_country:
            return jsonify({'success': False, 'error': 'Additional card holder\'s country is required'}), 400

        # Check if user already has additional card
        if user.has_spouse_card:
            logger.warning(f"[SPOUSE-CARD] User {user.id} already has additional card")
            return jsonify({
                'success': False,
                'error': 'You already have an additional card'
            }), 400
        
        # Check if user is an active member
        if not user.is_member or user.payment_status != 'active':
            logger.warning(f"[SPOUSE-CARD] User {user.id} is not an active member")
            return jsonify({
                'success': False,
                'error': 'You must be an active member to purchase an additional card'
            }), 400
        
        # Create checkout session for additional card only
        logger.info(f"[SPOUSE-CARD] Creating checkout session for user {user.id}")
        session = create_spouse_card_checkout_session(
            customer_id=user.stripe_customer_id,
            email=user.email,
            user_id=user.id,
            spouse_card_name=spouse_card_name,
            spouse_card_email=spouse_card_email,
            spouse_card_phone=spouse_card_phone,
            spouse_card_address1=spouse_card_addr1,
            spouse_card_address2=spouse_card_addr2,
            spouse_card_city=spouse_card_city,
            spouse_card_postcode=spouse_card_post,
            spouse_card_country=spouse_card_country
        )
        
        logger.info(f"[SPOUSE-CARD] Checkout session created: {session.id}")
        return jsonify({
            'success': True,
            'checkout_url': session.url,
            'session_id': session.id
        })
        
    except Exception as e:
        logger.error(f"[SPOUSE-CARD] ERROR: {e}", exc_info=True)
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@auth_api_bp.route('/user/change-email', methods=['POST'])
@require_auth
def change_email(user):
    """
    Change user's email address (GDPR Right to Rectification)
    Updates email in database and Mailchimp if subscribed
    """
    logger.info(f"[CHANGE-EMAIL] User {user.id} ({user.email}) requesting email change")
    
    try:
        data = request.get_json()
        
        if not data or not data.get('new_email'):
            return jsonify({
                'success': False,
                'error': 'New email address is required'
            }), 400
        
        new_email = data['new_email'].strip().lower()
        
        # Validate email format
        try:
            validate_email(new_email)
        except EmailNotValidError as e:
            return jsonify({'success': False, 'error': str(e)}), 400
        
        # Check if email is the same
        if new_email == user.email:
            return jsonify({
                'success': False,
                'error': 'New email is the same as current email'
            }), 400
        
        db = next(get_db())
        try:
            # Check if new email is already in use
            existing_user = db.query(User).filter(User.email == new_email).first()
            if existing_user:
                logger.warning(f"[CHANGE-EMAIL] Email {new_email} already in use")
                return jsonify({
                    'success': False,
                    'error': 'This email address is already registered'
                }), 400
            
            # Get the user from the current session
            db_user = db.query(User).filter(User.id == user.id).first()
            if not db_user:
                return jsonify({
                    'success': False,
                    'error': 'User not found'
                }), 404
            
            old_email = db_user.email
            
            # Update email in database
            db_user.email = new_email
            db_user.updated_at = datetime.now(timezone.utc)
            db.commit()
            db.refresh(db_user)
            
            logger.info(f"[CHANGE-EMAIL] Email updated from {old_email} to {new_email}")
            
            # Update Mailchimp if user is subscribed to newsletter
            if db_user.newsletter:
                try:
                    
                    # Unsubscribe old email
                    unsubscribe_result = unsubscribe_from_newsletter(old_email)
                    logger.info(f"[CHANGE-EMAIL] Mailchimp unsubscribe result for {old_email}: {unsubscribe_result}")
                    
                    # Subscribe new email
                    subscribe_result = subscribe_to_newsletter(new_email, db_user.name)
                    logger.info(f"[CHANGE-EMAIL] Mailchimp subscribe result for {new_email}: {subscribe_result}")
                    
                except Exception as e:
                    logger.error(f"[CHANGE-EMAIL] Mailchimp update failed: {e}", exc_info=True)
                    # Don't fail the request if Mailchimp update fails
            
            return jsonify({
                'success': True,
                'message': 'Email address updated successfully',
                'user': db_user.to_dict()
            })
            
        finally:
            db.close()
        
    except Exception as e:
        logger.error(f"[CHANGE-EMAIL] ERROR: {e}", exc_info=True)
        return jsonify({
            'success': False,
            'error': 'An unexpected error occurred while changing your email. Please try again later.'
        }), 500


@auth_api_bp.route('/user/delete-account', methods=['DELETE'])
@require_auth
def delete_account(user):
    """
    Delete user account and all personal data (GDPR Right to Erasure)
    
    This endpoint:
    1. Deletes user from database
    2. Deletes Stripe customer (if exists)
    3. Unsubscribes from Mailchimp (if subscribed)
    4. Logs out the user
    """
    logger.info(f"[DELETE-ACCOUNT] User {user.id} ({user.email}) requesting account deletion")
    
    try:
        # Store user data before deletion
        user_id = user.id
        user_email = user.email
        stripe_customer_id = user.stripe_customer_id
        is_subscribed_newsletter = user.newsletter
        
        db = next(get_db())
        try:
            # Get the user from the current session
            db_user = db.query(User).filter(User.id == user_id).first()
            if not db_user:
                return jsonify({
                    'success': False,
                    'error': 'User not found'
                }), 404
            
            # Delete user from database
            db.delete(db_user)
            db.commit()
            logger.info(f"[DELETE-ACCOUNT] User {user_id} deleted from database")
            
        finally:
            db.close()
        
        # Delete Stripe customer (if exists)
        if stripe_customer_id:
            try:
                stripe_deleted = delete_stripe_customer(stripe_customer_id)
                if stripe_deleted:
                    logger.info(f"[DELETE-ACCOUNT] Stripe customer {stripe_customer_id} deleted")
                else:
                    logger.warning(f"[DELETE-ACCOUNT] Failed to delete Stripe customer {stripe_customer_id}")
            except Exception as e:
                logger.error(f"[DELETE-ACCOUNT] Stripe deletion error: {e}", exc_info=True)
                # Continue with deletion even if Stripe fails
        
        # Unsubscribe from Mailchimp (if subscribed)
        if is_subscribed_newsletter:
            try:
                mailchimp_result = unsubscribe_from_newsletter(user_email)
                logger.info(f"[DELETE-ACCOUNT] Mailchimp unsubscribe result: {mailchimp_result}")
            except Exception as e:
                logger.error(f"[DELETE-ACCOUNT] Mailchimp unsubscribe error: {e}", exc_info=True)
                # Continue with deletion even if Mailchimp fails
        
        # Create response with logout
        response = jsonify({
            'success': True,
            'message': 'Your account has been permanently deleted'
        })
        
        # Clear refresh token cookie
        response.set_cookie(
            'refresh_token',
            '',
            httponly=True,
            secure=not (os.environ.get('DEBUG', 'False').lower() == 'true'),
            samesite='Lax',
            path='/',
            max_age=0  # Expire immediately
        )
        
        logger.info(f"[DELETE-ACCOUNT] Account deletion completed for user {user_id}")
        
        return response
        
    except Exception as e:
        logger.error(f"[DELETE-ACCOUNT] ERROR: {e}", exc_info=True)
        return jsonify({
            'success': False,
            'error': 'Failed to delete account. Please contact support.'
        }), 500
"""
WOVCC Flask Application - Admin API Routes
Handles all endpoints for the admin panel.
"""

from flask import Blueprint, jsonify, request
import logging
from datetime import datetime, timezone

from database import (
    get_db, User, ContentSnippet, Event, EventInterest, Sponsor,
    Membership, MembershipCard, MembershipRenewal,
)
from membership_service import (
    CARD_ROLES, CARD_STATES, card_summary, ensure_membership_for_user,
    membership_summary, normalise_card_number, set_membership_number,
    sync_legacy_user_membership, utcnow_naive,
)
from auth import require_admin
from sqlalchemy import or_, func
from datetime import timedelta
from dateutil import parser

logger = logging.getLogger(__name__)
admin_api_bp = Blueprint('admin_api', __name__, url_prefix='/api/admin')


def _parse_membership_datetime(value, field_name, *, required=False):
    if value in (None, ''):
        if required:
            raise ValueError(f'{field_name} is required.')
        return None
    try:
        parsed = parser.parse(str(value))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f'{field_name} must be a valid date and time.') from exc
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _admin_user_payload(user):
    data = user.to_dict(include_sensitive=True)
    membership = getattr(user, 'membership', None)
    data['membership'] = membership_summary(
        membership, include_full_card_numbers=True, include_renewals=False
    ) if membership else None
    return data


# ----- Admin User Management API -----

@admin_api_bp.route('/stats', methods=['GET'])
@require_admin
def get_admin_stats(user):
    """Get member statistics for admin dashboard"""
    try:
        db = next(get_db())
        try:
            # Total members
            total_members = db.query(User).filter(User.is_member == True).count()
            
            # Active members (not expired)
            now = datetime.now(timezone.utc)
            active_members = db.query(User).filter(
                User.is_member == True,
                User.payment_status == 'active',
                or_(User.membership_expiry_date.is_(None), User.membership_expiry_date > now)
            ).count()
            
            # Expired members
            expired_members = db.query(User).filter(
                User.is_member == True,
                User.membership_expiry_date < now
            ).count()
            
            # New members this month
            first_of_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            new_members_this_month = db.query(User).filter(
                User.join_date >= first_of_month
            ).count()
            
            # Payment status breakdown
            payment_status_counts = db.query(
                User.payment_status,
                func.count(User.id)
            ).filter(
                User.is_member == True
            ).group_by(User.payment_status).all()
            
            payment_status_breakdown = {status or 'unknown': count for status, count in payment_status_counts}
            for status_key in ['active', 'pending', 'expired', 'cancelled']:
                payment_status_breakdown.setdefault(status_key, 0)
            
            # Newsletter subscribers
            newsletter_subscribers = db.query(User).filter(User.newsletter == True).count()
            
            # Recent signups (last 10)
            recent_signups = db.query(User).order_by(User.created_at.desc()).limit(10).all()
            
            # Members expiring soon (within 30 days)
            thirty_days_from_now = now + timedelta(days=30)
            expiring_soon = db.query(User).filter(
                User.is_member == True,
                User.membership_expiry_date.isnot(None),
                User.membership_expiry_date > now,
                User.membership_expiry_date <= thirty_days_from_now
            ).count()
            
            # Event statistics
            total_events = db.query(Event).count()
            published_events = db.query(Event).filter(Event.is_published == True).count()
            upcoming_events = db.query(Event).filter(
                Event.is_published == True,
                Event.date >= now
            ).count()
            
            # Total event interests
            total_event_interests = db.query(EventInterest).count()
            
            # Most popular event
            most_popular_event = db.query(Event).filter(
                Event.is_published == True
            ).order_by(Event.interested_count.desc()).first()
            
            return jsonify({
                'success': True,
                'stats': {
                    'total_members': total_members,
                    'active_members': active_members,
                    'expired_members': expired_members,
                    'new_members_this_month': new_members_this_month,
                    'newsletter_subscribers': newsletter_subscribers,
                    'expiring_soon': expiring_soon,
                    'payment_status_breakdown': payment_status_breakdown,
                    'recent_signups': [u.to_dict() for u in recent_signups],
                    'total_events': total_events,
                    'published_events': published_events,
                    'upcoming_events': upcoming_events,
                    'total_event_interests': total_event_interests,
                    'most_popular_event': most_popular_event.to_dict() if most_popular_event else None
                }
            })
            
        finally:
            db.close()
            
    except Exception as e:
        logger.error(f"Error fetching admin stats: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@admin_api_bp.route('/users', methods=['GET'])
@require_admin
def get_all_users(user):
    """Get all users with filtering and pagination"""
    try:
        search = request.args.get('search', '').strip()
        filter_type = request.args.get('filter', 'all')
        sort = request.args.get('sort', 'join_date')
        order = request.args.get('order', 'desc')
        try:
            page = int(request.args.get('page', 1))
            per_page = int(request.args.get('per_page', 50))
        except ValueError:
            return jsonify({'success': False, 'error': 'Invalid page or per_page parameters.'}), 400
        
        db = next(get_db())
        try:
            query = db.query(User)
            
            # Apply search filter. Card numbers are deliberately searched only
            # in the authenticated admin workflow, never in public endpoints.
            if search:
                search_term = f"%{search}%"
                query = query.outerjoin(
                    Membership, Membership.owner_user_id == User.id
                ).outerjoin(
                    MembershipCard, MembershipCard.membership_id == Membership.id
                ).filter(
                    or_(
                        User.name.ilike(search_term),
                        User.email.ilike(search_term),
                        MembershipCard.card_number.ilike(search_term),
                    )
                ).distinct()
            
            # Apply type filter
            now = datetime.now(timezone.utc)
            if filter_type == 'members':
                query = query.filter(User.is_member == True)
            elif filter_type == 'non-members':
                query = query.filter(User.is_member == False)
            elif filter_type == 'active':
                query = query.filter(
                    User.is_member == True,
                    User.payment_status == 'active',
                    or_(User.membership_expiry_date.is_(None), User.membership_expiry_date > now)
                )
            elif filter_type == 'expired':
                query = query.filter(
                    User.is_member == True,
                    User.membership_expiry_date < now
                )
            elif filter_type == 'admins':
                query = query.filter(User.is_admin == True)
            
            # Apply sorting
            if sort == 'name':
                query = query.order_by(User.name.desc() if order == 'desc' else User.name.asc())
            elif sort == 'email':
                query = query.order_by(User.email.desc() if order == 'desc' else User.email.asc())
            elif sort == 'join_date':
                query = query.order_by(User.join_date.desc() if order == 'desc' else User.join_date.asc())
            elif sort == 'expiry_date':
                query = query.order_by(User.membership_expiry_date.desc() if order == 'desc' else User.membership_expiry_date.asc())
            
            # Get total count
            total = query.count()
            
            # Apply pagination
            offset = (page - 1) * per_page
            users = query.offset(offset).limit(per_page).all()
            
            return jsonify({
                'success': True,
                'users': [_admin_user_payload(user) for user in users],
                'pagination': {
                    'page': page,
                    'per_page': per_page,
                    'total': total,
                    'pages': (total + per_page - 1) // per_page
                }
            })
            
        finally:
            db.close()
            
    except Exception as e:
        logger.error(f"Error fetching users: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@admin_api_bp.route('/users/<int:user_id>', methods=['PUT'])
@require_admin
def update_user(admin_user, user_id):
    """Update user details (admin only)"""
    try:
        data = request.get_json()
        
        if not data:
            return jsonify({
                'success': False,
                'error': 'No data provided'
            }), 400
        
        db = next(get_db())
        try:
            user = db.query(User).filter(User.id == user_id).first()
            
            if not user:
                return jsonify({
                    'success': False,
                    'error': 'User not found'
                }), 404
            
            # Update fields
            if 'name' in data:
                user.name = data['name']
            if 'email' in data:
                # Check if email is already taken
                existing = db.query(User).filter(User.email == data['email'], User.id != user_id).first()
                if existing:
                    return jsonify({
                        'success': False,
                        'error': 'Email already in use'
                    }), 400
                user.email = data['email']
            if 'is_member' in data:
                user.is_member = data['is_member']
            if 'is_admin' in data:
                user.is_admin = data['is_admin']
            if 'newsletter' in data:
                user.newsletter = data['newsletter']
            if 'payment_status' in data:
                user.payment_status = data['payment_status']
            if 'membership_tier' in data:
                user.membership_tier = data['membership_tier']
            if 'membership_expiry_date' in data:
                try:
                    user.membership_expiry_date = _parse_membership_datetime(
                        data.get('membership_expiry_date'), 'Membership expiry date'
                    )
                except ValueError as exc:
                    return jsonify({'success': False, 'error': str(exc)}), 400
            fields_to_update = [
                'phone', 'address_line1', 'address_line2',
                'city', 'postal_code', 'country'
            ]
            for field in fields_to_update:
                if field in data:
                    setattr(user, field, data[field] or None)

            # Spouse / additional card fields
            if 'has_spouse_card' in data:
                user.has_spouse_card = bool(data['has_spouse_card'])
            spouse_card_fields = [
                'spouse_card_name', 'spouse_card_email', 'spouse_card_phone',
                'spouse_card_address_line1', 'spouse_card_address_line2',
                'spouse_card_city', 'spouse_card_postal_code', 'spouse_card_country'
            ]
            for field in spouse_card_fields:
                if field in data:
                    setattr(user, field, data[field] or None)

            # Preserve the old user fields for existing flows, but keep their
            # values derived from the canonical membership when it exists.
            membership = db.query(Membership).filter(Membership.owner_user_id == user.id).first()
            if user.is_member:
                membership = membership or ensure_membership_for_user(db, user)
                if 'membership_tier' in data:
                    membership.tier = user.membership_tier or membership.tier
                if 'membership_expiry_date' in data:
                    membership.valid_until = user.membership_expiry_date
                if 'payment_status' in data:
                    legacy_status = str(data.get('payment_status') or '').lower()
                    if legacy_status in {'active', 'pending', 'cancelled'}:
                        membership.state = legacy_status
                    elif legacy_status == 'expired':
                        membership.state = 'active'
                        membership.valid_until = min(
                            membership.valid_until or utcnow_naive(), utcnow_naive()
                        )
                sync_legacy_user_membership(user, membership)
            elif membership:
                membership.state = 'cancelled'
                sync_legacy_user_membership(user, membership)
            
            user.updated_at = datetime.now(timezone.utc)
            db.commit()
            db.refresh(user)
            
            return jsonify({
                'success': True,
                'message': 'User updated successfully',
                'user': _admin_user_payload(user)
            })
            
        finally:
            db.close()
            
    except Exception as e:
        logger.error(f"Error updating user {user_id}: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@admin_api_bp.route('/users/<int:user_id>/membership', methods=['GET'])
@require_admin
def get_user_membership(admin_user, user_id):
    """Return complete staff-only membership, card and renewal information."""
    db = next(get_db())
    try:
        target_user = db.query(User).filter(User.id == user_id).first()
        if not target_user:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        membership = db.query(Membership).filter(Membership.owner_user_id == target_user.id).first()
        if membership is None and target_user.is_member:
            membership = ensure_membership_for_user(db, target_user)
            db.commit()
            db.refresh(membership)
        return jsonify({
            'success': True,
            'membership': membership_summary(
                membership, include_full_card_numbers=True, include_renewals=True
            ) if membership else None,
        })
    finally:
        db.close()


@admin_api_bp.route('/users/<int:user_id>/membership/number', methods=['PUT'])
@require_admin
def set_membership_number_route(admin_user, user_id):
    """Set or clear the one shared membership number for a membership.

    The number is printed on every physical card; unchanged by card holder
    edits and by in-club renewals.
    """
    data = request.get_json() or {}
    db = next(get_db())
    try:
        target_user = db.query(User).filter(User.id == user_id).first()
        if not target_user:
            return jsonify({'success': False, 'error': 'User not found'}), 404

        membership = ensure_membership_for_user(db, target_user)
        raw_number = data.get('membership_number')
        if raw_number in (None, ''):
            if any(card.linked_user_id for card in membership.cards):
                return jsonify({'success': False, 'error': 'Unlink or retire the cards before clearing the membership number.'}), 400
            membership.membership_number = None
            for card in membership.cards:
                card.card_number = None
                if card.state not in {'lost', 'replaced', 'retired'}:
                    card.state = 'pending_assignment'
                    card.issued_at = None
        else:
            try:
                set_membership_number(db, membership, raw_number)
            except ValueError as exc:
                db.rollback()
                return jsonify({'success': False, 'error': str(exc)}), 400

        db.commit()
        db.refresh(membership)
        return jsonify({
            'success': True,
            'message': 'Membership number saved. Every card on this membership now shares it.',
            'membership': membership_summary(membership, include_full_card_numbers=True, include_renewals=True),
        })
    except Exception as exc:
        db.rollback()
        logger.error('Error setting membership number for user %s: %s', user_id, exc, exc_info=True)
        return jsonify({'success': False, 'error': 'Could not save the membership number.'}), 500
    finally:
        db.close()


@admin_api_bp.route('/users/<int:user_id>/membership/cards', methods=['POST'])
@require_admin
def add_membership_card(admin_user, user_id):
    """Create an additional physical card under an existing membership.

    Every card on a membership shares the same printed membership number, so
    the number is never entered on the card itself — a new card inherits the
    membership number when one has been assigned.
    """
    data = request.get_json() or {}
    role = str(data.get('role') or 'additional').strip().lower()
    if role not in CARD_ROLES:
        return jsonify({'success': False, 'error': 'Card role must be primary or additional.'}), 400

    db = next(get_db())
    try:
        target_user = db.query(User).filter(User.id == user_id).first()
        if not target_user:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        if not target_user.is_member:
            return jsonify({'success': False, 'error': 'Give this user a membership before issuing a card.'}), 400

        membership = ensure_membership_for_user(db, target_user)
        if role == 'primary' and any(card.card_role == 'primary' for card in membership.cards):
            return jsonify({'success': False, 'error': 'This membership already has a primary card. Edit or replace it instead.'}), 400

        card_number = membership.membership_number
        card = MembershipCard(
            membership_id=membership.id,
            card_role=role,
            state='issued' if card_number else 'pending_assignment',
            card_number=card_number,
            holder_name=(data.get('holder_name') or (target_user.name if role == 'primary' else '')).strip() or None,
            holder_email=(data.get('holder_email') or (target_user.email if role == 'primary' else '')).strip().lower() or None,
            issued_at=utcnow_naive() if card_number else None,
        )
        db.add(card)
        db.commit()
        db.refresh(card)
        return jsonify({'success': True, 'message': 'Membership card added. It shares the membership number.', 'card': card_summary(card, include_full_number=True)})
    except Exception as exc:
        db.rollback()
        logger.error('Error adding membership card for user %s: %s', user_id, exc, exc_info=True)
        return jsonify({'success': False, 'error': 'Could not add the membership card.'}), 500
    finally:
        db.close()


@admin_api_bp.route('/membership-cards/<int:card_id>', methods=['PUT'])
@require_admin
def update_membership_card(admin_user, card_id):
    """Issue, correct or retire a physical card without changing membership expiry."""
    data = request.get_json() or {}
    db = next(get_db())
    try:
        card = db.query(MembershipCard).filter(MembershipCard.id == card_id).first()
        if not card:
            return jsonify({'success': False, 'error': 'Membership card not found'}), 404

        if 'card_number' in data:
            raw_number = data.get('card_number')
            membership = card.membership
            if raw_number in (None, ''):
                if membership and any(c.linked_user_id for c in membership.cards):
                    return jsonify({'success': False, 'error': 'Unlink or retire the cards before clearing the membership number.'}), 400
                if membership:
                    membership.membership_number = None
                card.card_number = None
                for sibling in (membership.cards if membership else [card]):
                    sibling.card_number = None
                    if sibling.state not in {'lost', 'replaced', 'retired'}:
                        sibling.state = 'pending_assignment'
                        sibling.issued_at = None
            else:
                try:
                    set_membership_number(db, membership, raw_number)
                except ValueError as exc:
                    db.rollback()
                    return jsonify({'success': False, 'error': str(exc)}), 400

        if 'role' in data:
            role = str(data.get('role') or '').strip().lower()
            if role not in CARD_ROLES:
                return jsonify({'success': False, 'error': 'Card role must be primary or additional.'}), 400
            card.card_role = role
        if 'holder_name' in data:
            card.holder_name = str(data.get('holder_name') or '').strip()[:255] or None
        if 'holder_email' in data:
            card.holder_email = str(data.get('holder_email') or '').strip().lower()[:255] or None

        if 'state' in data:
            state = str(data.get('state') or '').strip().lower()
            if state not in CARD_STATES:
                return jsonify({'success': False, 'error': 'Invalid card state.'}), 400
            if state == 'issued' and not card.card_number:
                return jsonify({'success': False, 'error': 'Enter the printed number before issuing this card.'}), 400
            if state == 'linked' and not card.linked_user_id:
                return jsonify({'success': False, 'error': 'Only the cardholder can link this card to a website account.'}), 400
            if state in {'lost', 'replaced', 'retired'}:
                card.linked_user_id = None
                card.linked_at = None
            card.state = state

        db.commit()
        db.refresh(card)
        return jsonify({'success': True, 'message': 'Membership card updated.', 'card': card_summary(card, include_full_number=True)})
    except Exception as exc:
        db.rollback()
        logger.error('Error updating membership card %s: %s', card_id, exc, exc_info=True)
        return jsonify({'success': False, 'error': 'Could not update the membership card.'}), 500
    finally:
        db.close()


@admin_api_bp.route('/users/<int:user_id>/membership/renewals', methods=['POST'])
@require_admin
def record_club_membership_renewal(admin_user, user_id):
    """Record a physical in-club renewal and update every linked card's shared membership period."""
    data = request.get_json() or {}
    try:
        renewed_at = _parse_membership_datetime(data.get('renewed_at'), 'Renewal date') or utcnow_naive()
        valid_until = _parse_membership_datetime(data.get('valid_until'), 'Valid until', required=True)
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    if valid_until <= renewed_at:
        return jsonify({'success': False, 'error': 'Valid until must be after the physical renewal date.'}), 400

    db = next(get_db())
    try:
        target_user = db.query(User).filter(User.id == user_id).first()
        if not target_user:
            return jsonify({'success': False, 'error': 'User not found'}), 404

        target_user.is_member = True
        membership = ensure_membership_for_user(db, target_user)
        membership.state = 'active'
        membership.valid_from = renewed_at
        membership.valid_until = valid_until
        renewal = MembershipRenewal(
            membership_id=membership.id,
            recorded_by_user_id=admin_user.id,
            source='club',
            renewed_at=renewed_at,
            valid_until=valid_until,
            note=str(data.get('note') or '').strip()[:500] or None,
        )
        db.add(renewal)
        sync_legacy_user_membership(target_user, membership)
        db.commit()
        db.refresh(membership)
        return jsonify({
            'success': True,
            'message': 'In-club renewal recorded. All cards on this membership now share the new valid-until date.',
            'membership': membership_summary(membership, include_full_card_numbers=True, include_renewals=True),
        })
    except Exception as exc:
        db.rollback()
        logger.error('Error recording club renewal for user %s: %s', user_id, exc, exc_info=True)
        return jsonify({'success': False, 'error': 'Could not record the club renewal.'}), 500
    finally:
        db.close()


@admin_api_bp.route('/users/<int:user_id>', methods=['DELETE'])
@require_admin
def delete_user(admin_user, user_id):
    """Delete a user (admin only)"""
    try:
        # Prevent deleting yourself
        if admin_user.id == user_id:
            return jsonify({
                'success': False,
                'error': 'Cannot delete your own account'
            }), 400
        
        db = next(get_db())
        try:
            user = db.query(User).filter(User.id == user_id).first()
            
            if not user:
                return jsonify({
                    'success': False,
                    'error': 'User not found'
                }), 404
            
            db.delete(user)
            db.commit()
            
            return jsonify({
                'success': True,
                'message': 'User deleted successfully'
            })
            
        finally:
            db.close()
            
    except Exception as e:
        logger.error(f"Error deleting user {user_id}: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


# ----- Content Management API -----

@admin_api_bp.route('/content', methods=['GET'])
@require_admin
def get_all_content_snippets(user):
    """Get all content snippets (admin only)"""
    try:
        db = next(get_db())
        try:
            snippets = db.query(ContentSnippet).all()
            
            return jsonify({
                'success': True,
                'snippets': [s.to_dict() for s in snippets]
            })
            
        finally:
            db.close()
            
    except Exception as e:
        logger.error(f"Error fetching content snippets: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@admin_api_bp.route('/content/<string:key>', methods=['GET'])
@require_admin
def get_content_snippet(user, key):
    """Get a specific content snippet (admin only)"""
    try:
        db = next(get_db())
        try:
            snippet = db.query(ContentSnippet).filter(ContentSnippet.key == key).first()
            
            if not snippet:
                return jsonify({
                    'success': False,
                    'error': 'Content snippet not found'
                }), 404
            
            return jsonify({
                'success': True,
                'snippet': snippet.to_dict()
            })
            
        finally:
            db.close()
            
    except Exception as e:
        logger.error(f"Error fetching content snippet {key}: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@admin_api_bp.route('/content/<string:key>', methods=['PUT'])
@require_admin
def update_content_snippet(admin_user, key):
    """Update a content snippet (admin only)"""
    try:
        data = request.get_json()
        
        if not data or 'content' not in data:
            return jsonify({
                'success': False,
                'error': 'Content is required'
            }), 400
        
        db = next(get_db())
        try:
            snippet = db.query(ContentSnippet).filter(ContentSnippet.key == key).first()
            
            if not snippet:
                return jsonify({
                    'success': False,
                    'error': 'Content snippet not found'
                }), 404
            
            # Update content
            snippet.content = data['content']
            if 'description' in data:
                snippet.description = data['description']
            snippet.updated_at = datetime.now(timezone.utc)
            
            db.commit()
            db.refresh(snippet)
            
            return jsonify({
                'success': True,
                'message': 'Content snippet updated successfully',
                'snippet': snippet.to_dict()
            })
            
        finally:
            db.close()
            
    except Exception as e:
        logger.error(f"Error updating content snippet {key}: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


# ----- AI Help Assistant -----

@admin_api_bp.route('/help/chat', methods=['POST'])
@require_admin
def ai_help_chat(user):
    """AI Help assistant for admin panel (admin only)"""
    import os
    from openai import OpenAI
    
    try:
        data = request.get_json()
        
        if not data or 'message' not in data:
            return jsonify({
                'success': False,
                'error': 'Message is required'
            }), 400
        
        user_message = data['message']
        conversation_history = data.get('history', [])
        
        # Check if OpenAI API key is configured
        openai_api_key = os.environ.get('OPENAI_API_KEY')
        if not openai_api_key:
            return jsonify({
                'success': False,
                'error': 'OpenAI API key not configured'
            }), 500
        
        # Initialize OpenAI client
        openai_base_url = os.environ.get('OPENAI_BASE_URL')
        if openai_base_url:
            client = OpenAI(api_key=openai_api_key, base_url=openai_base_url)
        else:
            client = OpenAI(api_key=openai_api_key)
        model = os.environ.get('OPENAI_MODEL', 'gpt-3.5-turbo')

        # Fetch current content, sponsors, stats, and events
        current_content = ""
        current_sponsors = ""
        current_stats = ""
        current_events = ""
        
        db = next(get_db())
        try:
            # Get all content snippets
            snippets = db.query(ContentSnippet).all()
            if snippets:
                current_content = "Current Website Content:\n"
                for snippet in snippets:
                    current_content += f"- {snippet.key}: {snippet.content}\n"
            
            # Get all active sponsors
            sponsors = db.query(Sponsor).filter(Sponsor.is_active == True).all()
            if sponsors:
                current_sponsors = "Current Active Sponsors:\n"
                for sponsor in sponsors:
                    current_sponsors += f"- {sponsor.name} ({sponsor.website_url or 'no url'})\n"
            
            # Get user statistics
            now = datetime.now(timezone.utc)
            total_users = db.query(User).count()
            total_members = db.query(User).filter(User.is_member == True).count()
            active_members = db.query(User).filter(
                User.is_member == True,
                User.payment_status == 'active',
                or_(User.membership_expiry_date.is_(None), User.membership_expiry_date > now)
            ).count()
            expired_members = db.query(User).filter(
                User.is_member == True,
                User.membership_expiry_date < now
            ).count()
            newsletter_subscribers = db.query(User).filter(User.newsletter == True).count()
            admin_users = db.query(User).filter(User.is_admin == True).count()
            
            current_stats = f"""Current User Statistics:
- Total users registered: {total_users}
- Total members: {total_members}
- Active members: {active_members}
- Expired members: {expired_members}
- Newsletter subscribers: {newsletter_subscribers}
- Admin users: {admin_users}
"""
            
            # Get event statistics and list
            total_events = db.query(Event).count()
            published_events = db.query(Event).filter(Event.is_published == True).count()
            upcoming_events = db.query(Event).filter(
                Event.is_published == True,
                Event.date >= now
            ).order_by(Event.date.asc()).limit(10).all()
            
            current_events = f"""Current Event Statistics:
- Total events: {total_events}
- Published events: {published_events}
- Upcoming published events: {len(upcoming_events)}

"""
            
            if upcoming_events:
                current_events += "Upcoming Events:\n"
                for event in upcoming_events:
                    current_events += f"- {event.title} (Date: {event.date.strftime('%Y-%m-%d')}, Location: {event.location or 'Not specified'})\n"
            else:
                current_events += "No upcoming events currently published.\n"
                    
        finally:
            db.close()
        
        # System context about the admin panel
        base_system_context = """You are a helpful AI assistant for the WOVCC (Wickersley Old Village Cricket Club) website admin panel. 
Your role is to help administrators understand and use the various features available to them. Keep your answers simple and do not use technical language.

**IMPORTANT INSTRUCTIONS:**
- ONLY provide information that is explicitly included in this system prompt
- If you are asked about specific data (like exact numbers, specific events, or detailed statistics) that is not provided below, you MUST say "I don't have access to that specific information right now, but you can find it in the [relevant tab name] tab of the admin panel"
- DO NOT make up or guess any numbers, statistics, event details, or other specific information
- DO NOT hallucinate or invent information
- If the information is provided in the sections below (Current Website Content, Current Active Sponsors, Current User Statistics, Current Event Statistics), you can reference it
- Be helpful by directing users to where they can find information in the admin panel

**Admin Panel Features:**

1. **Live Matches Tab**
   - Purpose: Control live match display on the homepage
   - Features:
     * Toggle live section on/off (shows/hides live match info on homepage)
     * Select which match is currently being played
     * Add optional external livestream URL (e.g., YouTube)
     * Play-Cricket widgets automatically display for all today's matches
   - How to use:
     1. Turn on the live toggle
     2. Select the current match from the dropdown
     3. Optionally add a livestream URL
     4. Click "Save Configuration"

2. **User Management Tab**
   - Purpose: Manage all registered users and memberships
   - Features:
     * View all users with filtering (all, members, active, expired, admins, non-members)
     * Search users by name or email
     * Edit user details (name, email, membership tier, payment status, expiry date)
     * Toggle user flags (is_member, is_admin, newsletter)
     * Delete users (cannot delete yourself)
   - User Fields:
     * Name, Email (required)
     * Membership Tier: Annual Member, Social Member, Junior Member, Honorary Member
     * Payment Status: pending, active, expired, cancelled
     * Membership Expiry Date
     * Is Member (boolean)
     * Is Admin (boolean)
     * Newsletter Subscriber (boolean)
   - Statistics displayed:
     * Total members, Active members, Expired members
     * New members this month, Newsletter subscribers
     * Expiring soon (within 30 days)

3. **Events Tab**
   - Purpose: Create and manage club events
   - Features:
     * Create new events with full details
     * Edit existing events
     * Delete events
     * View interested users for each event
     * Publish/unpublish events
     * Create recurring events (daily, weekly, monthly)
     * AI-powered description generation
   - Event Fields:
     * Title (required)
     * Short Description (required, max 255 chars)
     * Long Description (required, Markdown supported)
     * Date (required)
     * Time (optional)
     * Location (optional)
     * Category (optional, e.g., Training, Social, Match Day, Fundraiser)
     * Image upload (PNG, JPG, WebP, max 5MB - auto-optimized)
     * Published status (boolean)
   - Recurring Events:
     * Pattern: daily, weekly, monthly
     * End date required
     * Generates up to 12 occurrences
     * Each occurrence is a separate event linked to parent

4. **Content Tab (CMS)**
   - Purpose: Edit website text content without touching code
   - Features:
     * Edit homepage hero title and subtitle
     * Edit 4 paragraphs in the "About" section
     * Edit footer opening hours
     * Add festive opening hours (Christmas / New Year) - hidden when blank
     * Changes appear immediately on the site
   - Available Snippets:
     * homepage_hero_title - Main welcome message
     * homepage_hero_subtitle - Tagline under title
     * homepage_about_p1 - First about paragraph
     * homepage_about_p2 - Women's section info
     * homepage_about_p3 - Junior teams info
     * homepage_about_p4 - Membership info
     * footer_opening_hours - Opening hours (HTML <br> tags supported)
     * footer_christmas_hours - Optional Christmas opening hours (HTML allowed)
     * footer_new_year_hours - Optional New Year opening hours (HTML allowed)
   - How to edit:
     1. Click edit icon next to snippet
     2. Modify text in textarea
     3. Use basic HTML if needed (<br>, <strong>, <em>)
     4. Click "Update Content"

**General Admin Panel Info:**
- Access: Must be logged in as an admin user
- Navigation: Tabs at top to switch between sections
- Authentication: All changes require admin privileges
- Auto-save: No auto-save - always click save/update buttons
- Permissions: Only admins can access this panel

**Common Questions:**
- "How do I add a new admin?" - Edit user in User Management tab, check "Is Admin" box
- "How do I show a live match?" - Go to Live Matches tab, toggle on, select match, save
- "How do I change homepage text?" - Go to Content tab, edit the relevant snippet
- "How do I create an event?" - Go to Events tab, click "Create Event", fill form
- "Where are opening hours?" - Content tab, edit "footer_opening_hours" snippet

Answer questions clearly and concisely. If asked about features not listed here, politely say you don't have information about that feature."""

        system_context = f"{base_system_context}\n\n---\n\n**CURRENT LIVE DATA FROM THE SYSTEM:**\n\n{current_stats}\n{current_events}\n{current_content}\n{current_sponsors}\n\n---\n\nRemember: Only use the information provided above. If asked about something not included, direct users to the appropriate admin panel tab."

        # Build messages for OpenAI
        messages = [
            {"role": "system", "content": system_context}
        ]
        
        # Add conversation history (limit to last 10 messages to avoid token limits)
        for msg in conversation_history[-10:]:
            messages.append({
                "role": msg.get('role', 'user'),
                "content": msg.get('content', '')
            })
        
        # Add current user message
        messages.append({
            "role": "user",
            "content": user_message
        })
        
        # Call OpenAI API
        response = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.7
        )
        
        assistant_message = response.choices[0].message.content
        
        return jsonify({
            'success': True,
            'message': assistant_message,
            'tokens_used': response.usage.total_tokens
        })
        
    except Exception as e:
        logger.error(f"Error in AI help chat: {e}")
        return jsonify({
            'success': False,
            'error': f'Failed to get AI response: {str(e)}'
        }), 500
# WOVCC Membership Cards and Public Pages Implementation Plan

> **For Hermes:** Execute directly in the release worktree. The user did not ask for subagent-driven execution.

**Goal:** Make physical membership cards and in-club renewal records first-class, then improve the membership dashboard, event discovery/editor and match-centre navigation around the data the club actually has.

**Architecture:** `Membership` becomes the canonical entitlement record, with one owner account, one renewal/expiry period and one or more physical `MembershipCard` rows. Printed card numbers are entered by staff, then an authenticated eligible account can link its own issued card number without changing entitlement. Existing `users` membership fields remain synchronised during this release for backward compatibility with the auth/navbar flow.

**Tech Stack:** Flask, SQLAlchemy, Alembic, PostgreSQL, vanilla JavaScript, Jinja templates, Docker Compose.

---

## Non-negotiable business rules

- A renewal is always completed physically at the club. There is no website checkout or member self-confirmation for renewals.
- One renewal extends the single `Membership`, so every attached `MembershipCard` shares the same expiry date.
- Card numbers are printed physical identifiers, not credentials. Entering one must never grant a renewal, change an expiry date or reveal another holder's information.
- Do not invent card numbers during migration. Existing primary and additional-card records become pending-assignment cards with no number.
- Staff can record card numbers and in-club renewals. The member dashboard is read-only for entitlement and contains only an `Add your membership card` linking action.

## Task 1: Add reusable membership domain helpers

**Objective:** Keep card-number normalisation, status calculation and legacy-field synchronisation in one module.

**Files:**
- Create: `backend/membership_service.py`
- Create: `backend/tests/test_membership_service.py`

**Steps:**
1. Add a failing test for `normalise_card_number(' wovcc- 001 ') == 'WOVCC001'`, invalid punctuation and empty input.
2. Add failing tests for computed active, expiring soon, expired and cancelled membership summaries.
3. Implement `normalise_card_number`, `membership_status`, `ensure_membership_for_user`, `sync_legacy_user_membership` and serialisation helpers.
4. Run `docker compose exec -T web pytest -q tests/test_membership_service.py` after copying the worktree to the release server.

**Implementation shape:**
```python
CARD_NUMBER_RE = re.compile(r'^[A-Z0-9]{3,64}$')

def normalise_card_number(value):
    value = re.sub(r'[\s-]+', '', (value or '')).upper()
    if not CARD_NUMBER_RE.fullmatch(value):
        raise ValueError('Enter the card number exactly as printed on the card.')
    return value
```

## Task 2: Add canonical membership tables and safe backfill migration

**Objective:** Preserve the current 124 user memberships and 25 historical additional-card purchases without manufacturing a card number.

**Files:**
- Modify: `backend/database.py`
- Create: `backend/migrations/versions/009_membership_cards.py`

**Steps:**
1. Add `Membership`, `MembershipCard` and `MembershipRenewal` SQLAlchemy models plus relationships from `User`.
2. Create `memberships` with a unique `owner_user_id`, tier/state and `valid_from`/`valid_until`.
3. Create `membership_cards` with nullable unique `card_number`, `membership_id`, optional linked website account, holder name/email, role (`primary`/`additional`) and lifecycle status (`pending_assignment`/`issued`/`linked`/`lost`/`replaced`/`retired`).
4. Create `membership_renewals` with membership, `recorded_by_user_id`, `renewed_at`, `valid_until`, source fixed to `club`, and optional note.
5. In the migration, create one membership and one pending primary card for each existing member user. Create one pending additional card only where `has_spouse_card` is true. Copy known holder name/email, leave `card_number` NULL.
6. Add indexes for card number, membership state and renewal lookup. Use foreign keys that preserve a card if a linked website account is deleted (`SET NULL`) and remove membership children only when the membership owner is removed.
7. Verify migration upgrade/downgrade against a disposable database before production.

## Task 3: Keep signup and additional-card purchase flows in sync

**Objective:** New paid signups and existing additional-card purchases create the correct pending physical-card records.

**Files:**
- Modify: `backend/routes_api_webhooks.py`
- Modify: `backend/membership_service.py`

**Steps:**
1. After initial checkout creates/updates a `User`, call `ensure_membership_for_user` and create the primary pending card if missing.
2. When the initial checkout includes an additional card, create an additional pending card with the supplied holder name/email if a matching pending card does not already exist.
3. When the additional-card-only webhook completes, create an additional pending card rather than relying solely on `has_spouse_card` fields.
4. Keep legacy `has_spouse_card` data populated for the current join/account flow while all new dashboard/admin card reads use the new tables.

## Task 4: Add authenticated member and staff APIs

**Objective:** Make direct eligible card linking safe and give staff a traceable in-club renewal workflow.

**Files:**
- Modify: `backend/routes_api_auth.py`
- Modify: `backend/routes_api_admin.py`
- Modify: `backend/database.py`
- Test: `backend/tests/test_membership_service.py`

**Member endpoints:**
- `GET /api/user/membership`: return the current entitlement and masked cards.
- `POST /api/user/membership/cards/link`: accept `card_number`; link only an issued/unlinked card belonging to the logged-in owner membership or cardholder email; never modify state/expiry.

**Admin endpoints:**
- `GET /api/admin/users/<id>/membership`: complete membership, cards and renewal history.
- `POST /api/admin/users/<id>/membership/cards`: add a pending/issued primary or additional card.
- `PUT /api/admin/membership-cards/<id>`: set/replace a printed number, holder details or lifecycle state.
- `POST /api/admin/users/<id>/membership/renewals`: record an in-club renewal, set canonical membership expiry and synchronise legacy User fields.

**Guardrails:**
- Return generic errors for unavailable/already-linked card numbers. Do not identify another cardholder.
- Reject a member attempting to link a number that belongs to another membership.
- Audit only staff renewal records. Do not expose a member renewal button.
- Make user-list searching match card number as well as name/email.

## Task 5: Replace the membership dashboard’s legacy status view

**Objective:** Render verified entitlement data rather than static `Active` markup or client-side payment heuristics.

**Files:**
- Modify: `backend/templates/membership.html`
- Modify: `scripts/pages.js`
- Modify: `scripts/auth.js`

**Steps:**
1. Replace the initial active badge with `Loading membership…` and always fetch `GET /api/user/membership` after authentication.
2. Show the single verified status, valid-until date, days remaining and clear physical-renewal instruction.
3. Add `My membership cards`: card role, masked number, assignment state and a compact form for `Add your membership card`.
4. On direct linking, refresh the membership endpoint and show a local success/error status.
5. Keep the existing contact, email-change, logout and account deletion functions.
6. Keep the additional-card purchase flow visible only where the member has no additional-card record, but update its explanatory copy to say all cards share one membership and renewal date.

## Task 6: Extend the existing admin user workflow rather than create a separate app

**Objective:** Let staff see IDs, issue numbers and record physical renewals in the user context they already use.

**Files:**
- Modify: `backend/templates/admin.html`
- Modify: `scripts/admin-users.js`
- Modify: `backend/routes_api_admin.py`

**Steps:**
1. Add a concise `Cards` column in the users table: card number(s) or `Awaiting number`, plus count/status.
2. In the user modal, replace the legacy additional-card checkbox/editor as the primary workflow with a Membership section.
3. Render card rows with role, holder, number, status and edit controls.
4. Add an `Add card` control, defaulting to a pending card until staff enters its printed number.
5. Add `Record in-club renewal` with renewal date, valid-until date and note. The action must create a renewal history row and update status/expiry together.
6. Retain legacy fields in the backend only for compatibility, not as the staff-facing source of truth.

## Task 7: Improve Events discovery and essential-first creation

**Objective:** Make event information visible before JavaScript, surface key visit/booking facts, and reduce first-time admin friction without another modal rewrite.

**Files:**
- Modify: `backend/routes_pages.py`
- Modify: `backend/templates/events.html`
- Modify: `scripts/events.js`
- Modify: `backend/templates/admin.html`
- Modify: `scripts/admin-events.js`

**Steps:**
1. Render a visible server-side upcoming-event section with real semantic links and metadata, not only `<noscript>` cards. Hide it only after client hydration succeeds.
2. Add a featured `Next up` event block and category chips based on published categories.
3. Extend cards with a date tile, admission/free state, booking cue, performer and attendance mode where those fields exist.
4. Keep past events behind an explicit collapsed control initially.
5. Add a non-persisted event-format preset at the start of the editor (`Quiz night`, `Live sport`, `Live music`, `Match day`, `Community`, `Other`) to prefill category/venue/admission defaults. Do not add a needless database field.
6. Keep the existing lifecycle metadata and recurrence validation intact.

## Task 8: Improve match-centre orientation and shareable filtering

**Objective:** Make the next fixture and selected team obvious without duplicating Play-Cricket scorecard detail.

**Files:**
- Modify: `backend/routes_pages.py`
- Modify: `backend/templates/matches.html`
- Modify: `scripts/pages.js`

**Steps:**
1. Pass a small fixture/results snapshot to the template for a semantic, server-rendered `Next match` block.
2. Add server-rendered team chips as the primary selector, while retaining the select control as accessible fallback.
3. Initialise selected team and tab from `?team=<id>&view=fixtures|results`.
4. Update the URL when filters/tabs change and keep the next-match panel in step with the selected team.
5. Keep external Play-Cricket links and make clear that detailed scorecards remain there.

## Task 9: Deployment and verification gate

**Objective:** Deploy without replacing PostgreSQL or losing existing memberships.

**Files:**
- Modify: all above
- Create: current commit and release backup record

**Steps:**
1. Create a timestamped source and database backup on the VPS.
2. Run syntax/compilation checks and focused membership/event tests locally and in the container.
3. Review `git diff --check`, migration SQL/current revision and application health before deploying.
4. Upload the worktree, build the web image, run `alembic upgrade head`, then use authenticated/local smoke calls for the new API shape and public HTTP checks.
5. Confirm database revision, container health, live endpoint status and clean worktree before reporting.

## Acceptance criteria

- Existing users retain their expiry, membership tier and extra-card status.
- Every existing member has a membership row and one pending primary physical-card record; existing additional-card buyers have a second pending record.
- No card numbers are fabricated or exposed to unrelated users.
- A member entering their valid issued number links it to their account without renewing anything.
- Staff can see a user’s card IDs, issue/edit them and record an in-club renewal with an audit entry.
- `/membership` never flashes `Active`; it shows a verified status based on canonical expiry.
- `/events` contains visible server-rendered event links and useful event metadata before JavaScript runs.
- `/matches` has a next-match summary and URL-persistent team/tab selection.

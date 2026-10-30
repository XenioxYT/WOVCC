# WOVCC newsletter

The workspace is at `/admin?tab=newsletter`. It uses the same teal, gold and crest
as the website and generates table-based HTML and a plain-text alternative.

## Using the workspace

1. Compose an edition with Spotlight, Classic or Digest. Choose a section to
   edit its heading, visibility, item count or date range. Move sections with the
   arrow buttons. Add text or image sections as needed.
2. The rich text editor supports headings, links, lists, alignment and image
   uploads at the cursor. Click an inserted image to edit its description, width
   or alignment. Image sections have the same controls plus a caption.
3. Check the desktop/mobile preview and choose an edition date to inspect its
   content. Events/fixtures start on that date; results cover the days before it.
   Empty generated sections, drafts, cancelled events and postponed events are
   omitted. Cricket data is read from `ScrapedData`, the website's existing cache.
4. Save the design. **Send me a test** sends only to the signed-in admin's email.
   **Send this edition** queues a reviewed edition for the full active audience.
5. Set the weekly day and time under **Schedule & audience**, then save. Tuesday
   at 10:00 Europe/London is the initial setting; automatic sending starts paused.
   UK daylight saving time is handled automatically. Saved text/images are reused
   until edited; automatic sections use fresh database content for each edition.

## Switching from Mailchimp

The Mailchimp import reads the existing configured audience, including subscribed,
unsubscribed, pending and cleaned addresses. Cleaned addresses become bounced
suppressions. Existing local opt-outs are never reactivated by a repeated import.
Existing member opt-ins are seeded only when their address has no imported record.
New website subscriptions, signup consent, profile/admin preference changes, email
changes and unsubscribe links use the local audience.

The free Brevo plan allows 300 emails per day across the account, including
transactional mail. The current audience exceeds that limit. Upgrade Brevo before
selecting **Paid** in the workspace; that selection does not upgrade the account.
Brevo's monthly allowance continues to apply. Allow for five Tuesday editions in
some months, plus signup confirmations, account emails and the Sunday report.

After reviewing a test and refreshing the audience, stop the old Mailchimp send
schedule, enable weekly sending here, and save. No campaign is sent by the import,
the migration or deployment. The local daily counter counts this website's SMTP
submissions; it cannot see sends from other applications sharing the Brevo account.
The default reserve keeps 25 daily sends available for account mail on the free plan.

Brevo limits: <https://help.brevo.com/hc/en-us/articles/208580669-FAQs-What-are-the-limits-of-the-Free-plan>

## Implementation

- `newsletter_content.py`: document validation and rich text sanitization.
- `newsletter_audience.py`: local consent and the read-only Mailchimp import.
- `newsletter_service.py`: content selection, rendering, scheduling and delivery.
- `routes_api_newsletter.py`: authenticated admin APIs, uploads and signed opt-outs.
- `templates/admin/newsletter.html`, `scripts/admin-newsletter.js` and
  `styles/admin-newsletter.css`: the scoped admin workspace.
- `templates/emails/newsletter.html`: responsive email with inline styles. Local
  WebP/AVIF assets are converted to cached PNGs; uploads are re-encoded as JPEG/PNG.
- Quill 2.0.3 is vendored locally with its BSD license. No editor CDN is required.

`report_scheduler.py` checks newsletter work once per minute alongside the existing
Sunday report. The scheduler mounts the same application/uploads directory as web.
A database advisory lock allows only one sender across processes. Each edition has
a unique calendar-date key, an immutable HTML/text snapshot and one delivery row per
subscriber. Double-clicking send or restarting a worker does not create another copy.
Consent is checked again before each submission. Unsubscribe URLs use a separate
signing salt with the existing JWT secret and support RFC 8058 POST requests. GET
opens a confirmation page so email scanners cannot silently unsubscribe readers.

SMTP rejection pauses the campaign. An interrupted/ambiguous submission is marked
`uncertain` and is never retried automatically. Inspect Brevo's logs before any
manual remediation. **Resume remaining** retries only clearly rejected/pending
deliveries; **Cancel** stops further submissions (one already in flight may finish).
The history counts SMTP acceptance, not inbox delivery or opens. Brevo continues to
provide its own delivery reporting. Schedules older than 12 hours are skipped after
extended downtime to avoid sending an old edition unexpectedly.

## Deployment and checks

Apply migration `012_newsletter` before restarting the web and scheduler containers.
Install from `requirements.txt`; Bleach's CSS extra supplies safe inline formatting.
Existing environment variables provide SMTP, Mailchimp import credentials and the
signing secret. No new credentials are required for SMTP delivery.

```sh
PYTHONPATH=backend DATABASE_URL=sqlite:// JWT_SECRET_KEY=newsletter-tests-only-secret \
  .venv/bin/pytest -q backend/tests/test_newsletter.py backend/tests/test_event_schema.py \
  backend/tests/test_time_utils.py backend/tests/test_membership_service.py
```

Tests use isolated databases and mocked SMTP. They do not send real emails.

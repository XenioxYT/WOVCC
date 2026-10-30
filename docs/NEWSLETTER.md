# WOVCC newsletter

The workspace is `/admin?tab=newsletter`. It uses the website's teal, gold and
crest, with responsive email HTML and a plain-text alternative.

## Compose and schedule

**Header & sign-off** sets the headline plus an optional introduction, header
label and closing banner (message, button text and link). Leave an optional field
blank to hide it; clearing both the message and button text removes the banner.
Choose Spotlight, Classic or Digest. Sections can be edited, hidden and moved.
Text sections support headings, links, lists, alignment and uploaded images at
the cursor. Click a photo to edit its description, size and alignment. Featured
image sections also have a caption. Uploads become PNG/JPEG; local WebP/AVIF
event assets are cached as PNG for compatibility with email clients.

Preview, then save. **Send me a test** sends only to the authenticated admin.
**Queue edition** freezes the edition's HTML/text and queues one copy per eligible
contact. The edition date must match the weekly start day when groups are on.
Automatic sections use published events and the existing cricket cache. Empty
sections, cancelled events and postponed events are omitted. Saved custom text
and images remain until edited; an already queued edition remains unchanged.

## Fixed weekday groups

The schedule starts Monday at 10:00 Europe/London. UK clock changes are handled
automatically. With Brevo Free's 300 daily sends and a reserve of 25, groups have
at most 275 recipients: Monday, then Tuesday, then Wednesday, etc. Groups are
stored per contact and copied into the delivery ledger. Existing people are not
reshuffled when others join. Unsubscribed/held contacts retain their slot for a
future opt-in; permanently invalid/bounced addresses release capacity. The
contacts table and export show the assigned weekday.

Other site mail uses the 25 reserved slots first: 10 account emails still leave
capacity for the full 275-person newsletter group. If other mail exceeds the
reserve, the 300-total cap takes precedence. The counter sees this website's SMTP
submissions, not other applications sharing the Brevo account. Newsletter sends
are capped at the lesser of the remaining newsletter budget and total allowance.

The scheduler checks once per minute. Future groups wait until their assigned
day/time, without manual resume. Copies that miss their assigned weekday are
skipped and reported instead of moving those people to another day. Temporary
SMTP failures retry after 15 minutes on that same day; after three failures the
address is held for review. Old unsent editions expire before the next week.

## Local contacts and cleanup

The final Mailchimp snapshot contains 955 full contact records from all three
audiences and 424 historical campaign reports, plus recent bounce activity.
Original source records retain merge fields, tags, permissions and statuses.
Duplicates across audiences become one local contact. Opt-outs and permanent
failures stay excluded; test-only/unconfirmed subscriptions are held for review.

The private export is outside the checkout under `/home/ubuntu/wovcc-backups/`.
`newsletter_migration.py` reads an offline export only. There is no Mailchimp
runtime API, import button or credential requirement. Website subscriptions,
signup consent, profile/admin updates, address changes and unsubscribe links
use the local audience.

**Check email addresses** checks syntax and receiving-domain DNS. Nonexistent
domains and explicit no-mail domains are excluded. Temporary DNS failures are
left unchanged; an absent MX is checked for the standard A/AAAA fallback. Cleanup
never deletes records, guesses corrected addresses or uses missing opens as
evidence that a mailbox is bad. Unsubscribed, permanently bounced and invalid
addresses are removed from the contacts table, search results and CSV exports.
Their suppression records stay internal so future imports and account changes
preserve opt-outs and known failures. Contacts awaiting confirmation or review
remain visible with their status and reason. **Export contacts** downloads the
remaining contacts with their assigned weekday.

Known SMTP invalid-recipient rejections suppress that contact and let the group
continue. Authentication, policy and ambiguous transport failures pause for
review. Accepted/uncertain submissions are never automatically resent. Signed
unsubscribe links support RFC 8058 POST; GET opens a confirmation page so mail
scanners cannot silently unsubscribe readers.

## Statistics and limitations

Statistics include estimated unique opens, image loads, unique link clicks,
queued/submitted counts, online reading time and imported campaign reports.
Local tracking requires no Brevo API key. Signed click links cannot be changed
into arbitrary redirects. Unsubscribe links bypass click tracking.

The reverse proxy must preserve the private/no-store response headers on
`/newsletter/` URLs, including `.gif` tracking pixels. The Nginx template uses a
`^~ /newsletter/` location so broad static-image caching rules cannot override it.
Verify the public response headers after changing proxy/CDN configuration.

An image load is not proof of a human reading an email: privacy features,
security scanners, image blocking and proxy caching affect counts. The page
labels them **estimated opens**. Time inside an email client cannot be measured.
The separate **online reading time** measures active visits to “Read this edition
online”: the tab must be visible/focused and recently interacted with. Heartbeats
are bounded by server elapsed time. IP addresses and user-agent histories are
not stored by these local engagement counters.

SMTP acceptance is separate from final delivery. Confirmed delivery and
asynchronous bounce/complaint feedback require a Brevo transactional webhook.
The Schedule section shows its URL and an admin-only authentication value.
Until connected, confirmed delivery is unavailable. Historical Mailchimp
delivery figures remain available as imported provider reports.

When account access is available, configure `delivered`, `hardBounce`,
`softBounce`, `blocked`, `spam`, `invalid`, `deferred` and `unsubscribed` events.
Use the displayed `X-WOVCC-Webhook-Token` header or Bearer auth with that value.
Callbacks validate the secret, match the custom delivery token, deduplicate
retries and ignore unrelated mail. Permanent bounces are suppressed immediately;
three consecutive soft-bounced editions are held for review. Callbacks never
cause an accepted email to be resent.

## Implementation and checks

- `newsletter_content.py`: validation and rich text sanitization.
- `newsletter_audience.py`: consent, suppression and stable group allocation.
- `newsletter_cleanup.py`: conservative syntax/DNS checks.
- `newsletter_service.py`: generation, snapshots, scheduling and durable delivery.
- `newsletter_analytics.py`: observed engagement, metrics and provider events.
- `newsletter_migration.py`: offline import of the final provider snapshot.
- `routes_api_newsletter.py`: admin APIs, uploads, signed links and web reading.
- `templates/admin/newsletter.html`, `scripts/admin-newsletter.js` and
  `styles/admin-newsletter.css`: the scoped admin workspace.
- `templates/emails/newsletter.html`: the email design.
- `scripts/newsletter-reader.js`: active time in the optional online edition.

Quill 2.0.3 is vendored with its license. Delivery uses the existing SMTP setup;
tracking/unsubscribe signatures use separate salts with the existing JWT secret.
A PostgreSQL advisory lock permits one sender. Recipient claims are committed
before SMTP so restarts do not create duplicates. The scheduler shares the web
service's source/uploads mount and continues to run the existing Sunday report.

Apply migrations 012 and 013 before restarting services. Run:

```sh
PYTHONPATH=backend DATABASE_URL=sqlite:// JWT_SECRET_KEY=newsletter-tests-only-secret \
  .venv/bin/pytest -q backend/tests/test_newsletter.py \
  backend/tests/test_newsletter_batches_stats.py backend/tests/test_event_schema.py \
  backend/tests/test_time_utils.py backend/tests/test_membership_service.py
```

Tests use isolated databases and mocked SMTP; they send no real emails.

"""Conservative list hygiene: syntax and definitive non-deliverable DNS evidence."""
from concurrent.futures import ThreadPoolExecutor

import dns.exception
import dns.resolver

from database import NewsletterSubscriber, NewsletterSettings, newsletter_utc_now
from newsletter_audience import normalize_email, suppress_subscriber


def domain_receives_mail(domain):
    """None means unknown; transient resolver failures never suppress a contact."""
    resolver = dns.resolver.Resolver()
    resolver.lifetime = 4
    try:
        answers = list(resolver.resolve(domain, 'MX'))
        return not (answers and all(str(answer.exchange) == '.' for answer in answers))
    except dns.resolver.NXDOMAIN:
        return False
    except dns.resolver.NoAnswer:
        # RFC 5321 permits an A/AAAA fallback when no MX has been published.
        for record in ('A', 'AAAA'):
            try:
                if list(resolver.resolve(domain, record)):
                    return True
            except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
                continue
            except dns.exception.DNSException:
                return None
        return False
    except dns.exception.DNSException:
        return None


def clean_audience(db, *, lookup=domain_receives_mail):
    active = db.query(NewsletterSubscriber).filter_by(status='active').all()
    valid, invalid = [], []
    for subscriber in active:
        try:
            normalized = normalize_email(subscriber.email)
        except ValueError:
            suppress_subscriber(db, subscriber, 'invalid', 'Invalid email address format.')
            invalid.append(subscriber.id)
            continue
        valid.append((subscriber, normalized.rsplit('@', 1)[-1]))
    domains = sorted({domain for subscriber, domain in valid})
    with ThreadPoolExecutor(max_workers=8) as executor:
        results = dict(zip(domains, executor.map(lookup, domains)))
    for subscriber, domain in valid:
        if results[domain] is False:
            suppress_subscriber(db, subscriber, 'invalid', 'The email domain does not exist or cannot receive mail.')
            invalid.append(subscriber.id)
    settings = db.get(NewsletterSettings, 1)
    if settings:
        settings.audience_cleaned_at = newsletter_utc_now()
    db.flush()
    return {'checked': len(active), 'newly_excluded': len(invalid),
            'unknown_domains': sum(value is None for value in results.values())}

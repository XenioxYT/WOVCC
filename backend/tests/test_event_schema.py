from event_schema import build_event_structured_data


BASE_EVENT = {
    'id': 12,
    'slug': 'summer-party-2026-08-26',
    'title': 'Summer Party',
    'short_description': 'An evening at the club',
    'start_datetime_iso': '2026-08-26T19:00:00+01:00',
    'image_url': '/uploads/events/summer.webp',
    'location': 'Wickersley Old Village Cricket Club',
    'event_status': 'scheduled',
    'attendance_mode': 'offline',
}


def test_event_schema_omits_unprovided_optional_properties():
    data = build_event_structured_data(BASE_EVENT, 'https://wickersleycricket.com')

    assert data['eventStatus'] == 'https://schema.org/EventScheduled'
    assert data['eventAttendanceMode'] == 'https://schema.org/OfflineEventAttendanceMode'
    assert 'endDate' not in data
    assert 'offers' not in data
    assert 'performer' not in data
    assert data['image'] == ['https://wickersleycricket.com/uploads/events/summer.webp']


def test_event_schema_includes_end_offer_performer_and_status():
    event = {
        **BASE_EVENT,
        'event_status': 'postponed',
        'end_datetime_iso': '2026-08-26T22:00:00+01:00',
        'performer_name': 'The WOVCC House Band',
        'offer_price': 5.0,
        'offer_currency': 'GBP',
        'offer_url': 'https://tickets.example.test/wovcc',
    }

    data = build_event_structured_data(event, 'https://wickersleycricket.com')

    assert data['eventStatus'] == 'https://schema.org/EventPostponed'
    assert data['endDate'] == '2026-08-26T22:00:00+01:00'
    assert data['performer'] == {'@type': 'PerformingGroup', 'name': 'The WOVCC House Band'}
    assert data['offers'] == {
        '@type': 'Offer',
        'price': 5.0,
        'priceCurrency': 'GBP',
        'url': 'https://tickets.example.test/wovcc',
    }


def test_event_schema_uses_virtual_location_for_online_event():
    event = {
        **BASE_EVENT,
        'attendance_mode': 'mixed',
        'virtual_location_url': 'https://meet.example.test/wovcc',
        'offer_price': 0,
        'offer_currency': 'GBP',
    }

    data = build_event_structured_data(event, 'https://wickersleycricket.com')

    assert data['eventAttendanceMode'] == 'https://schema.org/MixedEventAttendanceMode'
    assert data['location'][1] == {
        '@type': 'VirtualLocation',
        'url': 'https://meet.example.test/wovcc',
    }
    assert data['isAccessibleForFree'] is True
    assert data['offers']['price'] == 0.0


def test_event_schema_can_be_embedded_without_duplicate_context():
    data = build_event_structured_data(BASE_EVENT, 'https://wickersleycricket.com', include_context=False)

    assert '@context' not in data
    assert data['@type'] == 'Event'

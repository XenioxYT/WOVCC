// ===================================
// WOVCC Events Page Controller
// Handles events listing and detail pages
// ===================================

(function () {
  'use strict';

  // Use server-injected config if available, fallback to hostname detection
  const API_BASE = window.APP_CONFIG ? window.APP_CONFIG.apiBase : (
    window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1'
      ? 'http://localhost:5000/api'
      : `${window.location.origin}/api`
  );

  // Check if we're on the events listing page or detail page
  function isListingPage() {
    return window.location.pathname === '/events';
  }

  function isDetailPage() {
    return window.location.pathname.startsWith('/events/');
  }

  // ===================================
  // EVENTS LISTING PAGE
  // ===================================

  // Listing page variables and functions
  let todayEvents = [];
  let upcomingEvents = [];
  let pastEvents = [];
  let searchTerm = '';
  let selectedCategory = '';
  let listenersInitialized = false;
  let listingPageInitialized = false;

  // Server-side pagination state
  const EVENTS_PER_PAGE = 30; // items fetched per server request
  let upcomingPage = 1;
  let upcomingTotalPages = 1;
  let pastPage = 1;
  let pastTotalPages = 1;
  let upcomingTotal = 0;
  let pastTotal = 0;
  // Loading guards to prevent duplicate requests
  let upcomingLoading = false;
  let pastLoading = false;
  let listingAbortController = null;
  let listingLoadId = 0;

  function getDateKey(dateString) {
    const match = String(dateString || '').match(/^(\d{4}-\d{2}-\d{2})/);
    return match ? match[1] : '';
  }

  function getTodayKey() {
    const timezone = (window.APP_CONFIG && window.APP_CONFIG.timezone) || 'Europe/London';
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: timezone,
      year: 'numeric', month: '2-digit', day: '2-digit'
    }).formatToParts(new Date());
    const values = Object.fromEntries(parts.map(part => [part.type, part.value]));
    return `${values.year}-${values.month}-${values.day}`;
  }

  function formatCalendarDate(dateString, options = {}) {
    const key = getDateKey(dateString);
    if (!key) return '';
    const [year, month, day] = key.split('-').map(Number);
    // Construct from calendar components so a visitor outside the UK cannot
    // shift a club event to the previous or next day.
    return new Date(year, month - 1, day).toLocaleDateString('en-GB', options);
  }

  const EVENT_STATUS_LABELS = {
    scheduled: 'Scheduled',
    cancelled: 'Cancelled',
    postponed: 'Postponed',
    rescheduled: 'Rescheduled',
    moved_online: 'Moved online'
  };

  const ATTENDANCE_LABELS = {
    offline: 'In person',
    online: 'Online',
    mixed: 'In person and online'
  };

  function eventStatusLabel(status) {
    return EVENT_STATUS_LABELS[status] || String(status || 'Scheduled').replace(/_/g, ' ').replace(/\b\w/g, character => character.toUpperCase());
  }

  function updateDetailMetadata(event) {
    const status = event.event_status || 'scheduled';
    const banner = document.getElementById('event-status-banner');
    if (banner) {
      banner.className = `event-status-banner event-status-${status}`;
      banner.hidden = status === 'scheduled';
      const label = document.getElementById('event-status-label');
      const note = document.getElementById('event-status-note');
      if (label) label.textContent = eventStatusLabel(status);
      if (note) {
        note.textContent = event.status_note || '';
        note.hidden = !event.status_note;
      }
    }

    const endContainer = document.getElementById('event-end-container');
    const endDisplay = document.getElementById('event-end-display');
    const endDate = event.end_date || (event.end_time ? event.date : '');
    if (endContainer && endDisplay) {
      const hasEnd = Boolean(endDate || event.end_time);
      endContainer.hidden = !hasEnd;
      if (hasEnd) {
        let text = formatCalendarDate(endDate, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
        if (event.end_time) text += ` at ${event.end_time}`;
        endDisplay.textContent = text;
      }
    }

    const attendanceMode = event.attendance_mode || 'offline';
    const attendanceContainer = document.getElementById('event-attendance-container');
    const attendanceDisplay = document.getElementById('event-attendance-display');
    const virtualLink = document.getElementById('event-virtual-location-link');
    if (attendanceContainer) attendanceContainer.hidden = attendanceMode === 'offline';
    if (attendanceDisplay) attendanceDisplay.textContent = ATTENDANCE_LABELS[attendanceMode] || 'In person';
    if (virtualLink) {
      const virtualUrl = safeUrl(event.virtual_location_url);
      virtualLink.hidden = !virtualUrl;
      if (virtualUrl) virtualLink.href = virtualUrl;
    }

    const hasOffer = event.offer_price !== null && event.offer_price !== undefined && event.offer_price !== '';
    const admissionContainer = document.getElementById('event-admission-container');
    const admissionDisplay = document.getElementById('event-admission-display');
    const offerLink = document.getElementById('event-offer-link');
    if (admissionContainer) admissionContainer.hidden = !hasOffer;
    if (admissionDisplay && hasOffer) {
      const price = Number(event.offer_price);
      admissionDisplay.textContent = price === 0 ? 'Free admission' : `${event.offer_currency || 'GBP'} ${price.toFixed(2)}`;
    }
    if (offerLink) {
      const offerUrl = safeUrl(event.offer_url);
      offerLink.hidden = !offerUrl;
      if (offerUrl) offerLink.href = offerUrl;
    }

    const performerContainer = document.getElementById('event-performer-container');
    const performerDisplay = document.getElementById('event-performer-display');
    if (performerContainer) performerContainer.hidden = !event.performer_name;
    if (performerDisplay) performerDisplay.textContent = event.performer_name || '';
  }

  // Event dates are calendar dates in Europe/London, not browser-local instants.
  function isToday(dateString) {
    return getDateKey(dateString) === getTodayKey();
  }

  function isFuture(dateString) {
    return getDateKey(dateString) > getTodayKey();
  }

  function isPast(dateString) {
    return getDateKey(dateString) < getTodayKey();
  }

  // Unified initialization for the listing page.
  document.addEventListener('pageTransitionComplete', function (e) {
    if (e.detail.path === '/events') {
      // Initialize the page if it hasn't been for this view
      if (!listingPageInitialized) {
        initEventsPage();
        listingPageInitialized = true;
      }
    } else {
      // When navigating away, reset the state for the next visit.
      listingPageInitialized = false;
      listenersInitialized = false;
    }
  });

  // Fallback for the very first page load.
  document.addEventListener('DOMContentLoaded', () => {
    if (isListingPage() && !listingPageInitialized) {
      initEventsPage();
      listingPageInitialized = true;
    }
  });

  async function initEventsPage() {
    if (!isListingPage()) return;

    const params = new URLSearchParams(window.location.search);
    selectedCategory = params.get('category') || '';
    searchTerm = params.get('q') || '';
    const searchInput = document.getElementById('search-input');
    if (searchInput) searchInput.value = searchTerm;
    syncCategoryFilterButtons();
    setupEventListeners();

    // The server-rendered cards stay visible until this fresh data load succeeds.
    await loadAllEvents();
  }

  function syncCategoryFilterButtons() {
    document.querySelectorAll('[data-event-category]').forEach(function (button) {
      const active = (button.dataset.eventCategory || '') === selectedCategory;
      button.classList.toggle('active', active);
      button.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
  }

  function syncListingUrl() {
    const params = new URLSearchParams(window.location.search);
    if (selectedCategory) params.set('category', selectedCategory); else params.delete('category');
    if (searchTerm) params.set('q', searchTerm); else params.delete('q');
    const query = params.toString();
    window.history.replaceState({}, '', `${window.location.pathname}${query ? `?${query}` : ''}`);
  }

  function eventQuery() {
    return `search=${encodeURIComponent(searchTerm)}&category=${encodeURIComponent(selectedCategory)}&summary=true`;
  }

  function hasVisibleServerEvents() {
    const serverSection = document.getElementById('events-server-rendered');
    return Boolean(serverSection && !serverSection.hidden && serverSection.style.display !== 'none');
  }

  // Reset all pagination state (called on fresh load / search change)
  function resetPaginationState() {
    todayEvents = [];
    upcomingEvents = [];
    pastEvents = [];
    upcomingPage = 1;
    upcomingTotalPages = 1;
    pastPage = 1;
    pastTotalPages = 1;
    upcomingTotal = 0;
    pastTotal = 0;
  }

  async function loadAllEvents() {
    const loadId = ++listingLoadId;
    if (listingAbortController) {
      listingAbortController.abort();
    }
    listingAbortController = new AbortController();
    const { signal } = listingAbortController;

    try {
      const skeletonSection = document.getElementById('events-skeleton-section');
      const errorSection = document.getElementById('events-error');
      const serverSection = document.getElementById('events-server-rendered');
      const preserveServerContent = hasVisibleServerEvents() && !searchTerm && !selectedCategory;
      if (!preserveServerContent && serverSection) {
        serverSection.hidden = true;
        serverSection.style.display = 'none';
      }
      if (skeletonSection) {
        skeletonSection.hidden = preserveServerContent;
        skeletonSection.style.display = preserveServerContent ? 'none' : 'block';
        skeletonSection.style.opacity = '1';
      }
      if (errorSection) errorSection.hidden = true;
      // When the server-rendered content stays visible (no search/filter), keep the
      // server-rendered "Happening Today" section visible too so the page never
      // reflows; renderAllEvents() sets the final state for every section.
      if (!preserveServerContent) hideAllSections();
      resetPaginationState();

      const query = eventQuery();
      // Today is included in the upcoming response. There is no need for a
      // separate request, and both independent datasets can load in parallel.
      const [upcomingResp, pastResp] = await Promise.all([
        fetch(`${API_BASE}/events?filter=upcoming&page=1&per_page=${EVENTS_PER_PAGE}&${query}`, { signal }),
        fetch(`${API_BASE}/events?filter=past&page=1&per_page=${EVENTS_PER_PAGE}&${query}`, { signal })
      ]);
      if (!upcomingResp.ok || !pastResp.ok) {
        throw new Error(`Events request failed (${upcomingResp.status}/${pastResp.status})`);
      }
      const [upcomingData, pastData] = await Promise.all([
        upcomingResp.json(),
        pastResp.json()
      ]);
      if (loadId !== listingLoadId) return;
      if (!upcomingData.success || !pastData.success) {
        throw new Error('Events API returned an unsuccessful response');
      }

      todayEvents = (upcomingData.events || []).filter(event => isToday(event.date));
      upcomingEvents = (upcomingData.events || []).filter(event => isFuture(event.date));
      pastEvents = (pastData.events || []).filter(event => isPast(event.date));

      upcomingPage = upcomingData.page || 1;
      upcomingTotalPages = upcomingData.total_pages || 1;
      upcomingTotal = Math.max(0,
        Number(upcomingData.total || 0) - Number(upcomingData.today_count || todayEvents.length)
      );
      pastPage = pastData.page || 1;
      pastTotalPages = pastData.total_pages || 1;
      pastTotal = Number(pastData.total || pastEvents.length);

      todayEvents.sort((a, b) => String(a.time || '00:00').localeCompare(String(b.time || '00:00')));
      upcomingEvents.sort((a, b) => String(a.date || '').localeCompare(String(b.date || '')));

      if (serverSection) {
        serverSection.hidden = true;
        serverSection.style.display = 'none';
      }
      renderAllEvents();
    } catch (error) {
      if (error.name === 'AbortError') return;
      console.error('Failed to load events:', error);
      showEventsError();
    }
  }

  function showEventsError() {
    const skeletonSection = document.getElementById('events-skeleton-section');
    const errorSection = document.getElementById('events-error');
    const fallbackVisible = hasVisibleServerEvents();
    if (skeletonSection) {
      skeletonSection.hidden = true;
      skeletonSection.style.display = 'none';
    }
    if (!fallbackVisible) hideAllSections();
    const errorTitle = document.getElementById('events-error-title');
    const errorMessage = document.getElementById('events-error-message');
    if (errorTitle) errorTitle.textContent = fallbackVisible ? 'Live event updates are temporarily unavailable.' : 'Events are temporarily unavailable.';
    if (errorMessage) errorMessage.textContent = fallbackVisible ? 'Showing the latest server-rendered events. Please try again in a moment.' : 'Please try again in a moment.';
    if (errorSection) errorSection.hidden = false;
  }

  function hideAllSections() {
    const todaySection = document.getElementById('today-section');
    const upcomingHeader = document.getElementById('upcoming-header');
    const upcomingContainer = document.getElementById('upcoming-events-container');
    const pastHeader = document.getElementById('past-header');
    const pastContainer = document.getElementById('past-events-container');
    const separator = document.getElementById('events-separator');
    const noUpcoming = document.getElementById('no-upcoming-message');
    const noPast = document.getElementById('no-past-message');

    if (todaySection) todaySection.style.display = 'none';
    if (upcomingHeader) upcomingHeader.style.display = 'none';
    if (upcomingContainer) upcomingContainer.style.display = 'none';
    if (pastHeader) pastHeader.style.display = 'none';
    if (pastContainer) pastContainer.style.display = 'none';
    if (separator) separator.style.display = 'none';
    if (noUpcoming) noUpcoming.style.display = 'none';
    if (noPast) noPast.style.display = 'none';
  }

  function hideSkeletonShowContent() {
    const skeletonSection = document.getElementById('events-skeleton-section');
    if (skeletonSection) {
      skeletonSection.hidden = true;
      skeletonSection.style.display = 'none';
    }
  }

  function renderAllEvents() {
    // Hide skeleton with fade
    hideSkeletonShowContent();

    const todaySection = document.getElementById('today-section');
    const todayContainer = document.getElementById('today-events-container');
    const todayCountText = document.getElementById('today-count-text');

    const upcomingHeader = document.getElementById('upcoming-header');
    const upcomingContainer = document.getElementById('upcoming-events-container');
    const upcomingCountText = document.getElementById('upcoming-count-text');
    const noUpcomingMessage = document.getElementById('no-upcoming-message');

    const pastHeader = document.getElementById('past-header');
    const pastContainer = document.getElementById('past-events-container');
    const pastCountText = document.getElementById('past-count-text');
    const noPastMessage = document.getElementById('no-past-message');

    const separator = document.getElementById('events-separator');

    // Render Today Events
    if (todayEvents.length > 0) {
      if (todaySection) {
        todaySection.style.display = 'block';
      }
      if (todayContainer) {
        todayContainer.innerHTML = todayEvents.map(event => createEventCard(event, false, true)).join('');
        todayContainer.style.display = 'grid';
        attachImageFallbacks(todayContainer);
      }
      if (todayCountText) {
        todayCountText.textContent = todayEvents.length === 1
          ? '1 event happening right now!'
          : `${todayEvents.length} events happening today!`;
      }
    } else {
      if (todaySection) todaySection.style.display = 'none';
    }

    // Render Upcoming Events
    if (upcomingHeader) upcomingHeader.style.display = 'block';

    if (upcomingContainer) {
      if (upcomingEvents.length > 0) {
        upcomingContainer.innerHTML = upcomingEvents.map(event => createEventCard(event, false)).join('');
        upcomingContainer.style.display = 'grid';
        if (noUpcomingMessage) noUpcomingMessage.style.display = 'none';
        attachImageFallbacks(upcomingContainer);

        // Update "Show More" button visibility based on server total
        updateShowMoreButton('upcoming', upcomingTotal, upcomingEvents.length);
      } else {
        upcomingContainer.innerHTML = '';
        upcomingContainer.style.display = 'none';
        if (noUpcomingMessage) noUpcomingMessage.style.display = 'block';
        updateShowMoreButton('upcoming', 0, 0);
      }

      if (upcomingCountText) {
        upcomingCountText.textContent = upcomingTotal > 0
          ? `${upcomingTotal} event${upcomingTotal !== 1 ? 's' : ''} coming up`
          : 'No upcoming events scheduled';
      }
    }

    // Show separator if we have both upcoming and past events
    if (separator && (upcomingEvents.length > 0 || todayEvents.length > 0) && pastTotal > 0) {
      separator.style.display = 'block';
    }

    // Render Past Events
    if (pastHeader) pastHeader.style.display = 'block';

    if (pastContainer) {
      if (pastEvents.length > 0) {
        pastContainer.innerHTML = pastEvents.map(event => createEventCard(event, true)).join('');
        pastContainer.style.display = 'grid';
        if (noPastMessage) noPastMessage.style.display = 'none';
        attachImageFallbacks(pastContainer);

        // Update "Show More" button visibility based on server total
        updateShowMoreButton('past', pastTotal, pastEvents.length);
      } else {
        pastContainer.innerHTML = '';
        pastContainer.style.display = 'none';
        if (noPastMessage) noPastMessage.style.display = 'block';
        updateShowMoreButton('past', 0, 0);
      }

      if (pastCountText) {
        pastCountText.textContent = pastTotal > 0
          ? `${pastTotal} past event${pastTotal !== 1 ? 's' : ''}`
          : 'No past events';
      }
    }
  }

  function attachImageFallbacks(container) {
    container.querySelectorAll('img[data-fallback]').forEach(function (img) {
      img.addEventListener('error', function () {
        if (this.dataset.fallback && this.src !== this.dataset.fallback) {
          this.src = this.dataset.fallback;
        }
      });
    });
  }

  function updateShowMoreButton(section, totalCount, shownCount) {
    const buttonId = section === 'upcoming' ? 'show-more-upcoming' : 'show-more-past';
    const button = document.getElementById(buttonId);

    if (!button) return;

    const remaining = totalCount - shownCount;

    if (remaining > 0) {
      button.style.display = 'inline-flex';
      // Update button text to show how many more events
      const countText = remaining > EVENTS_PER_PAGE ? EVENTS_PER_PAGE : remaining;
      button.querySelector('.show-more-count').textContent =
        `Show ${countText} More${remaining > 1 ? '' : ''} (${remaining} remaining)`;
    } else {
      button.style.display = 'none';
    }
  }

  async function showMoreEvents(section) {
    const isPastSection = section === 'past';

    // Guard against duplicate requests
    if (isPastSection && pastLoading) return;
    if (!isPastSection && upcomingLoading) return;

    const currentPage = isPastSection ? pastPage : upcomingPage;
    const totalPages = isPastSection ? pastTotalPages : upcomingTotalPages;

    // Nothing more to fetch
    if (currentPage >= totalPages) {
      updateShowMoreButton(section,
        isPastSection ? pastTotal : upcomingTotal,
        isPastSection ? pastEvents.length : upcomingEvents.length
      );
      return;
    }

    const nextPage = currentPage + 1;
    const containerId = isPastSection ? 'past-events-container' : 'upcoming-events-container';
    const container = document.getElementById(containerId);
    if (!container) return;

    if (isPastSection) pastLoading = true; else upcomingLoading = true;

    try {
      const filterParam = isPastSection ? 'past' : 'upcoming';
      const resp = await fetch(
        `${API_BASE}/events?filter=${filterParam}&page=${nextPage}&per_page=${EVENTS_PER_PAGE}&${eventQuery()}`
      );
      const data = await resp.json();

      if (!resp.ok || !data.success) {
        throw new Error(data.error || 'Failed to load more events');
      }

      const newEvents = (data.events || []).filter(event =>
        isPastSection ? isPast(event.date) : isFuture(event.date)
      );

      // Append new event cards with animation
      appendEventCards(container, newEvents, isPastSection);

      if (isPastSection) {
        pastEvents.push(...newEvents);
        pastPage = data.page || nextPage;
        pastTotalPages = data.total_pages || totalPages;
        pastTotal = data.total || pastTotal;
        updateShowMoreButton('past', pastTotal, pastEvents.length);
      } else {
        upcomingEvents.push(...newEvents);
        upcomingPage = data.page || nextPage;
        upcomingTotalPages = data.total_pages || totalPages;
        upcomingTotal = Math.max(0,
          Number(data.total || upcomingTotal) - Number(data.today_count || 0)
        );
        updateShowMoreButton('upcoming', upcomingTotal, upcomingEvents.length);
      }
    } catch (err) {
      console.error('Error loading more events:', err);
    } finally {
      if (isPastSection) pastLoading = false; else upcomingLoading = false;
    }
  }

  function appendEventCards(container, events, isPast) {
    events.forEach((event, index) => {
      const cardHtml = createEventCard(event, isPast);
      const tempDiv = document.createElement('div');
      tempDiv.innerHTML = cardHtml.trim();
      const cardElement = tempDiv.firstChild;

      // Add initial hidden state for animation
      cardElement.style.opacity = '0';
      cardElement.style.transform = 'translateY(20px)';
      cardElement.style.transition = 'opacity 0.4s ease, transform 0.4s ease';

      container.appendChild(cardElement);

      // Trigger animation with staggered delay
      setTimeout(() => {
        cardElement.style.opacity = isPast ? '0.85' : '1';
        cardElement.style.transform = 'translateY(0)';
      }, index * 80);
    });

    // Attach fallback handlers for new images
    attachImageFallbacks(container);
  }

  function escapeHtml(value) {
    const element = document.createElement('div');
    element.textContent = value == null ? '' : String(value);
    return element.innerHTML;
  }

  function safeUrl(value, fallback = '') {
    if (!value) return fallback;
    try {
      const parsed = new URL(String(value), window.location.origin);
      if (!['http:', 'https:'].includes(parsed.protocol)) return fallback;
      if (parsed.origin !== window.location.origin && parsed.protocol !== 'https:') return fallback;
      return parsed.href;
    } catch (_) {
      return fallback;
    }
  }

  function createEventCard(event, isPast = false, isToday = false) {
    const fallbackImage = `${window.location.origin}/assets/logo.webp`;
    const imageUrl = safeUrl(event.image_url, fallbackImage);
    const hasImage = Boolean(event.image_url && safeUrl(event.image_url));
    const title = escapeHtml(event.title || 'Event');
    const shortDescription = escapeHtml(event.short_description || '');
    const category = escapeHtml(event.category || '');
    const time = escapeHtml(event.time || '');
    const location = escapeHtml(event.location || '');
    const interestedCount = Number(event.interested_count || 0);
    const categoryBadge = category ? `<div class="event-card-category">${category}</div>` : '';
    const status = event.event_status || 'scheduled';
    const statusBadge = status !== 'scheduled'
      ? `<div class="event-card-status event-status-${escapeHtml(status)}">${escapeHtml(eventStatusLabel(status))}</div>`
      : '';
    const pastStyle = isPast ? 'opacity: 0.85;' : '';
    const dateKey = getDateKey(event.date);
    const [, , dayNumber] = dateKey ? dateKey.split('-') : [];
    const dateTile = dateKey ? `
      <div class="event-card-date-tile" aria-label="${escapeHtml(formatCalendarDate(event.date, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' }))}">
        <strong>${escapeHtml(String(Number(dayNumber)))}</strong>
        <span>${escapeHtml(formatCalendarDate(event.date, { weekday: 'short', month: 'short' }))}</span>
      </div>` : '';
    const hasOffer = event.offer_price !== null && event.offer_price !== undefined && event.offer_price !== '';
    const offerPrice = Number(event.offer_price);
    const admissionDisplay = hasOffer ? `<div class="event-card-utility">${offerPrice === 0 ? 'Free admission' : `${escapeHtml(event.offer_currency || 'GBP')} ${escapeHtml(offerPrice.toFixed(2))}`}${safeUrl(event.offer_url) ? ' · Tickets available' : ''}</div>` : '';
    const performerDisplay = event.performer_name ? `<div class="event-card-utility">Featuring ${escapeHtml(event.performer_name)}</div>` : '';
    const attendanceDisplay = event.attendance_mode && event.attendance_mode !== 'offline' ? `<div class="event-card-utility">${escapeHtml(ATTENDANCE_LABELS[event.attendance_mode] || 'Online attendance')}</div>` : '';
    const timeDisplay = time ? `
      <div class="event-card-meta-item">
        <svg fill="currentColor" viewBox="0 0 20 20" aria-hidden="true">
          <path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm1-12a1 1 0 10-2 0v4a1 1 0 00.293.707l2.828 2.829a1 1 0 101.415-1.415L11 9.586V6z" clip-rule="evenodd"/>
        </svg>
        <span>${time}</span>
      </div>` : '';
    const locationDisplay = location ? `
      <div class="event-card-meta-item">
        <svg fill="currentColor" viewBox="0 0 20 20" aria-hidden="true">
          <path fill-rule="evenodd" d="M5.05 4.05a7 7 0 119.9 9.9L10 18.9l-4.95-4.95a7 7 0 010-9.9zM10 11a2 2 0 100-4 2 2 0 000 4z" clip-rule="evenodd"/>
        </svg>
        <span>${location}</span>
      </div>` : '';
    const eventUrl = `/events/${encodeURIComponent(String(event.slug || event.id || ''))}`;

    return `
      <a href="${eventUrl}" class="event-card" style="text-decoration: none; color: inherit; display: block; ${pastStyle}">
        <div class="event-card-image-container ${hasImage ? 'has-image' : ''}">
          <img src="${escapeHtml(imageUrl)}" alt="${title}" class="event-card-image" data-fallback="/assets/logo.webp" loading="lazy" width="640" height="360">
        </div>
        <div class="event-card-body">
          ${dateTile}
          ${categoryBadge}
          ${statusBadge}
          <h3 class="event-card-title">${title}</h3>
          <p class="event-card-description">${shortDescription}</p>
          <div class="event-card-meta">
            ${timeDisplay}
            ${locationDisplay}
            ${admissionDisplay}
            ${performerDisplay}
            ${attendanceDisplay}
            ${interestedCount > 0 ? `
              <div class="event-card-interested">
                <svg fill="currentColor" viewBox="0 0 20 20" aria-hidden="true">
                  <path d="M9 6a3 3 0 11-6 0 3 3 0 016 0zM17 6a3 3 0 11-6 0 3 3 0 016 0zM12.93 17c.046-.327.07-.66.07-1a6.97 6.97 0 00-1.5-4.33A5 5 0 0119 16v1h-6.07zM6 11a5 5 0 015 5v1H1v-1a5 5 0 015-5z"/>
                </svg>
                <span>${interestedCount} interested</span>
              </div>` : ''}
          </div>
        </div>
      </a>`;
  }

  function setupEventListeners() {
    // Only set up listeners once to avoid duplicates
    if (listenersInitialized) return;
    listenersInitialized = true;

    // Search input (with debounce)
    let searchTimeout;
    const searchInput = document.getElementById('search-input');
    if (searchInput) {
      searchInput.addEventListener('input', function () {
        clearTimeout(searchTimeout);
        searchTimeout = setTimeout(() => {
          searchTerm = this.value.trim();
          syncListingUrl();
          loadAllEvents();
        }, 300);
      });
    }

    document.querySelectorAll('[data-event-category]').forEach(function (button) {
      button.addEventListener('click', function () {
        selectedCategory = this.dataset.eventCategory || '';
        syncCategoryFilterButtons();
        syncListingUrl();
        loadAllEvents();
      });
    });

    // Retry failed event loads
    const retryButton = document.getElementById('events-retry');
    if (retryButton) {
      retryButton.addEventListener('click', loadAllEvents);
    }

    // Show More buttons
    const showMoreUpcoming = document.getElementById('show-more-upcoming');
    if (showMoreUpcoming) {
      showMoreUpcoming.addEventListener('click', function () {
        showMoreEvents('upcoming');
      });
    }

    const showMorePast = document.getElementById('show-more-past');
    if (showMorePast) {
      showMorePast.addEventListener('click', function () {
        showMoreEvents('past');
      });
    }
  }

  // ===================================
  // EVENT DETAIL PAGE
  // ===================================

  // Event detail page variables (always define these, check page type when needed)
  let currentEvent = null;
  let userInterested = false;
  let detailListenersInitialized = false;

  // Function to extract event ID from URL
  function getEventIdFromUrl() {
    const pathParts = window.location.pathname.split('/');
    return pathParts[pathParts.length - 1];
  }

  // Initialize detail page
  function initDetailPage() {
    if (!isDetailPage()) return;

    // Scroll to top immediately when initializing detail page
    window.scrollTo(0, 0);

    const eventId = getEventIdFromUrl();
    if (eventId) {
      const ssrDataElement = document.getElementById('event-ssr-data');
      let hasServerContent = false;
      if (ssrDataElement) {
        try {
          currentEvent = JSON.parse(ssrDataElement.textContent || '{}');
          userInterested = Boolean(currentEvent.user_interested);
          hasServerContent = Boolean(currentEvent && currentEvent.id);
        } catch (error) {
          console.warn('Could not read server-rendered event data:', error);
        }
      }
      loadEventDetail(eventId, { preserveContent: hasServerContent });
      if (hasServerContent) {
        setupDetailEventListeners();
      }
    }
  }

  // Initialize on DOMContentLoaded if we're on detail page
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () {
      if (isDetailPage()) {
        initDetailPage();
      }
    });
  } else {
    if (isDetailPage()) {
      initDetailPage();
    }
  }

  // Re-initialize on page transitions
  document.addEventListener('pageTransitionComplete', function (e) {
    if (e.detail.path.startsWith('/events/') && e.detail.path !== '/events') {
      // Reset state when navigating to a detail page
      detailListenersInitialized = false;
      currentEvent = null;
      userInterested = false;

      initDetailPage();
    } else if (!e.detail.path.startsWith('/events/')) {
      // Reset state when navigating away from detail pages
      detailListenersInitialized = false;
      currentEvent = null;
      userInterested = false;
    }
  });

  async function loadEventDetail(eventId, { preserveContent = false } = {}) {
    try {
      window.scrollTo(0, 0);

      const skeleton = document.getElementById('event-skeleton');
      const content = document.getElementById('event-content');
      const error = document.getElementById('event-error');
      const hasServerContent = preserveContent && content && content.dataset.ssrEvent === 'true';

      if (!hasServerContent) {
        if (content) {
          content.classList.remove('loaded');
          content.style.display = 'none';
        }
        if (error) {
          error.classList.remove('active');
          error.style.display = 'none';
        }
        if (skeleton) {
          skeleton.hidden = false;
          skeleton.style.display = 'block';
          skeleton.classList.add('active');
          skeleton.setAttribute('aria-hidden', 'false');
        }
      }

      const headers = {};
      const token = sessionStorage.getItem('wovcc_access_token') || localStorage.getItem('wovcc_access_token');
      if (token) headers['Authorization'] = `Bearer ${token}`;
      const response = await fetch(`${API_BASE}/events/${encodeURIComponent(eventId)}`, { headers });
      const data = await response.json();

      if (response.ok && data.success && data.event) {
        currentEvent = data.event;
        userInterested = Boolean(data.event.user_interested);
        renderEventDetail(data.event);
        setupDetailEventListeners();
      } else if (!hasServerContent) {
        showError();
      }
    } catch (error) {
      if (error.name === 'AbortError') return;
      console.error('Failed to load event:', error);
      // Keep server-rendered content visible if the enhancement request fails.
      if (!(preserveContent && document.getElementById('event-content'))) {
        showError();
      }
    }
  }
  function renderEventDetail(event) {
    const skeleton = document.getElementById('event-skeleton');
    const content = document.getElementById('event-content');

    // The detail body is server-rendered. Hide the skeleton immediately rather
    // than holding the page blank for an animation timeout.
    if (skeleton) {
      skeleton.classList.remove('active');
      skeleton.hidden = true;
      skeleton.style.display = 'none';
      skeleton.setAttribute('aria-hidden', 'true');
    }
    if (content) {
      content.style.display = 'block';
      content.classList.add('loaded');
      content.setAttribute('aria-busy', 'false');
    }

    // Set title
    document.getElementById('event-title').textContent = event.title;
    document.title = `${event.title} - WOVCC`;

    // Set category
    const categoryElement = document.getElementById('event-category');
    if (categoryElement) {
      categoryElement.textContent = event.category || '';
      categoryElement.style.display = event.category ? 'inline-block' : 'none';
    }

    // Set descriptions
    document.getElementById('event-short-description').textContent = event.short_description || '';

    // Render Markdown only after the server-rendered fallback is visible.
    const longDescription = document.getElementById('event-long-description');
    const longDescriptionText = event.long_description || '';
    if (typeof marked !== 'undefined' && window.HTMLSanitizer && window.HTMLSanitizer.sanitizeHtml) {
      longDescription.innerHTML = window.HTMLSanitizer.sanitizeHtml(marked.parse(longDescriptionText));
    } else {
      longDescription.textContent = longDescriptionText;
    }
    longDescription.removeAttribute('data-ssr-text');

    // Set banner image
    const bannerContainer = document.getElementById('event-banner-container');
    const bannerImage = document.getElementById('event-banner');
    const bannerSrc = safeUrl(event.image_url);
    if (bannerSrc && bannerContainer && bannerImage) {
      bannerImage.src = bannerSrc;
      bannerImage.alt = event.title || 'Event banner';
      bannerImage.style.display = 'block';
      bannerContainer.style.display = 'flex';
      bannerContainer.classList.add('has-image');
      bannerContainer.style.setProperty('--banner-image', `url(${JSON.stringify(bannerSrc)})`);
    } else if (bannerContainer) {
      bannerContainer.classList.remove('has-image');
      bannerContainer.style.display = 'none';
    }

    // Set date using the stored calendar date, not a browser timezone conversion.
    document.getElementById('event-date-display').textContent = formatCalendarDate(event.date, {
      weekday: 'long', day: 'numeric', month: 'long', year: 'numeric'
    });

    // Set time
    const timeContainer = document.getElementById('event-time-container');
    if (event.time) {
      document.getElementById('event-time').textContent = event.time;
      timeContainer.style.display = 'block';
    } else {
      timeContainer.style.display = 'none';
    }

    updateDetailMetadata(event);

    // Set location
    const locationContainer = document.getElementById('event-location-container');
    if (event.location && (event.attendance_mode || 'offline') !== 'online') {
      document.getElementById('event-location').textContent = event.location;
      locationContainer.style.display = 'block';

      // Try to show Google Maps embed
      const mapContainer = document.getElementById('event-map-container');
      const mapIframe = document.getElementById('event-map');
      const encodedLocation = encodeURIComponent(event.location);

      // Get API key from data attribute
      const apiKey = mapIframe.getAttribute('data-maps-api-key') || '';

      if (apiKey) {
        mapIframe.src = `https://www.google.com/maps/embed/v1/place?key=${apiKey}&q=${encodedLocation}`;
        mapContainer.style.display = 'block';
      } else {
        console.warn('Google Maps API key not found. Map will not be displayed.');
        // Hide map container if no API key
        mapContainer.style.display = 'none';
      }
    } else {
      locationContainer.style.display = 'none';
      const mapContainer = document.getElementById('event-map-container');
      if (mapContainer) mapContainer.style.display = 'none';
    }

    // Set interested count
    document.getElementById('interested-count').textContent = event.interested_count || 0;

    // Update interest button
    updateInterestButton();

    // Show recurring info
    const recurringInfo = document.getElementById('recurring-info');
    if (event.is_recurring && event.recurrence_pattern) {
      recurringInfo.style.display = 'block';
      const patternText = event.recurrence_pattern === 'daily' ? 'Daily' :
        event.recurrence_pattern === 'weekly' ? 'Weekly' :
          event.recurrence_pattern === 'monthly' ? 'Monthly' : event.recurrence_pattern;

      let endDateText = '';
      if (event.recurrence_end_date) {
        endDateText = ` until ${formatCalendarDate(event.recurrence_end_date, {
          day: 'numeric', month: 'short', year: 'numeric'
        })}`;
      }

      document.getElementById('recurring-pattern').textContent = `${patternText}${endDateText}`;
    } else {
      recurringInfo.style.display = 'none';
    }
  }

  function updateInterestButton() {
    const button = document.getElementById('interest-button');
    const text = document.getElementById('interest-text');
    const icon = document.getElementById('interest-icon');
    if (!button || !text || !icon) {
      return;
    }

    if (userInterested) {
      text.textContent = "I'm Interested ✓";
      button.classList.add('btn-primary');
      button.classList.remove('btn-outline');
      icon.style.fill = 'currentColor';
    } else {
      text.textContent = "I'm Interested";
      button.classList.add('btn-outline');
      button.classList.remove('btn-primary');
    }

    button.dataset.initialInterested = userInterested ? 'true' : 'false';
    button.setAttribute('aria-pressed', userInterested ? 'true' : 'false');
  }

  function setupDetailEventListeners() {
    // Only set up listeners once to avoid duplicates
    if (detailListenersInitialized) return;
    detailListenersInitialized = true;

    // Interest button
    const interestButton = document.getElementById('interest-button');
    if (interestButton) {
      interestButton.addEventListener('click', handleInterestClick);
    }

    // Modal close buttons
    const modalClose = document.getElementById('modal-close');
    const modalCancel = document.getElementById('modal-cancel');
    if (modalClose) {
      modalClose.addEventListener('click', closeModal);
    }
    if (modalCancel) {
      modalCancel.addEventListener('click', closeModal);
    }

    // Interest form
    const interestForm = document.getElementById('interest-form');
    if (interestForm) {
      interestForm.addEventListener('submit', handleInterestSubmit);
    }

    // Close modal on outside click
    const interestModal = document.getElementById('interest-modal');
    if (interestModal) {
      interestModal.addEventListener('click', function (e) {
        if (e.target === this) {
          closeModal();
        }
      });
    }
  }

  async function handleInterestClick() {
    // Check if user is logged in
    const isLoggedIn = window.WOVCCAuth && window.WOVCCAuth.isLoggedIn();

    if (isLoggedIn) {
      // Toggle interest directly
      await toggleInterest();
    } else {
      // Show modal for non-members
      document.getElementById('interest-modal').style.display = 'flex';
      // Lock body scroll
      document.body.style.overflow = 'hidden';
    }
  }

  async function toggleInterest(email = null, name = null) {
    try {
      const body = email ? JSON.stringify({ email, name }) : null;

      const headers = {
        'Content-Type': 'application/json'
      };

      // Add auth token if logged in
      if (window.WOVCCAuth && window.WOVCCAuth.isLoggedIn()) {
        // Check both sessionStorage and localStorage for backward compatibility
        const token = sessionStorage.getItem('wovcc_access_token') || localStorage.getItem('wovcc_access_token');
        if (token) {
          headers['Authorization'] = `Bearer ${token}`;
        }
      }

      const response = await fetch(`${API_BASE}/events/${currentEvent.id}/interest`, {
        method: 'POST',
        headers,
        body
      });

      const data = await response.json();

      if (data.success) {
        userInterested = data.action === 'added';
        currentEvent.interested_count = data.interested_count;

        // Update UI
        document.getElementById('interested-count').textContent = data.interested_count;
        updateInterestButton();

        if (typeof showNotification === 'function') {
          showNotification(
            data.action === 'added' ? 'Thanks for showing your interest!' : 'Interest removed',
            'success'
          );
        }
      } else {
        if (typeof showNotification === 'function') {
          showNotification(data.error || 'Failed to update interest', 'error');
        }
      }
    } catch (error) {
      console.error('Failed to toggle interest:', error);
      if (typeof showNotification === 'function') {
        showNotification('Failed to update interest', 'error');
      }
    }
  }

  async function handleInterestSubmit(e) {
    e.preventDefault();

    const name = document.getElementById('interest-name').value.trim();
    const email = document.getElementById('interest-email').value.trim();

    if (!email) {
      if (typeof showNotification === 'function') {
        showNotification('Please enter your email', 'warning');
      }
      return;
    }

    await toggleInterest(email, name);
    closeModal();
  }

  function closeModal() {
    document.getElementById('interest-modal').style.display = 'none';
    document.getElementById('interest-form').reset();
    // Unlock body scroll
    document.body.style.overflow = '';
  }

  function showError() {
    const skeleton = document.getElementById('event-skeleton');
    const content = document.getElementById('event-content');
    const error = document.getElementById('event-error');

    if (content) {
      content.classList.remove('loaded');
      content.style.display = 'none';
    }
    if (skeleton) {
      skeleton.classList.remove('active');
      skeleton.hidden = true;
      skeleton.style.display = 'none';
      skeleton.setAttribute('aria-hidden', 'true');
    }
    if (error) {
      error.style.display = 'block';
      error.classList.add('active');
    }
  }

})(); // End IIFE

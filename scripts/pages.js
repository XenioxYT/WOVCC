/**
 * Centralized page controllers extracted from inline scripts in templates:
 * - members.html
 * - matches.html
 * - join.html
 * - event-detail.html
 * - cancel.html
 * - activate.html
 *
 * Goals:
 * - No inline <script> blocks
 * - No inline event handlers or javascript: URLs
 * - Full compatibility with page-transitions.js (including SPA nav)
 * - Preserve existing behavior as closely as possible
 */
(function () {
  'use strict';

  // Utility: safe showNotification wrapper
  function notify(message, type) {
    if (typeof window.showNotification === 'function') {
      window.showNotification(message, type);
    } else {
      console.log('[' + (type || 'info') + ']', message);
    }
  }

  // Utility: run init when path matches (supports initial load + page transitions)
  function onPage(path, initFn) {
    if (typeof initFn !== 'function') return;

    function runIfMatch() {
      if (
        window.location.pathname === path ||
        (path.endsWith('/') && window.location.pathname.startsWith(path)) ||
        (!path.endsWith('/') && window.location.pathname.startsWith(path + '/'))
      ) {
        initFn();
      }
    }

    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', runIfMatch);
    } else {
      runIfMatch();
    }

    document.addEventListener('pageTransitionComplete', function (e) {
      if (e && e.detail && e.detail.path === path) {
        initFn();
      }
    });
  }

  /**
   * LOGIN PAGE CONTROLLER (/login)
   * Handles user login and redirects to membership page on success
   */
  function initLoginPage() {
    // Scroll to top immediately when initializing login page
    window.scrollTo(0, 0);

    var loginForm = document.getElementById('login-form');
    var loginError = document.getElementById('login-error');

    if (!loginForm) return;

    if (!window.WOVCCAuth) {
      console.warn('[Login] WOVCCAuth not available yet');
      return;
    }

    // If already logged in, redirect to membership page
    if (window.WOVCCAuth.isLoggedIn()) {
      window.location.href = '/membership';
      return;
    }

    // Clone form to remove any old listeners from SPA re-init
    var freshForm = loginForm.cloneNode(true);
    loginForm.parentNode.replaceChild(freshForm, loginForm);
    loginForm = freshForm;
    loginError = document.getElementById('login-error');

    loginForm.addEventListener('submit', function (e) {
      e.preventDefault();
      if (!window.WOVCCAuth) return;

      var email = document.getElementById('login-email').value;
      var password = document.getElementById('login-password').value;
      var submitBtn = loginForm.querySelector('button[type="submit"]');
      var originalText = submitBtn ? submitBtn.textContent : '';

      if (loginError) {
        loginError.style.display = 'none';
      }

      submitBtn.disabled = true;
      submitBtn.textContent = 'Logging in...';

      window.WOVCCAuth.login(email, password).then(function (result) {
        if (result && result.success) {
          window.WOVCCAuth.updateNavbar();
          window.location.href = '/membership';
        } else {
          if (loginError) {
            loginError.textContent = (result && result.message) || 'Failed to login. Please try again.';
            loginError.style.display = 'block';
          }
          submitBtn.disabled = false;
          submitBtn.textContent = originalText;
        }
      }).catch(function () {
        if (loginError) {
          loginError.textContent = 'Failed to login. Please try again.';
          loginError.style.display = 'block';
        }
        submitBtn.disabled = false;
        submitBtn.textContent = originalText;
      });
    });
  }

  // Initialize Login page
  if (window.location.pathname === '/login') {
    initLoginPage();
  }
  document.addEventListener('pageTransitionComplete', function (e) {
    if (e && e.detail && e.detail.path === '/login') {
      initLoginPage();
    }
  });

  /**
   * MEMBERSHIP PAGE CONTROLLER (/membership)
   * Shows membership details for authenticated users
   */
  function initMembershipPage() {
    window.scrollTo(0, 0);

    if (!window.WOVCCAuth) {
      window.setTimeout(initMembershipPage, 100);
      return;
    }
    if (!window.WOVCCAuth.isLoggedIn()) {
      window.location.href = '/login';
      return;
    }

    var logoutButton = document.getElementById('logout-button');
    var heroTitle = document.getElementById('membership-hero-title');
    var heroSubtitle = document.getElementById('membership-hero-subtitle');
    var user = window.WOVCCAuth.getCurrentUser();
    if (!user) {
      window.location.href = '/login';
      return;
    }

    if (heroTitle && user.name) heroTitle.textContent = 'Welcome back, ' + user.name + '!';
    if (heroSubtitle) heroSubtitle.textContent = 'Your membership, physical cards and club benefits in one place';

    updateMembershipInfo(user, null);
    window.WOVCCAuth.refreshUserProfile().then(function (freshUser) {
      if (freshUser) updateMembershipInfo(freshUser, null);
    }).catch(function () {
      // The signed-in profile remains a useful fallback if a refresh is unavailable.
    });
    loadMembershipDashboard();

    setupContactDetailsForm();
    setupMembershipCardLinkForm();
    setupSpouseCardButton();
    setupEmailChangeForm();
    setupAccountDeletion();

    if (logoutButton) {
      var newLogoutBtn = logoutButton.cloneNode(true);
      logoutButton.parentNode.replaceChild(newLogoutBtn, logoutButton);
      newLogoutBtn.addEventListener('click', function (event) {
        event.preventDefault();
        window.WOVCCAuth.logout().then(function () {
          window.WOVCCAuth.updateNavbar();
          window.location.href = '/login';
        });
      });
    }

    checkSpouseCardUrlParams();
  }

  function escapeMembershipText(value) {
    return String(value || '').replace(/[&<>'"]/g, function (character) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[character];
    });
  }

  function formatMembershipDate(value) {
    if (!value) return '-';
    var date = new Date(value);
    if (Number.isNaN(date.getTime())) return '-';
    return date.toLocaleDateString('en-GB', { year: 'numeric', month: 'long', day: 'numeric' });
  }

  function cardStateLabel(state) {
    var labels = {
      pending_assignment: 'Awaiting number',
      issued: 'Ready to link',
      linked: 'Linked',
      lost: 'Lost',
      replaced: 'Replaced',
      retired: 'Retired'
    };
    return labels[state] || 'Awaiting update';
  }

  function renderMembershipCards(membership) {
    var container = document.getElementById('membership-cards-list');
    if (!container) return;
    var cards = membership && Array.isArray(membership.cards) ? membership.cards : [];
    var sharedNumber = membership ? (membership.membership_number || '') : '';

    var numberDisplay = document.getElementById('membership-number-display');
    var numberNote = document.getElementById('membership-number-note');
    var allLinkedMessage = document.getElementById('membership-cards-all-linked');
    if (allLinkedMessage) allLinkedMessage.remove();

    var anyUnlinked = cards.some(function (card) { return card.state === 'issued'; });

    if (numberDisplay) numberDisplay.textContent = sharedNumber || 'Not issued yet';
    if (numberNote) {
      if (!sharedNumber) {
        numberNote.textContent = 'The club will give you your membership number once your cards are printed.';
      } else if (anyUnlinked) {
        numberNote.textContent = 'Enter your membership number above to link every card on this membership to your account.';
      } else {
        numberNote.textContent = 'Linked to your account — it covers every card on this membership.';
      }
    }

    if (!cards.length) {
      container.innerHTML = '<p class="card-empty-state">No physical cards have been added to this membership yet. Please ask at the club if you believe this is incorrect.</p>';
      var emptyForm = document.getElementById('link-membership-card-form');
      if (emptyForm) emptyForm.style.display = 'none';
      return;
    }

    container.innerHTML = cards.map(function (card) {
      var role = card.role === 'additional' ? 'Additional card' : 'Primary card';
      var state = card.state || 'pending_assignment';
      var stateNote = '';
      if (state === 'pending_assignment') {
        stateNote = 'The club has not printed this card yet. Ask at the club if you expected it.';
      } else if (state === 'issued') {
        stateNote = 'Waiting for you to link it with the membership number above.';
      } else if (state === 'linked') {
        stateNote = card.linked_at ? 'Linked to this account on ' + formatMembershipDate(card.linked_at) + '.' : 'Linked to this account.';
      } else {
        stateNote = 'Replaced or no longer in use. Ask at the club if this looks wrong.';
      }
      var holder = card.holder_name
        ? '<span class="physical-card-holder">' + escapeMembershipText(card.holder_name) + '</span>'
        : '';
      var metaBits = [];
      if (card.issued_at) metaBits.push('Issued ' + formatMembershipDate(card.issued_at));
      var meta = metaBits.length ? '<span class="physical-card-meta">' + escapeMembershipText(metaBits.join(' · ')) + '</span>' : '';
      return '<div class="physical-card-tile is-' + escapeMembershipText(state) + '">' +
        '<div class="physical-card-topline"><strong>' + escapeMembershipText(role) + '</strong>' +
        '<span class="physical-card-state is-' + escapeMembershipText(state) + '">' + escapeMembershipText(cardStateLabel(state)) + '</span></div>' +
        holder + meta +
        '<p class="physical-card-note">' + escapeMembershipText(stateNote) + '</p>' +
        '</div>';
    }).join('');

    var linkForm = document.getElementById('link-membership-card-form');
    if (linkForm) linkForm.style.display = (sharedNumber && anyUnlinked) ? '' : 'none';
    if (sharedNumber && !anyUnlinked) {
      var done = document.createElement('p');
      done.id = 'membership-cards-all-linked';
      done.className = 'card-empty-state';
      done.textContent = 'Every card on this membership is linked to your account.';
      container.appendChild(done);
    }
  }

  function updateMembershipInfo(user, membership) {
    var canonical = membership || null;
    var type = canonical ? canonical.tier : user.membership_tier;
    var status = canonical ? canonical.status : (user.payment_status || 'pending');
    var statusLabel = canonical ? canonical.status_label : (status === 'active' && user.is_member ? 'Active' : (status === 'expired' ? 'Expired' : 'Pending'));
    var validFrom = canonical ? canonical.valid_from : user.membership_start_date;
    var validUntil = canonical ? canonical.valid_until : user.membership_expiry_date;

    var membershipTypeEl = document.getElementById('membership-type');
    if (membershipTypeEl) membershipTypeEl.textContent = type || 'Membership';

    var statusElement = document.getElementById('membership-status');
    if (statusElement) {
      statusElement.textContent = statusLabel;
      statusElement.className = 'status-badge status-' + String(status || 'pending').replace(/_/g, '-');
    }

    var startSpan = document.getElementById('start-date');
    var expirySpan = document.getElementById('expiry-date');
    if (startSpan) startSpan.textContent = formatMembershipDate(validFrom);
    if (expirySpan) expirySpan.textContent = formatMembershipDate(validUntil);

    var daysRemainingContainer = document.getElementById('days-remaining-container');
    var daysRemainingEl = document.getElementById('days-remaining');
    var daysRemaining = canonical && typeof canonical.days_remaining === 'number' ? canonical.days_remaining : null;
    if (daysRemainingEl) {
      if (daysRemaining === null) {
        daysRemainingEl.textContent = validUntil ? '-' : '—';
      } else if (daysRemaining < 0) {
        daysRemainingEl.textContent = 'Expired';
      } else if (daysRemaining === 0) {
        daysRemainingEl.textContent = 'Due today';
      } else {
        daysRemainingEl.textContent = daysRemaining;
      }
    }
    if (daysRemainingContainer) daysRemainingContainer.style.display = 'block';

    renderMembershipCards(canonical);

    var spouseCardAddon = document.getElementById('spouse-card-addon');
    var spouseCardStatus = document.getElementById('spouse-card-status');
    var hasAdditionalCard = Boolean(user.has_spouse_card) || Boolean(canonical && canonical.cards && canonical.cards.some(function (card) {
      return card.role === 'additional';
    }));
    if (spouseCardAddon) spouseCardAddon.style.display = hasAdditionalCard ? 'none' : 'block';
    if (spouseCardStatus) spouseCardStatus.style.display = hasAdditionalCard ? 'block' : 'none';

    var currentEmailDisplay = document.getElementById('current-email-display');
    if (currentEmailDisplay && user.email) currentEmailDisplay.value = user.email;

    var fields = {
      'contact-phone': user.phone || '',
      'contact-address-line1': user.address_line1 || '',
      'contact-address-line2': user.address_line2 || '',
      'contact-city': user.city || '',
      'contact-postal-code': user.postal_code || '',
      'contact-country': (user.country || '').toUpperCase()
    };
    Object.keys(fields).forEach(function (id) {
      var input = document.getElementById(id);
      if (input) input.value = fields[id];
    });
  }

  function loadMembershipDashboard() {
    if (!window.WOVCCAuth || !window.WOVCCAuth.authenticatedFetch) return Promise.resolve(null);
    return window.WOVCCAuth.authenticatedFetch('/user/membership')
      .then(function (response) { return response.json(); })
      .then(function (data) {
        if (data.success && data.membership) {
          var user = window.WOVCCAuth.getCurrentUser();
          if (user) updateMembershipInfo(user, data.membership);
          return data.membership;
        }
        return null;
      })
      .catch(function (error) {
        console.warn('[Membership] Could not load card details:', error);
        return null;
      });
  }

  function showMembershipCardMessage(message, kind) {
    var output = document.getElementById('link-membership-card-message');
    if (!output) return;
    output.hidden = false;
    output.className = 'form-message ' + (kind === 'success' ? 'form-success' : 'form-error');
    output.textContent = message;
  }

  function setupMembershipCardLinkForm() {
    var form = document.getElementById('link-membership-card-form');
    if (!form) return;
    var freshForm = form.cloneNode(true);
    form.parentNode.replaceChild(freshForm, form);
    form = freshForm;

    form.addEventListener('submit', function (event) {
      event.preventDefault();
      var input = document.getElementById('membership-card-number');
      var button = document.getElementById('link-membership-card-button');
      var cardNumber = input ? input.value.trim() : '';
      if (!cardNumber) {
        showMembershipCardMessage('Enter the printed number from your physical membership card.', 'error');
        return;
      }
      if (!window.WOVCCAuth || !window.WOVCCAuth.authenticatedFetch) return;

      var originalText = button ? button.textContent : '';
      if (button) {
        button.disabled = true;
        button.textContent = 'Adding…';
      }
      var message = document.getElementById('link-membership-card-message');
      if (message) message.hidden = true;

      window.WOVCCAuth.authenticatedFetch('/user/membership/cards/link', {
        method: 'POST',
        body: JSON.stringify({ card_number: cardNumber })
      }).then(function (response) { return response.json(); })
        .then(function (data) {
          if (!data.success) {
            showMembershipCardMessage(data.error || 'We could not add that card number. Please check it or ask at the club.', 'error');
            return;
          }
          if (input) input.value = '';
          var user = window.WOVCCAuth.getCurrentUser();
          if (user && data.membership) updateMembershipInfo(user, data.membership);
          showMembershipCardMessage(data.message || 'Your physical card is now linked to this account.', 'success');
          notify('Membership card linked', 'success');
        }).catch(function () {
          showMembershipCardMessage('We could not reach the club system. Please try again.', 'error');
        }).finally(function () {
          if (button) {
            button.disabled = false;
            button.textContent = originalText;
          }
        });
    });
  }

  function setupContactDetailsForm() {
    var form = document.getElementById('contact-details-form');
    if (!form) return;

    var errorDiv = document.getElementById('contact-details-error');
    var successDiv = document.getElementById('contact-details-success');
    var submitBtn = document.getElementById('contact-details-submit');

    // Reset listeners by cloning
    var freshForm = form.cloneNode(true);
    form.parentNode.replaceChild(freshForm, form);
    form = freshForm;

    // Rebind elements after cloning
    errorDiv = document.getElementById('contact-details-error');
    successDiv = document.getElementById('contact-details-success');
    submitBtn = document.getElementById('contact-details-submit');

    function showError(message) {
      if (errorDiv) {
        errorDiv.querySelector('p').textContent = message;
        errorDiv.style.display = 'block';
      }
      if (successDiv) successDiv.style.display = 'none';
    }

    function showSuccess(message) {
      if (successDiv) {
        successDiv.querySelector('p').textContent = message;
        successDiv.style.display = 'block';
      }
      if (errorDiv) errorDiv.style.display = 'none';
    }

    form.addEventListener('submit', function (e) {
      e.preventDefault();
      if (!window.WOVCCAuth) return;

      var phone = (document.getElementById('contact-phone').value || '').trim();
      var address1 = (document.getElementById('contact-address-line1').value || '').trim();
      var address2 = (document.getElementById('contact-address-line2').value || '').trim();
      var city = (document.getElementById('contact-city').value || '').trim();
      var postal = (document.getElementById('contact-postal-code').value || '').trim();
      var country = (document.getElementById('contact-country').value || '').trim().toUpperCase();

      if (!phone || !address1 || !city || !postal || !country) {
        showError('Please complete all required fields (phone, address, city, postcode, country).');
        return;
      }

      var originalText = submitBtn ? submitBtn.textContent : '';
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = 'Saving...';
      }
      if (errorDiv) errorDiv.style.display = 'none';
      if (successDiv) successDiv.style.display = 'none';

      window.WOVCCAuth.authenticatedFetch('/user/update', {
        method: 'POST',
        body: JSON.stringify({
          phone: phone,
          address_line1: address1,
          address_line2: address2 || null,
          city: city,
          postal_code: postal,
          country: country
        })
      }).then(function (res) { return res.json(); })
        .then(function (data) {
          if (data.success) {
            showSuccess('Contact details updated successfully');
            notify('Contact details updated', 'success');
            if (window.WOVCCAuth && window.WOVCCAuth.refreshUserProfile) {
              window.WOVCCAuth.refreshUserProfile().then(function (updatedUser) {
                if (updatedUser) {
                  updateMembershipInfo(updatedUser);
                  loadMembershipDashboard();
                }
              });
            }
          } else {
            showError(data.error || data.message || 'Failed to update contact details');
            notify(data.error || data.message || 'Failed to update contact details', 'error');
          }
        })
        .catch(function (err) {
          console.error('Contact details update error:', err);
          showError('Failed to connect to server');
          notify('Failed to connect to server', 'error');
        })
        .finally(function () {
          if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.textContent = originalText;
          }
        });
    });
  }

  function setupSpouseCardButton() {
    var purchaseSpouseCardBtn = document.getElementById('purchase-spouse-card-btn');
    if (!purchaseSpouseCardBtn) return;

    var newBtn = purchaseSpouseCardBtn.cloneNode(true);
    purchaseSpouseCardBtn.parentNode.replaceChild(newBtn, purchaseSpouseCardBtn);
    purchaseSpouseCardBtn = newBtn;

    // Modal elements
    var modal = document.getElementById('spouse-card-modal');
    var cancelBtn = document.getElementById('cancel-spouse-card-btn');
    var confirmBtn = document.getElementById('confirm-spouse-card-btn');
    var errorDiv = document.getElementById('spouse-modal-error');

    // All modal spouse input IDs
    var modalSpouseFields = [
      'modal-spouse-name', 'modal-spouse-email', 'modal-spouse-phone',
      'modal-spouse-address1', 'modal-spouse-address2', 'modal-spouse-city',
      'modal-spouse-postcode', 'modal-spouse-country'
    ];

    if (cancelBtn) {
      cancelBtn.addEventListener('click', function () {
        if (modal) modal.style.display = 'none';
        if (errorDiv) errorDiv.style.display = 'none';
      });
    }

    // "Same as my details" checkbox handler for membership modal
    var sameAsMeCheckbox = document.getElementById('modal-same-as-me');
    if (sameAsMeCheckbox) {
      sameAsMeCheckbox.addEventListener('change', function () {
        var checked = sameAsMeCheckbox.checked;
        // Get the current user profile data from WOVCCAuth
        var user = window.WOVCCAuth ? window.WOVCCAuth.getCurrentUser() : null;
        var map = {
          'modal-spouse-name': user ? user.name : '',
          'modal-spouse-email': user ? user.email : '',
          'modal-spouse-phone': user ? user.phone : '',
          'modal-spouse-address1': user ? user.address_line1 : '',
          'modal-spouse-address2': user ? user.address_line2 : '',
          'modal-spouse-city': user ? user.city : '',
          'modal-spouse-postcode': user ? user.postal_code : '',
          'modal-spouse-country': user ? user.country : ''
        };
        modalSpouseFields.forEach(function (id) {
          var el = document.getElementById(id);
          if (el) {
            if (checked) {
              el.value = map[id] || '';
              el.disabled = true;
              el.style.opacity = '0.6';
            } else {
              el.disabled = false;
              el.style.opacity = '1';
            }
          }
        });
      });
    }

    purchaseSpouseCardBtn.addEventListener('click', function () {
      if (!window.WOVCCAuth) return;

      // Check both sessionStorage and localStorage for backward compatibility
      var token = sessionStorage.getItem('wovcc_access_token') || localStorage.getItem('wovcc_access_token');
      if (!token) {
        notify('Please log in to purchase an additional card', 'error');
        return;
      }

      // Reset all modal fields
      modalSpouseFields.forEach(function (id) {
        var el = document.getElementById(id);
        if (el) { el.value = ''; el.disabled = false; el.style.opacity = '1'; }
      });
      if (sameAsMeCheckbox) sameAsMeCheckbox.checked = false;
      if (errorDiv) errorDiv.style.display = 'none';
      if (modal) modal.style.display = 'flex';
    });

    if (confirmBtn) {
      confirmBtn.addEventListener('click', function () {
        function modalVal(id) { var el = document.getElementById(id); return el ? el.value.trim() : ''; }
        var details = {
          name: modalVal('modal-spouse-name'),
          email: modalVal('modal-spouse-email'),
          phone: modalVal('modal-spouse-phone'),
          address1: modalVal('modal-spouse-address1'),
          address2: modalVal('modal-spouse-address2'),
          city: modalVal('modal-spouse-city'),
          postcode: modalVal('modal-spouse-postcode'),
          country: modalVal('modal-spouse-country').toUpperCase()
        };

        function showErr(msg) { if (errorDiv) { errorDiv.querySelector('p').textContent = msg; errorDiv.style.display = 'block'; } }
        if (!details.name) { showErr('Please enter the card holder\'s full name.'); return; }
        if (!details.email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(details.email)) { showErr('Please enter a valid email address.'); return; }
        if (!details.phone) { showErr('Please enter the card holder\'s phone number.'); return; }
        if (!details.address1) { showErr('Please enter the card holder\'s address.'); return; }
        if (!details.city) { showErr('Please enter the card holder\'s town/city.'); return; }
        if (!details.postcode) { showErr('Please enter the card holder\'s postcode.'); return; }
        if (!details.country) { showErr('Please enter the card holder\'s country code (e.g. GB).'); return; }

        if (modal) modal.style.display = 'none';

        var originalText = purchaseSpouseCardBtn.textContent;
        purchaseSpouseCardBtn.disabled = true;
        purchaseSpouseCardBtn.textContent = 'Processing...';

        var token = sessionStorage.getItem('wovcc_access_token') || localStorage.getItem('wovcc_access_token');

        fetch('/api/user/purchase-spouse-card', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Authorization': 'Bearer ' + token
          },
          credentials: 'include',
          body: JSON.stringify({
            spouseCardName: details.name,
            spouseCardEmail: details.email,
            spouseCardPhone: details.phone,
            spouseCardAddress1: details.address1,
            spouseCardAddress2: details.address2,
            spouseCardCity: details.city,
            spouseCardPostcode: details.postcode,
            spouseCardCountry: details.country
          })
        })
          .then(function (res) { return res.json(); })
          .then(function (data) {
            if (data.success && data.checkout_url) {
              window.location.href = data.checkout_url;
            } else {
              notify(data.error || 'Failed to create checkout session', 'error');
              purchaseSpouseCardBtn.disabled = false;
              purchaseSpouseCardBtn.textContent = originalText;
            }
          })
          .catch(function (error) {
            console.error('Spouse card purchase error:', error);
            notify('Failed to connect to server', 'error');
            purchaseSpouseCardBtn.disabled = false;
            purchaseSpouseCardBtn.textContent = originalText;
          });
      });
    }
  }

  function setupEmailChangeForm() {
    var form = document.getElementById('change-email-form');
    if (!form) return;

    var errorDiv = document.getElementById('email-change-error');
    var successDiv = document.getElementById('email-change-success');
    var submitBtn = document.getElementById('change-email-btn');

    // Clone form to remove old event listeners
    var newForm = form.cloneNode(true);
    form.parentNode.replaceChild(newForm, form);
    form = newForm;

    // Re-get elements after cloning
    errorDiv = document.getElementById('email-change-error');
    successDiv = document.getElementById('email-change-success');
    submitBtn = document.getElementById('change-email-btn');

    form.addEventListener('submit', function (e) {
      e.preventDefault();

      if (!window.WOVCCAuth) return;

      var newEmail = document.getElementById('new-email').value.trim();

      // Hide previous messages
      if (errorDiv) errorDiv.style.display = 'none';
      if (successDiv) successDiv.style.display = 'none';

      const emailRegex = /^[\w-\.]+@([\w-]+\.)+[\w-]{2,4}$/;
      if (!newEmail || !emailRegex.test(newEmail)) {
        if (errorDiv) {
          errorDiv.querySelector('p').textContent = 'Please enter a valid email address';
          errorDiv.style.display = 'block';
        }
        return;
      }

      var originalText = submitBtn.textContent;
      submitBtn.disabled = true;
      submitBtn.textContent = 'Changing...';

      var token = sessionStorage.getItem('wovcc_access_token') || localStorage.getItem('wovcc_access_token');
      if (!token) {
        notify('Please log in to change your email', 'error');
        submitBtn.disabled = false;
        submitBtn.textContent = originalText;
        return;
      }

      fetch('/api/user/change-email', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': 'Bearer ' + token
        },
        credentials: 'include',
        body: JSON.stringify({ new_email: newEmail })
      })
        .then(function (res) { return res.json(); })
        .then(function (data) {
          if (data.success) {
            if (successDiv) {
              successDiv.querySelector('p').textContent = 'Email address updated successfully';
              successDiv.style.display = 'block';
            }
            notify('Email updated successfully', 'success');

            // Update user data
            if (window.WOVCCAuth && window.WOVCCAuth.refreshUserProfile) {
              window.WOVCCAuth.refreshUserProfile().then(function () {
                var user = window.WOVCCAuth.getCurrentUser();
                if (user) {
                  updateMembershipInfo(user);
                  loadMembershipDashboard();
                }
              });
            }

            // Clear form
            document.getElementById('new-email').value = '';
          } else {
            if (errorDiv) {
              errorDiv.querySelector('p').textContent = data.error || 'Failed to change email';
              errorDiv.style.display = 'block';
            }
          }
          submitBtn.disabled = false;
          submitBtn.textContent = originalText;
        })
        .catch(function (error) {
          console.error('Email change error:', error);
          if (errorDiv) {
            errorDiv.querySelector('p').textContent = 'Failed to connect to server';
            errorDiv.style.display = 'block';
          }
          submitBtn.disabled = false;
          submitBtn.textContent = originalText;
        });
    });
  }

  function setupAccountDeletion() {
    var deleteBtn = document.getElementById('delete-account-btn');
    var modal = document.getElementById('delete-account-modal');
    var cancelBtn = document.getElementById('cancel-delete-btn');
    var confirmBtn = document.getElementById('confirm-delete-btn');

    if (!deleteBtn || !modal || !cancelBtn || !confirmBtn) return;

    // Clone buttons to remove old event listeners
    var newDeleteBtn = deleteBtn.cloneNode(true);
    deleteBtn.parentNode.replaceChild(newDeleteBtn, deleteBtn);
    deleteBtn = newDeleteBtn;

    var newCancelBtn = cancelBtn.cloneNode(true);
    cancelBtn.parentNode.replaceChild(newCancelBtn, cancelBtn);
    cancelBtn = newCancelBtn;

    var newConfirmBtn = confirmBtn.cloneNode(true);
    confirmBtn.parentNode.replaceChild(newConfirmBtn, confirmBtn);
    confirmBtn = newConfirmBtn;

    // Show modal when delete button clicked
    deleteBtn.addEventListener('click', function () {
      modal.style.display = 'flex';
      document.body.style.overflow = 'hidden';
    });

    // Hide modal when cancel clicked
    cancelBtn.addEventListener('click', function () {
      modal.style.display = 'none';
      document.body.style.overflow = '';
    });

    // Handle account deletion
    confirmBtn.addEventListener('click', function () {
      if (!window.WOVCCAuth) return;

      var originalText = confirmBtn.textContent;
      confirmBtn.disabled = true;
      confirmBtn.textContent = 'Deleting...';
      cancelBtn.disabled = true;

      var token = sessionStorage.getItem('wovcc_access_token') || localStorage.getItem('wovcc_access_token');
      if (!token) {
        notify('Please log in to delete your account', 'error');
        confirmBtn.disabled = false;
        confirmBtn.textContent = originalText;
        cancelBtn.disabled = false;
        modal.style.display = 'none';
        document.body.style.overflow = '';
        return;
      }

      fetch('/api/user/delete-account', {
        method: 'DELETE',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': 'Bearer ' + token
        },
        credentials: 'include'
      })
        .then(function (res) { return res.json(); })
        .then(function (data) {
          if (data.success) {
            notify('Your account has been permanently deleted', 'success');

            // Clear auth data
            if (window.WOVCCAuth && window.WOVCCAuth.logout) {
              window.WOVCCAuth.logout();
            }

            // Redirect to home page after short delay
            setTimeout(function () {
              window.location.href = '/';
            }, 2000);
          } else {
            notify(data.error || 'Failed to delete account', 'error');
            confirmBtn.disabled = false;
            confirmBtn.textContent = originalText;
            cancelBtn.disabled = false;
            modal.style.display = 'none';
            document.body.style.overflow = '';
          }
        })
        .catch(function (error) {
          console.error('Account deletion error:', error);
          notify('Failed to connect to server', 'error');
          confirmBtn.disabled = false;
          confirmBtn.textContent = originalText;
          cancelBtn.disabled = false;
          modal.style.display = 'none';
          document.body.style.overflow = '';
        });
    });

    // Close modal when clicking outside
    modal.addEventListener('click', function (e) {
      if (e.target === modal) {
        modal.style.display = 'none';
        document.body.style.overflow = '';
      }
    });
  }

  function checkSpouseCardUrlParams() {
    var urlParams = new URLSearchParams(window.location.search);
    if (urlParams.get('spouse_card') === 'success') {
      notify('Additional card payment received. The club will issue the physical card before it can be added here.', 'success');
      if (window.WOVCCAuth && window.WOVCCAuth.refreshUserProfile) {
        window.WOVCCAuth.refreshUserProfile().then(function () {
          var user = window.WOVCCAuth.getCurrentUser();
          if (user) {
            updateMembershipInfo(user);
            loadMembershipDashboard();
          }
        });
      }
      window.history.replaceState({}, document.title, window.location.pathname);
    } else if (urlParams.get('spouse_card') === 'cancel') {
      notify('Additional card purchase was cancelled', 'warning');
      window.history.replaceState({}, document.title, window.location.pathname);
    }
  }

  // Initialize Membership page
  if (window.location.pathname === '/membership') {
    initMembershipPage();
  }
  document.addEventListener('pageTransitionComplete', function (e) {
    if (e && e.detail && e.detail.path === '/membership') {
      initMembershipPage();
    }
  });

  /**
   * MEMBERS PAGE CONTROLLER (/members)
   * Legacy page - redirects to login or membership
   */
  function initMembersPage() {
    if (!window.WOVCCAuth) {
      console.warn('[Members] WOVCCAuth not available yet');
      // Wait a bit and try again
      setTimeout(initMembersPage, 100);
      return;
    }

    // Redirect to appropriate page based on login state
    if (window.WOVCCAuth.isLoggedIn()) {
      window.location.replace('/membership');
    } else {
      window.location.replace('/login');
    }
  }

  // Initialize Members page on direct load and SPA transitions
  if (window.location.pathname === '/members') {
    initMembersPage();
  }
  document.addEventListener('pageTransitionComplete', function (e) {
    if (e && e.detail && e.detail.path === '/members') {
      initMembersPage();
    }
  });

  // Legacy members page code (kept but not used since we redirect)
  function initLegacyMembersPage() {
    // This function is kept for reference but not actively used
    // The /members route now redirects to /login or /membership
    var membersHero = document.getElementById('members-hero');
    var loginSection = document.getElementById('login-section');
    var membersContent = document.getElementById('members-content');
    var loginForm = document.getElementById('login-form');
    var logoutButton = document.querySelector('#members-content .btn.btn-outline');
    var heroTitle = document.getElementById('members-hero-title');
    var heroSubtitle = document.getElementById('members-hero-subtitle');
    var loginError = document.getElementById('login-error');

    if (!loginSection || !membersContent || !loginForm || !heroTitle || !heroSubtitle) {
      return;
    }
    if (!window.WOVCCAuth) {
      console.warn('[Members] WOVCCAuth not available yet');
      return;
    }

    // Clear any previous animation classes so SPA re-init is clean
    if (membersHero) {
      membersHero.classList.remove('page-hero-animate');
    }
    loginSection.classList.remove('members-section-animate');
    membersContent.classList.remove('members-section-animate');

    // Hide both sections initially to prevent flash
    loginSection.style.display = 'none';
    membersContent.style.display = 'none';

    function animateView(isMembersView) {
      // Apply one-shot animation classes when we reveal content
      if (membersHero) {
        // Force reflow so class re-add retriggers animation on SPA nav
        // eslint-disable-next-line no-unused-expressions
        membersHero.offsetHeight;
        membersHero.classList.add('page-hero-animate');
      }
      var target = isMembersView ? membersContent : loginSection;
      if (target) {
        // eslint-disable-next-line no-unused-expressions
        target.offsetHeight;
        target.classList.add('members-section-animate');
      }
    }

    function showLoginForm() {
      loginSection.style.display = 'block';
      membersContent.style.display = 'none';
      heroTitle.textContent = 'Members Area';
      heroSubtitle.textContent = 'Login to access member content';
      animateView(false);
    }

    function showMembersContent(user) {
      loginSection.style.display = 'none';
      membersContent.style.display = 'block';
      heroTitle.textContent = 'Welcome back, ' + (user.name || 'Member') + '!';
      heroSubtitle.textContent = 'Thank you for being part of WOVCC';
      updateMembershipInfo(user);
      setupSpouseCardButton(); // Set up button after showing content
      animateView(true);
    }

    function updateMembershipInfo(user) {
      var membershipTypeEl = document.getElementById('membership-type');
      if (membershipTypeEl && user.membership_tier) {
        membershipTypeEl.textContent = user.membership_tier;
      }

      var statusElement = document.getElementById('membership-status');
      if (statusElement) {
        if (user.payment_status === 'active' && user.is_member) {
          statusElement.textContent = 'Active';
          statusElement.style.color = 'green';
        } else if (user.payment_status === 'expired') {
          statusElement.textContent = 'Expired';
          statusElement.style.color = 'red';
        } else {
          statusElement.textContent = 'Pending';
          statusElement.style.color = 'orange';
        }
      }

      // Show/hide spouse card sections based on user status
      var spouseCardAddon = document.getElementById('spouse-card-addon');
      var spouseCardStatus = document.getElementById('spouse-card-status');

      if (user.has_spouse_card) {
        if (spouseCardAddon) spouseCardAddon.style.display = 'none';
        if (spouseCardStatus) spouseCardStatus.style.display = 'block';
      } else {
        if (spouseCardAddon) spouseCardAddon.style.display = 'block';
        if (spouseCardStatus) spouseCardStatus.style.display = 'none';
      }

      var datesEl = document.getElementById('membership-dates');
      var daysRemainingContainer = document.getElementById('days-remaining-container');
      var daysRemainingEl = document.getElementById('days-remaining');

      if (user.membership_start_date && user.membership_expiry_date && datesEl && daysRemainingContainer && daysRemainingEl) {
        var startDate = new Date(user.membership_start_date);
        var expiryDate = new Date(user.membership_expiry_date);
        var formatOptions = { year: 'numeric', month: 'long', day: 'numeric' };

        var startSpan = document.getElementById('start-date');
        var expirySpan = document.getElementById('expiry-date');
        if (startSpan) startSpan.textContent = startDate.toLocaleDateString('en-GB', formatOptions);
        if (expirySpan) expirySpan.textContent = expiryDate.toLocaleDateString('en-GB', formatOptions);

        var today = new Date();
        var diffMs = expiryDate.getTime() - today.getTime();
        var daysRemaining = Math.ceil(diffMs / (1000 * 3600 * 24));

        if (daysRemaining > 0) {
          daysRemainingEl.textContent = daysRemaining;
          if (daysRemaining <= 30) {
            daysRemainingEl.style.color = 'orange';
          } else {
            daysRemainingEl.style.color = 'var(--accent-color)';
          }
        } else {
          daysRemainingEl.textContent = 'Expired';
          daysRemainingEl.style.color = 'red';
        }

        datesEl.style.display = 'block';
        daysRemainingContainer.style.display = 'block';
      } else {
        if (datesEl) datesEl.style.display = 'none';
        if (daysRemainingContainer) daysRemainingContainer.style.display = 'none';
      }
    }

    function checkAuthStatus() {
      var user = window.WOVCCAuth.getCurrentUser();
      if (user && user.is_member) {
        showMembersContent(user);
      } else {
        showLoginForm();
      }
      // Mark auth check as complete to show content
      document.body.classList.add('auth-checked');
    }

    // Clone form to remove any old listeners from SPA re-init
    var freshLoginForm = loginForm.cloneNode(true);
    loginForm.parentNode.replaceChild(freshLoginForm, loginForm);
    loginForm = freshLoginForm;
    loginError = document.getElementById('login-error');

    loginForm.addEventListener('submit', function (e) {
      e.preventDefault();
      if (!window.WOVCCAuth) return;

      var email = document.getElementById('login-email').value;
      var password = document.getElementById('login-password').value;
      var submitBtn = loginForm.querySelector('button[type="submit"]');
      var originalText = submitBtn ? submitBtn.textContent : '';

      if (loginError) {
        loginError.style.display = 'none';
      }

      submitBtn.disabled = true;
      submitBtn.textContent = 'Logging in...';

      window.WOVCCAuth.login(email, password).then(function (result) {
        if (result && result.success) {
          showMembersContent(result.user);
          window.WOVCCAuth.updateNavbar();
        } else {
          if (loginError) {
            loginError.textContent = (result && result.message) || 'Failed to login. Please try again.';
            loginError.style.display = 'block';
          }
          submitBtn.disabled = false;
          submitBtn.textContent = originalText;
        }
      }).catch(function () {
        if (loginError) {
          loginError.textContent = 'Failed to login. Please try again.';
          loginError.style.display = 'block';
        }
        submitBtn.disabled = false;
        submitBtn.textContent = originalText;
      });
    });

    // Replace inline handleLogout() with a single bound handler
    function handleLogout() {
      if (!window.WOVCCAuth) return;
      window.WOVCCAuth.logout().then(function () {
        showLoginForm();
        window.WOVCCAuth.updateNavbar();
        window.scrollTo(0, 0);
      });
    }

    if (logoutButton) {
      // Reset any previous handlers to avoid duplicate triggers on SPA transitions
      var newLogoutBtn = logoutButton.cloneNode(true);
      logoutButton.parentNode.replaceChild(newLogoutBtn, logoutButton);
      logoutButton = newLogoutBtn;

      logoutButton.addEventListener('click', function (e) {
        e.preventDefault();
        handleLogout();
      });
    }

    // Spouse card purchase button handler
    function setupSpouseCardButton() {
      var purchaseSpouseCardBtn = document.getElementById('purchase-spouse-card-btn');
      if (!purchaseSpouseCardBtn) return;
      // Reset any previous handlers
      var newBtn = purchaseSpouseCardBtn.cloneNode(true);
      purchaseSpouseCardBtn.parentNode.replaceChild(newBtn, purchaseSpouseCardBtn);
      purchaseSpouseCardBtn = newBtn;

      // Modal elements (may not exist on legacy /members page, handled gracefully)
      var modal = document.getElementById('spouse-card-modal');
      var cancelBtn = document.getElementById('cancel-spouse-card-btn');
      var confirmBtn = document.getElementById('confirm-spouse-card-btn');
      var errorDiv = document.getElementById('spouse-modal-error');

      function doSpouseCardPurchase(details) {
        var originalText = purchaseSpouseCardBtn.textContent;
        purchaseSpouseCardBtn.disabled = true;
        purchaseSpouseCardBtn.textContent = 'Processing...';

        var token = sessionStorage.getItem('wovcc_access_token') || localStorage.getItem('wovcc_access_token');
        if (!token) {
          notify('Please log in to purchase an additional card', 'error');
          purchaseSpouseCardBtn.disabled = false;
          purchaseSpouseCardBtn.textContent = originalText;
          return;
        }

        fetch('/api/user/purchase-spouse-card', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Authorization': 'Bearer ' + token
          },
          credentials: 'include',
          body: JSON.stringify({
            spouseCardName: details.name,
            spouseCardEmail: details.email,
            spouseCardPhone: details.phone || '',
            spouseCardAddress1: details.address1 || '',
            spouseCardAddress2: details.address2 || '',
            spouseCardCity: details.city || '',
            spouseCardPostcode: details.postcode || '',
            spouseCardCountry: details.country || ''
          })
        })
          .then(function (res) { return res.json(); })
          .then(function (data) {
            if (data.success && data.checkout_url) {
              window.location.href = data.checkout_url;
            } else {
              notify(data.error || 'Failed to create checkout session', 'error');
              purchaseSpouseCardBtn.disabled = false;
              purchaseSpouseCardBtn.textContent = originalText;
            }
          })
          .catch(function (error) {
            console.error('Spouse card purchase error:', error);
            notify('Failed to connect to server', 'error');
            purchaseSpouseCardBtn.disabled = false;
            purchaseSpouseCardBtn.textContent = originalText;
          });
      }

      if (cancelBtn) {
        cancelBtn.addEventListener('click', function () {
          if (modal) modal.style.display = 'none';
          if (errorDiv) errorDiv.style.display = 'none';
        });
      }

      if (confirmBtn) {
        confirmBtn.addEventListener('click', function () {
          function modalVal(id) { var el = document.getElementById(id); return el ? el.value.trim() : ''; }
          var details = {
            name: modalVal('modal-spouse-name'),
            email: modalVal('modal-spouse-email'),
            phone: modalVal('modal-spouse-phone'),
            address1: modalVal('modal-spouse-address1'),
            address2: modalVal('modal-spouse-address2'),
            city: modalVal('modal-spouse-city'),
            postcode: modalVal('modal-spouse-postcode'),
            country: modalVal('modal-spouse-country').toUpperCase()
          };

          function showErr(msg) { if (errorDiv) { errorDiv.querySelector('p').textContent = msg; errorDiv.style.display = 'block'; } }
          if (!details.name) { showErr('Please enter the card holder\'s full name.'); return; }
          if (!details.email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(details.email)) { showErr('Please enter a valid email address.'); return; }
          if (!details.phone) { showErr('Please enter the card holder\'s phone number.'); return; }
          if (!details.address1) { showErr('Please enter the card holder\'s address.'); return; }
          if (!details.city) { showErr('Please enter the card holder\'s town/city.'); return; }
          if (!details.postcode) { showErr('Please enter the card holder\'s postcode.'); return; }
          if (!details.country) { showErr('Please enter the card holder\'s country code (e.g. GB).'); return; }

          if (modal) modal.style.display = 'none';
          doSpouseCardPurchase(details);
        });
      }

      purchaseSpouseCardBtn.addEventListener('click', function () {
        if (!window.WOVCCAuth) return;

        var token = sessionStorage.getItem('wovcc_access_token') || localStorage.getItem('wovcc_access_token');
        if (!token) {
          notify('Please log in to purchase an additional card', 'error');
          return;
        }

        if (modal) {
          // Reset all modal fields
          ['modal-spouse-name', 'modal-spouse-email', 'modal-spouse-phone',
           'modal-spouse-address1', 'modal-spouse-address2', 'modal-spouse-city',
           'modal-spouse-postcode', 'modal-spouse-country'].forEach(function (id) {
            var el = document.getElementById(id);
            if (el) { el.value = ''; el.disabled = false; el.style.opacity = '1'; }
          });
          var sameChk = document.getElementById('modal-same-as-me');
          if (sameChk) sameChk.checked = false;
          if (errorDiv) errorDiv.style.display = 'none';
          modal.style.display = 'flex';
        } else {
          // Fallback: prompt inline if no modal present
          var fallbackName = prompt('Please enter the additional card holder\'s full name:');
          if (!fallbackName || !fallbackName.trim()) return;
          var fallbackEmail = prompt('Please enter the additional card holder\'s email address:');
          if (!fallbackEmail || !fallbackEmail.trim()) return;
          doSpouseCardPurchase({ name: fallbackName.trim(), email: fallbackEmail.trim() });
        }
      });
    }

    // Check for spouse card purchase success/cancel in URL params
    function checkSpouseCardUrlParams() {
      var urlParams = new URLSearchParams(window.location.search);
      if (urlParams.get('spouse_card') === 'success') {
        notify('Additional card payment received. The club will issue the physical card before it can be added here.', 'success');
        // Refresh user profile to get updated spouse card status
        if (window.WOVCCAuth && window.WOVCCAuth.refreshUserProfile) {
          window.WOVCCAuth.refreshUserProfile().then(function () {
            var user = window.WOVCCAuth.getCurrentUser();
            if (user) {
              updateMembershipInfo(user);
            }
          });
        }
        // Clean up URL
        window.history.replaceState({}, document.title, window.location.pathname);
      } else if (urlParams.get('spouse_card') === 'cancel') {
        notify('Additional card purchase was cancelled', 'warning');
        window.history.replaceState({}, document.title, window.location.pathname);
      }
    }

    // Check URL params on init
    checkSpouseCardUrlParams();

    // Only flip visibility once based on current auth state to avoid login→member flicker
    checkAuthStatus();
  }

  /**
   * MATCHES PAGE CONTROLLER (/matches)
   * Extracted from inline IIFE; exposes same behavior via script.
   */
  function initMatchesPage() {
    console.log('[MatchesPage] initMatchesPage called, path:', window.location.pathname);

    // Ensure API client is ready
    if (!window.wovccApi) {
      console.warn('[MatchesPage] wovccApi not ready');
      return;
    }

    var teamSelector = document.getElementById('team-selector');
    var fixturesTabBtn = document.getElementById('fixtures-tab-btn');
    var resultsTabBtn = document.getElementById('results-tab-btn');
    var fixturesContent = document.getElementById('fixtures-content');
    var resultsContent = document.getElementById('results-content');
    var lastUpdatedContainer = document.getElementById('last-updated-container');

    // If core elements are missing, do nothing (likely not on matches page)
    if (!teamSelector || !fixturesTabBtn || !resultsTabBtn || !fixturesContent || !resultsContent) {
      console.log('[MatchesPage] Core elements missing, exiting');
      return;
    }

    console.log('[MatchesPage] All elements found, proceeding with init');

    // To work with SPA transitions we must allow re-init when navigating back to /matches.
    // So we do not global-lock with _initialized; instead:
    // - Scope state per invocation
    // - Rebind handlers idempotently.
    var matchParams = new URLSearchParams(window.location.search);
    var currentTeam = matchParams.get('team') || 'all';
    var currentTab = matchParams.get('view') === 'results' ? 'results' : 'fixtures';

    function syncMatchesUrl() {
      var params = new URLSearchParams(window.location.search);
      if (currentTeam && currentTeam !== 'all') params.set('team', currentTeam); else params.delete('team');
      if (currentTab === 'results') params.set('view', 'results'); else params.delete('view');
      var query = params.toString();
      window.history.replaceState({}, '', window.location.pathname + (query ? '?' + query : ''));
    }

    function teamGroupLabel(name) {
      var n = String(name || '').toUpperCase();
      if (n.indexOf('VIXEN') !== -1 || n.indexOf('GIRLS') !== -1 || n.indexOf('WOMEN') !== -1 || n.indexOf('ROSES') !== -1) return 'Ladies & Vixens';
      if (n.indexOf('UNDER') !== -1 || n.indexOf('JUNIOR') !== -1 || /\bU\d/.test(n)) return 'Junior boys';
      if (n.indexOf('XI') !== -1 || n.indexOf('TWENTY20') !== -1 || n.indexOf('T20') !== -1 || n.indexOf('FRIENDLY') !== -1) return 'Senior men';
      return 'Indoor & other';
    }

    function renderNextMatch(fixtures) {
      var container = document.getElementById('next-match-content');
      if (!container) return;
      container.replaceChildren();

      var label = document.createElement('strong');
      label.style.cssText = 'display:block;color:var(--primary-color);margin-bottom:4px;';
      label.textContent = currentTeam === 'all' ? 'Next match' : 'Next match for selected team';
      container.appendChild(label);

      if (!fixtures || !fixtures.length) {
        var empty = document.createElement('span');
        empty.style.color = 'var(--text-secondary)';
        empty.textContent = 'No upcoming fixture is currently listed for this selection.';
        container.appendChild(empty);
        return;
      }

      var fixture = fixtures[0];
      var matchup = document.createElement('div');
      matchup.style.cssText = 'font-size:1.2rem;font-weight:700;color:var(--text-dark);margin-bottom:4px;';
      matchup.textContent = (fixture.home_team || 'Home team') + ' v ' + (fixture.away_team || 'Away team');
      container.appendChild(matchup);

      var details = document.createElement('div');
      details.style.cssText = 'color:var(--text-secondary);line-height:1.55;';
      details.textContent = [fixture.team_name_scraping, fixture.date_str || fixture.date_iso, fixture.time, fixture.location].filter(Boolean).join(' · ');
      container.appendChild(details);

      try {
        var link = new URL(fixture.match_url || '', window.location.origin);
        if (link.protocol === 'https:' || link.protocol === 'http:') {
          var anchor = document.createElement('a');
          anchor.href = link.href;
          anchor.target = '_blank';
          anchor.rel = 'noopener';
          anchor.style.cssText = 'display:inline-block;margin-top:10px;color:var(--accent-color);font-weight:600;';
          anchor.textContent = 'View fixture and scorecard →';
          container.appendChild(anchor);
        }
      } catch (_) {
        // The fixture remains useful even if Play-Cricket has no link yet.
      }
    }

    function setupTeamSelector() {
      teamSelector.style.opacity = '0.6';
      teamSelector.disabled = true;

      window.wovccApi.getTeams().then(function (teams) {
        teamSelector.innerHTML = '<option value="all">All Teams</option>';
        var groups = {};
        (teams || []).forEach(function (team) {
          var group = teamGroupLabel(team.name);
          (groups[group] = groups[group] || []).push(team);
        });
        ['Senior men', 'Ladies & Vixens', 'Junior boys', 'Indoor & other'].forEach(function (group) {
          var members = groups[group] || [];
          if (!members.length) return;
          var optgroup = document.createElement('optgroup');
          optgroup.label = group;
          members.sort(function (a, b) { return String(a.name).localeCompare(String(b.name)); });
          members.forEach(function (team) {
            var option = document.createElement('option');
            option.value = team.id;
            option.textContent = team.name;
            optgroup.appendChild(option);
          });
          teamSelector.appendChild(optgroup);
        });

        var requestedTeamExists = Array.from(teamSelector.options).some(function (option) {
          return String(option.value) === String(currentTeam);
        });
        if (!requestedTeamExists) {
          currentTeam = 'all';
          loadMatchesData();
        }
        teamSelector.value = currentTeam;

        // Reset change handler by cloning to avoid duplicate listeners after SPA transitions
        var newSelector = teamSelector.cloneNode(true);
        teamSelector.parentNode.replaceChild(newSelector, teamSelector);
        teamSelector = newSelector;

        teamSelector.addEventListener('change', function () {
          currentTeam = teamSelector.value;
          syncMatchesUrl();
          loadMatchesData();
        });

        syncMatchesUrl();
        teamSelector.style.opacity = '1';
        teamSelector.disabled = false;
      }).catch(function (error) {
        console.error('[Matches] Failed to setup team selector:', error);
        teamSelector.style.opacity = '1';
        teamSelector.disabled = false;
      });
    }

    function switchTab(tab, animate) {
      currentTab = tab;

      // Determine which elements should be active
      var targetBtn = (tab === 'fixtures') ? fixturesTabBtn : resultsTabBtn;
      var targetContent = (tab === 'fixtures') ? fixturesContent : resultsContent;
      var otherContent = (tab === 'fixtures') ? resultsContent : fixturesContent;

      // Only modify classes if the target isn't already active
      // This prevents re-triggering CSS animations on page load
      if (!targetBtn.classList.contains('active')) {
        [fixturesTabBtn, resultsTabBtn].forEach(function (btn) {
          btn.classList.remove('active');
        });
        targetBtn.classList.add('active');
      }

      if (!targetContent.classList.contains('active')) {
        otherContent.classList.remove('active', 'tab-animate');
        targetContent.classList.add('active');
        if (animate) targetContent.classList.add('tab-animate');
      }

      [fixturesTabBtn, resultsTabBtn].forEach(function (button) {
        button.setAttribute('aria-selected', button === targetBtn ? 'true' : 'false');
        button.tabIndex = button === targetBtn ? 0 : -1;
      });
      fixturesContent.setAttribute('aria-hidden', tab === 'fixtures' ? 'false' : 'true');
      resultsContent.setAttribute('aria-hidden', tab === 'results' ? 'false' : 'true');
      syncMatchesUrl();
    }

    function setupTabs() {
      // Reset existing handlers by cloning to avoid stacking on SPA transitions
      var newFixturesBtn = fixturesTabBtn.cloneNode(true);
      fixturesTabBtn.parentNode.replaceChild(newFixturesBtn, fixturesTabBtn);
      fixturesTabBtn = newFixturesBtn;

      var newResultsBtn = resultsTabBtn.cloneNode(true);
      resultsTabBtn.parentNode.replaceChild(newResultsBtn, resultsTabBtn);
      resultsTabBtn = newResultsBtn;

      fixturesTabBtn.addEventListener('click', function () {
        switchTab('fixtures', true); // animate on user click
      });
      resultsTabBtn.addEventListener('click', function () {
        switchTab('results', true); // animate on user click
      });
    }

    function loadFixtures() {
      var container = document.getElementById('fixtures-container');
      if (!container) return Promise.resolve([]);
      window.wovccApi.renderFixturesSkeleton(container, 5);
      return window.wovccApi.getFixtures(currentTeam).then(function (fixtures) {
        window.wovccApi.renderFixtures(fixtures, container);
        renderNextMatch(fixtures);
        return fixtures;
      }).catch(function (error) {
        console.error('[Matches] Failed to load fixtures:', error);
        container.innerHTML = '<p style="text-align: center; color: var(--text-light); padding: 40px;">Failed to load fixtures. Please try again later.</p>';
        renderNextMatch([]);
        return [];
      });
    }

    function loadResults() {
      var container = document.getElementById('results-container');
      if (!container) return Promise.resolve([]);
      window.wovccApi.renderResultsSkeleton(container, 5);
      return window.wovccApi.getResults(currentTeam, 9999).then(function (results) {
        window.wovccApi.renderResults(results, container);
        return results;
      }).catch(function (error) {
        console.error('[Matches] Failed to load results:', error);
        container.innerHTML = '<p style="text-align: center; color: var(--text-light); padding: 40px;">Failed to load results. Please try again later.</p>';
        return [];
      });
    }

    function loadMatchesData() {
      return Promise.all([loadFixtures(), loadResults()]).then(function () {
        if (lastUpdatedContainer && window.wovccApi.renderLastUpdated) {
          window.wovccApi.renderLastUpdated(lastUpdatedContainer);
        }
      });
    }

    function init() {
      setupTeamSelector();
      setupTabs();
      switchTab(currentTab);
      loadMatchesData();
    }

    init();
  }

  // Ensure matches page initializes on both direct load and SPA transitions,
  // without causing duplicate entrance animations.
  // Use a flag to prevent double initialization when SPA re-evaluates this script.
  var matchesPageInitialized = false;

  function tryInitMatchesPage(source) {
    if (matchesPageInitialized) {
      console.log('[MatchesPage] Already initialized this page view, skipping (' + source + ')');
      return;
    }
    if (window.location.pathname === '/matches') {
      console.log('[MatchesPage] Initializing from:', source);
      matchesPageInitialized = true;
      initMatchesPage();
    }
  }

  // For direct page loads, use DOMContentLoaded to ensure we only run once
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () {
      tryInitMatchesPage('DOMContentLoaded');
    });
  } else {
    // DOM already loaded - but only init if this is the first script evaluation
    // Check if SPA is currently navigating (page-transitions sets this)
    if (!window._spaNavigating) {
      tryInitMatchesPage('immediate');
    }
  }

  // For SPA transitions
  document.addEventListener('pageTransitionComplete', function (e) {
    console.log('[MatchesPage] pageTransitionComplete event, path:', e && e.detail && e.detail.path);
    // Reset the flag on each navigation so we can re-init
    matchesPageInitialized = false;
    if (e && e.detail && e.detail.path === '/matches') {
      tryInitMatchesPage('pageTransitionComplete');
    }
  });

  /**
   * JOIN PAGE CONTROLLER (/join)
   * Multi-step wizard signup flow.
   */
  function initJoinPage() {
    window.scrollTo(0, 0);

    var form = document.getElementById('signup-form');
    if (!form) return;

    var currentStep = 1;
    var totalSteps = 4;

    // Clone form to reset event listeners on SPA re-init
    var freshForm = form.cloneNode(true);
    form.parentNode.replaceChild(freshForm, form);
    form = freshForm;

    // --- Helpers ---
    function getVal(id) {
      var el = document.getElementById(id);
      return el ? el.value.trim() : '';
    }

    function setFieldError(id, msg) {
      var el = document.getElementById(id);
      if (!el) return;
      el.classList.add('field-error');
      var existing = el.parentNode.querySelector('.field-error-msg');
      if (existing) existing.remove();
      if (msg) {
        var span = document.createElement('span');
        span.className = 'field-error-msg';
        span.textContent = msg;
        el.parentNode.appendChild(span);
      }
    }

    function clearFieldError(id) {
      var el = document.getElementById(id);
      if (!el) return;
      el.classList.remove('field-error');
      var existing = el.parentNode.querySelector('.field-error-msg');
      if (existing) existing.remove();
    }

    function clearAllErrors() {
      var errFields = form.querySelectorAll('.field-error');
      for (var i = 0; i < errFields.length; i++) {
        errFields[i].classList.remove('field-error');
      }
      var errMsgs = form.querySelectorAll('.field-error-msg');
      for (var j = 0; j < errMsgs.length; j++) {
        errMsgs[j].remove();
      }
    }

    // Clear field error on input
    form.addEventListener('input', function (e) {
      if (e.target && e.target.classList.contains('field-error')) {
        clearFieldError(e.target.id);
      }
    });

    // --- Stepper UI ---
    var steps = form.closest('.form-card').querySelectorAll('.wizard-step');
    var connectors = form.closest('.form-card').querySelectorAll('.step-connector');
    var panels = form.querySelectorAll('.wizard-panel');

    function updateStepper() {
      for (var i = 0; i < steps.length; i++) {
        var stepNum = i + 1;
        steps[i].classList.remove('active', 'completed');
        if (stepNum === currentStep) {
          steps[i].classList.add('active');
        } else if (stepNum < currentStep) {
          steps[i].classList.add('completed');
        }
      }
      for (var c = 0; c < connectors.length; c++) {
        connectors[c].classList.toggle('active', (c + 1) < currentStep);
      }
    }

    function showPanel(stepNum, direction) {
      var oldPanel = form.querySelector('.wizard-panel.active');
      var newPanel = form.querySelector('.wizard-panel[data-panel="' + stepNum + '"]');
      if (!newPanel || oldPanel === newPanel) return;

      if (oldPanel) {
        oldPanel.classList.remove('active');
        oldPanel.style.display = 'none';
      }

      newPanel.style.display = 'block';
      newPanel.classList.remove('active');
      // Force reflow
      void newPanel.offsetHeight;
      newPanel.classList.add('active');

      // Scroll stepper into view with an offset so it doesn't sit under a fixed nav
      var stepper = form.closest('.form-card').querySelector('.wizard-stepper');
      if (stepper) {
        var rect = stepper.getBoundingClientRect();
        var offset = 20;
        if (rect.top < offset) {
          window.scrollBy({ top: rect.top - offset, behavior: 'smooth' });
        }
      }
    }

    function goToStep(stepNum, direction) {
      if (stepNum < 1 || stepNum > totalSteps) return;
      currentStep = stepNum;
      updateStepper();
      showPanel(stepNum, direction);
      if (stepNum === totalSteps) {
        populateReview();
      }
    }

    // --- Validation per Step ---
    // validateStep1 returns a Promise (async) because it checks email availability on the server
    function validateStep1() {
      clearAllErrors();
      var valid = true;
      var name = getVal('name');
      var email = getVal('email');
      var confirmEmail = getVal('confirmEmail');
      var password = getVal('password');
      var confirmPassword = getVal('confirmPassword');

      if (!name) { setFieldError('name', 'Please enter your full name'); valid = false; }

      var emailFormatOk = false;
      if (!email) {
        setFieldError('email', 'Please enter your email'); valid = false;
      } else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        setFieldError('email', 'Please enter a valid email address'); valid = false;
      } else {
        emailFormatOk = true;
      }

      if (!confirmEmail) {
        setFieldError('confirmEmail', 'Please confirm your email'); valid = false;
      } else if (email && email !== confirmEmail) {
        setFieldError('confirmEmail', 'Email addresses do not match'); valid = false;
      }

      if (!password) {
        setFieldError('password', 'Please create a password'); valid = false;
      } else {
        if (password.length < 8) { setFieldError('password', 'At least 8 characters required'); valid = false; }
        else if (!/[A-Z]/.test(password)) { setFieldError('password', 'Must contain an uppercase letter'); valid = false; }
        else if (!/[a-z]/.test(password)) { setFieldError('password', 'Must contain a lowercase letter'); valid = false; }
        else if (!/[0-9]/.test(password)) { setFieldError('password', 'Must contain a number'); valid = false; }
        else if (!/[!@#$%^&*()_+\-=\[\]{}|;:,.<>?]/.test(password)) { setFieldError('password', 'Must contain a special character'); valid = false; }
      }

      if (!confirmPassword) {
        setFieldError('confirmPassword', 'Please confirm your password'); valid = false;
      } else if (password && password !== confirmPassword) {
        setFieldError('confirmPassword', 'Passwords do not match'); valid = false;
      }

      // If basic validation passed and email format is good, check server
      if (valid && emailFormatOk) {
        return fetch('/api/auth/check-email', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ email: email })
        })
        .then(function (res) { return res.json(); })
        .then(function (data) {
          if (data && data.available === false) {
            setFieldError('email', 'An account with this email already exists');
            return false;
          }
          return true;
        })
        .catch(function () {
          // Network error — don't block the user, server will re-check on submit
          return true;
        });
      }

      // Return a resolved promise for consistency (validators are always async now)
      return Promise.resolve(valid);
    }

    function validateStep2() {
      clearAllErrors();
      var valid = true;

      if (!getVal('phone')) { setFieldError('phone', 'Please enter your phone number'); valid = false; }
      if (!getVal('addressLine1')) { setFieldError('addressLine1', 'Please enter your address'); valid = false; }
      if (!getVal('city')) { setFieldError('city', 'Please enter your town/city'); valid = false; }
      if (!getVal('postalCode')) { setFieldError('postalCode', 'Please enter your postcode'); valid = false; }
      if (!getVal('country')) { setFieldError('country', 'Required'); valid = false; }

      return Promise.resolve(valid);
    }

    function validateStep3() {
      clearAllErrors();
      var spouseCheckbox = document.getElementById('spouseCard');
      if (!spouseCheckbox || !spouseCheckbox.checked) return Promise.resolve(true);

      var valid = true;
      var sameAsAbove = document.getElementById('sameAsAbove');
      if (sameAsAbove && sameAsAbove.checked) { toggleSameAsAbove(true); }

      if (!getVal('spouseCardName')) { setFieldError('spouseCardName', 'Please enter their full name'); valid = false; }
      var sEmail = getVal('spouseCardEmail');
      if (!sEmail) {
        setFieldError('spouseCardEmail', 'Please enter their email'); valid = false;
      } else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(sEmail)) {
        setFieldError('spouseCardEmail', 'Please enter a valid email'); valid = false;
      }
      if (!getVal('spouseCardPhone')) { setFieldError('spouseCardPhone', 'Please enter their phone number'); valid = false; }
      if (!getVal('spouseCardAddress1')) { setFieldError('spouseCardAddress1', 'Please enter their address'); valid = false; }
      if (!getVal('spouseCardCity')) { setFieldError('spouseCardCity', 'Please enter their town/city'); valid = false; }
      if (!getVal('spouseCardPostcode')) { setFieldError('spouseCardPostcode', 'Please enter their postcode'); valid = false; }
      if (!getVal('spouseCardCountry')) { setFieldError('spouseCardCountry', 'Required'); valid = false; }

      return Promise.resolve(valid);
    }

    // --- Review Population ---
    function populateReview() {
      var setReview = function (id, val) {
        var el = document.getElementById(id);
        if (el) el.textContent = val || '—';
      };

      // Account
      setReview('review-name', getVal('name'));
      setReview('review-email', getVal('email'));
      var pw = getVal('password');
      setReview('review-password', pw ? '••••••••' : '—');

      // Contact & Address
      setReview('review-phone', getVal('phone'));
      var addrParts = [
        getVal('addressLine1'),
        getVal('addressLine2'),
        getVal('city'),
        getVal('postalCode'),
        getVal('country').toUpperCase()
      ].filter(Boolean);
      setReview('review-address', addrParts.join(', '));

      // Preferences
      var newsletter = document.getElementById('newsletter');
      setReview('review-newsletter', newsletter && newsletter.checked ? 'Yes, keep me updated' : 'No thanks');

      var spouseCheckbox = document.getElementById('spouseCard');
      var spouseBlock = document.getElementById('review-spouse-block');

      if (spouseCheckbox && spouseCheckbox.checked) {
        setReview('review-extracard', 'Yes (+£5)');

        // Show dedicated spouse card holder block with full details
        if (spouseBlock) spouseBlock.style.display = '';
        setReview('review-spouse-name', getVal('spouseCardName'));
        setReview('review-spouse-email', getVal('spouseCardEmail'));
        setReview('review-spouse-phone', getVal('spouseCardPhone'));

        var spouseAddrParts = [
          getVal('spouseCardAddress1'),
          getVal('spouseCardAddress2'),
          getVal('spouseCardCity'),
          getVal('spouseCardPostcode'),
          (getVal('spouseCardCountry') || '').toUpperCase()
        ].filter(Boolean);
        setReview('review-spouse-address', spouseAddrParts.join(', '));
      } else {
        setReview('review-extracard', 'No');
        if (spouseBlock) spouseBlock.style.display = 'none';
      }

      updateTotalPrice();
    }

    // --- Total Price ---
    function updateTotalPrice() {
      var spouseCheckbox = document.getElementById('spouseCard');
      var totalPriceEl = document.getElementById('totalPrice');
      if (spouseCheckbox && totalPriceEl) {
        totalPriceEl.textContent = '£' + (spouseCheckbox.checked ? 20 : 15);
      }
    }

    // --- Spouse Card Toggle ---
    var spouseFieldMap = [
      ['name', 'spouseCardName'],
      ['email', 'spouseCardEmail'],
      ['phone', 'spouseCardPhone'],
      ['addressLine1', 'spouseCardAddress1'],
      ['addressLine2', 'spouseCardAddress2'],
      ['city', 'spouseCardCity'],
      ['postalCode', 'spouseCardPostcode'],
      ['country', 'spouseCardCountry']
    ];

    function toggleSameAsAbove(checked) {
      spouseFieldMap.forEach(function (pair) {
        var src = document.getElementById(pair[0]);
        var dest = document.getElementById(pair[1]);
        if (src && dest) {
          if (checked) {
            dest.value = src.value;
            dest.disabled = true;
            dest.style.opacity = '0.6';
          } else {
            dest.disabled = false;
            dest.style.opacity = '1';
          }
        }
      });
    }

    var spouseCheckbox = document.getElementById('spouseCard');
    if (spouseCheckbox) {
      spouseCheckbox.addEventListener('change', function () {
        updateTotalPrice();
        var detailsSection = document.getElementById('spouse-card-details');
        if (detailsSection) {
          detailsSection.style.display = spouseCheckbox.checked ? 'block' : 'none';
        }
        if (!spouseCheckbox.checked) {
          var sameCheckbox = document.getElementById('sameAsAbove');
          if (sameCheckbox) { sameCheckbox.checked = false; toggleSameAsAbove(false); }
        }
      });
    }

    var sameAsAboveCheckbox = document.getElementById('sameAsAbove');
    if (sameAsAboveCheckbox) {
      sameAsAboveCheckbox.addEventListener('change', function () {
        toggleSameAsAbove(sameAsAboveCheckbox.checked);
      });
    }

    // --- Password Requirements ---
    var passwordInput = document.getElementById('password');
    var confirmPasswordInput = document.getElementById('confirmPassword');
    var passwordRequirements = document.getElementById('password-requirements');

    if (passwordInput && passwordRequirements) {
      passwordInput.addEventListener('focus', function () {
        passwordRequirements.classList.add('visible');
      });

      passwordInput.addEventListener('blur', function () {
        var pw = passwordInput.value;
        var allMet = pw.length >= 8 && /[A-Z]/.test(pw) && /[a-z]/.test(pw) && /[0-9]/.test(pw) && /[!@#$%^&*()_+\-=\[\]{}|;:,.<>?]/.test(pw);
        if (allMet || pw.length === 0) passwordRequirements.classList.remove('visible');
      });

      if (confirmPasswordInput) {
        confirmPasswordInput.addEventListener('focus', function () {
          var pw = passwordInput.value;
          var allMet = pw.length >= 8 && /[A-Z]/.test(pw) && /[a-z]/.test(pw) && /[0-9]/.test(pw) && /[!@#$%^&*()_+\-=\[\]{}|;:,.<>?]/.test(pw);
          if (!allMet && pw.length > 0) passwordRequirements.classList.add('visible');
        });
      }

      passwordInput.addEventListener('input', function () {
        var pw = passwordInput.value;
        var reqLength = document.getElementById('req-length');
        var reqUppercase = document.getElementById('req-uppercase');
        var reqNumber = document.getElementById('req-number');
        var reqSpecial = document.getElementById('req-special');

        if (pw.length > 0) passwordRequirements.classList.add('visible');

        function updateReq(el, met, yesText, noText) {
          if (!el) return;
          if (met) { el.classList.add('met'); el.textContent = '✓ ' + yesText; }
          else { el.classList.remove('met'); el.textContent = '✗ ' + noText; }
        }

        updateReq(reqLength, pw.length >= 8, '8+ chars', '8+ chars');
        updateReq(reqUppercase, /[A-Z]/.test(pw), 'Uppercase', 'Uppercase');
        updateReq(reqNumber, /[0-9]/.test(pw), 'Number', 'Number');
        updateReq(reqSpecial, /[!@#$%^&*()_+\-=\[\]{}|;:,.<>?]/.test(pw), 'Special', 'Special');

        var allMet = pw.length >= 8 && /[A-Z]/.test(pw) && /[a-z]/.test(pw) && /[0-9]/.test(pw) && /[!@#$%^&*()_+\-=\[\]{}|;:,.<>?]/.test(pw);
        if (allMet) {
          setTimeout(function () { passwordRequirements.classList.remove('visible'); }, 500);
        }
      });
    }

    // --- Navigation Button Handlers ---
    var nextBtns = form.querySelectorAll('.wizard-next-btn');
    for (var n = 0; n < nextBtns.length; n++) {
      nextBtns[n].addEventListener('click', function (e) {
        var btn = e.currentTarget;
        var nextStep = parseInt(btn.getAttribute('data-next'), 10);
        var validators = { 2: validateStep1, 3: validateStep2, 4: validateStep3 };
        var validator = validators[nextStep];

        if (!validator) {
          goToStep(nextStep, 'forward');
          return;
        }

        // All validators return Promises
        var originalText = btn.textContent;
        btn.disabled = true;
        btn.textContent = 'Checking...';

        validator().then(function (valid) {
          btn.disabled = false;
          btn.textContent = originalText;
          if (!valid) {
            notify('Please fix the highlighted fields', 'error');
            return;
          }
          goToStep(nextStep, 'forward');
        }).catch(function () {
          btn.disabled = false;
          btn.textContent = originalText;
        });
      });
    }

    var backBtns = form.querySelectorAll('.wizard-back-btn');
    for (var b = 0; b < backBtns.length; b++) {
      backBtns[b].addEventListener('click', function (e) {
        var prevStep = parseInt(e.currentTarget.getAttribute('data-back'), 10);
        clearAllErrors();
        goToStep(prevStep, 'backward');
      });
    }

    // Edit buttons in review step
    var editBtns = form.querySelectorAll('.review-edit-btn');
    for (var eb = 0; eb < editBtns.length; eb++) {
      editBtns[eb].addEventListener('click', function (e) {
        var targetStep = parseInt(e.currentTarget.getAttribute('data-edit-step'), 10);
        clearAllErrors();
        goToStep(targetStep, 'backward');
      });
    }

    // --- Form Submit (Final Step) ---
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      if (!window.WOVCCAuth) return;

      var name = getVal('name');
      var email = getVal('email');
      var password = getVal('password');
      var newsletter = document.getElementById('newsletter').checked;

      var contactDetails = {
        phone: getVal('phone'),
        address1: getVal('addressLine1'),
        address2: getVal('addressLine2'),
        city: getVal('city'),
        postcode: getVal('postalCode'),
        country: getVal('country').toUpperCase()
      };

      var spouseCheckbox = document.getElementById('spouseCard');
      var includeSpouseCard = spouseCheckbox ? spouseCheckbox.checked : false;
      var spouseCardDetails = {};
      if (includeSpouseCard) {
        var sameAsAbove = document.getElementById('sameAsAbove');
        if (sameAsAbove && sameAsAbove.checked) { toggleSameAsAbove(true); }
        spouseCardDetails = {
          name: getVal('spouseCardName') || (sameAsAbove && sameAsAbove.checked ? name : ''),
          email: getVal('spouseCardEmail') || (sameAsAbove && sameAsAbove.checked ? email : ''),
          phone: getVal('spouseCardPhone') || (sameAsAbove && sameAsAbove.checked ? contactDetails.phone : ''),
          address1: getVal('spouseCardAddress1') || (sameAsAbove && sameAsAbove.checked ? contactDetails.address1 : ''),
          address2: getVal('spouseCardAddress2') || (sameAsAbove && sameAsAbove.checked ? contactDetails.address2 : ''),
          city: getVal('spouseCardCity') || (sameAsAbove && sameAsAbove.checked ? contactDetails.city : ''),
          postcode: getVal('spouseCardPostcode') || (sameAsAbove && sameAsAbove.checked ? contactDetails.postcode : ''),
          country: (getVal('spouseCardCountry') || (sameAsAbove && sameAsAbove.checked ? contactDetails.country : '')).toUpperCase()
        };
      }

      var submitBtn = form.querySelector('button[type="submit"]');
      var originalText = submitBtn ? submitBtn.textContent : '';
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = 'Processing...';
      }

      window.WOVCCAuth.signup(name, email, password, newsletter, contactDetails, includeSpouseCard, spouseCardDetails).then(function (result) {
        if (result && result.success && result.checkout_url) {
          window.location.href = result.checkout_url;
        } else {
          notify((result && result.message) || 'Failed to start registration. Please try again.', 'error');
          if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.textContent = originalText;
          }
        }
      }).catch(function () {
        notify('Failed to connect to server. Please try again.', 'error');
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = originalText;
        }
      });
    });

    // --- Init ---
    var urlParams = new URLSearchParams(window.location.search);
    if (urlParams.get('canceled') === 'true') {
      notify('Payment was canceled. Please try again if you\'d like to join.', 'warning');
      window.history.replaceState({}, document.title, window.location.pathname);
    }

    // Ensure first panel is visible
    updateStepper();
    showPanel(1, 'forward');
  }
  onPage('/join', initJoinPage);

  /**
   * EVENT DETAIL PAGE CONTROLLER (/events/<id>)
   * Replaces inline "window.EVENT_ID = {{ event_id }};"
   */
  function initEventDetailPage() {
    // For event detail pages at /events/<id>, derive EVENT_ID from the URL
    var path = window.location.pathname || '';
    var match = path.match(/^\/events\/(\d+)/);
    if (!match) {
      return;
    }
    var id = parseInt(match[1], 10);
    if (!isNaN(id)) {
      window.EVENT_ID = id;
    }
  }

  // Initialize event detail logic whenever navigating under /events
  onPage('/events', function () {
    initEventDetailPage();
  });

  /**
   * CANCEL PAGE CONTROLLER (/join/cancel or similar)
   * Extracted from inline script in cancel.html
   */
  function initCancelPage() {
    var iconContainer = document.getElementById('status-icon');
    var messageContainer = document.getElementById('status-message');
    var actionButton = document.getElementById('action-button');
    if (!iconContainer || !messageContainer || !actionButton) return;

    setTimeout(function () {
      iconContainer.innerHTML =
        '<svg class="cross-icon" viewBox="0 0 100 100">' +
        '<circle cx="50" cy="50" r="45"/>' +
        '<line class="cross-line" x1="30" y1="30" x2="70" y2="70"/>' +
        '<line class="cross-line" x1="70" y1="30" x2="30" y2="70"/>' +
        '</svg>';

      messageContainer.innerHTML =
        '<h2 style="color: #dc3545;">Payment Cancelled</h2>' +
        '<p style="color: #666; margin-top: 15px;">Your payment was cancelled and you have not been charged.</p>' +
        '<p style="color: #666; margin-top: 10px;">No worries! You can try again whenever you\'re ready.</p>';

      actionButton.style.display = 'block';

      try {
        localStorage.removeItem('wovcc_pending_email');
        localStorage.removeItem('wovcc_pending_password');
      } catch (e) {
        console.warn('[Cancel] Failed to clear localStorage', e);
      }
    }, 1500);
  }
  onPage('/join/cancel', initCancelPage);
  onPage('/cancel', initCancelPage);

  /**
   * ACTIVATE PAGE CONTROLLER (/join/activate)
   * Securely activates account using activation token from URL (no password required)
   */
  function initActivatePage() {
    console.log('[Activate] ========== ACTIVATION PAGE INIT START ==========');
    console.log('[Activate] Time:', new Date().toISOString());
    console.log('[Activate] Full window.location:', window.location);
    console.log('[Activate] window.location.href:', window.location.href);
    console.log('[Activate] window.location.pathname:', window.location.pathname);
    console.log('[Activate] window.location.search:', window.location.search);
    console.log('[Activate] window.location.hash:', window.location.hash);

    var statusIcon = document.getElementById('status-icon');
    var statusTitle = document.getElementById('status-title');
    var statusMessage = document.getElementById('status-message');
    var actionsDiv = document.getElementById('actions');
    if (!statusIcon || !statusTitle || !statusMessage || !actionsDiv) {
      console.error('[Activate] Missing required DOM elements');
      return;
    }
    if (!window.WOVCCAuth) {
      console.warn('[Activate] WOVCCAuth not ready');
      return;
    }
    console.log('[Activate] All prerequisites met, starting activation flow');

    function updateStatus(type, title, message) {
      if (type === 'processing') {
        statusIcon.className = 'status-icon spinner';
        statusIcon.innerHTML = '';
      } else if (type === 'success') {
        statusIcon.className = 'status-icon checkmark';
        statusIcon.innerHTML =
          '<svg viewBox="0 0 52 52">' +
          '<circle class="checkmark-circle" cx="26" cy="26" r="25" fill="none"/>' +
          '<path class="checkmark-check" fill="none" d="M14.1 27.2l7.1 7.2 16.7-16.8"/>' +
          '</svg>';
      }
      statusTitle.textContent = title;
      statusMessage.textContent = message;
      actionsDiv.style.display = 'none';
    }

    function showTimeout() {
      statusIcon.className = 'status-icon';
      statusIcon.innerHTML =
        '<svg viewBox="0 0 52 52" style="width: 60px; height: 60px;">' +
        '<circle cx="26" cy="26" r="25" fill="none" stroke="#f39c12" stroke-width="2"/>' +
        '<text x="26" y="35" text-anchor="middle" font-size="30" fill="#f39c12">⏱</text>' +
        '</svg>';
      statusTitle.textContent = 'Your account is being created';
      statusMessage.textContent =
        'Your payment was successful! Your account is being set up and should be ready in a few moments.';
      actionsDiv.innerHTML =
        '<a href="/login" class="btn btn-primary">Try Login Now</a>' +
        '<button type="button" class="btn btn-outline" data-action="retry-activation">Retry Activation</button>';
      actionsDiv.style.display = 'flex';

      var retryBtn = actionsDiv.querySelector('[data-action="retry-activation"]');
      if (retryBtn) {
        retryBtn.addEventListener('click', function () {
          window.location.reload();
        });
      }
    }

    function showError(message) {
      statusIcon.className = 'status-icon';
      statusIcon.innerHTML =
        '<svg viewBox="0 0 52 52" style="width: 60px; height: 60px;">' +
        '<circle cx="26" cy="26" r="25" fill="none" stroke="#e74c3c" stroke-width="2"/>' +
        '<text x="26" y="35" text-anchor="middle" font-size="30" fill="#e74c3c">!</text>' +
        '</svg>';
      statusTitle.textContent = 'Activation Error';
      statusMessage.textContent = message || 'Please try logging in or signing up again.';
      actionsDiv.innerHTML =
        '<a href="/login" class="btn btn-primary">Go to Login</a>' +
        '<a href="/join" class="btn btn-outline">Sign Up</a>';
      actionsDiv.style.display = 'flex';
    }

    (async function run() {
      console.log('[Activate] ========== ASYNC RUN FUNCTION START ==========');

      // SECURITY FIX: Get activation token from URL parameter (not from localStorage)
      console.log('[Activate] Creating URLSearchParams from:', window.location.search);
      var urlParams = new URLSearchParams(window.location.search);
      console.log('[Activate] URLSearchParams created:', urlParams);
      console.log('[Activate] All URL params:', Array.from(urlParams.entries()));

      var activationToken = urlParams.get('token');

      console.log('[Activate] ========== TOKEN EXTRACTION ==========');
      console.log('[Activate] window.location.href:', window.location.href);
      console.log('[Activate] window.location.search:', window.location.search);
      console.log('[Activate] Raw search string length:', window.location.search.length);
      console.log('[Activate] URLSearchParams has token?:', urlParams.has('token'));
      console.log('[Activate] Activation token from URL:', activationToken);
      console.log('[Activate] Token type:', typeof activationToken);
      console.log('[Activate] Token length:', activationToken ? activationToken.length : 0);

      // Clear any old insecure localStorage items (cleanup)
      try {
        localStorage.removeItem('wovcc_pending_email');
        localStorage.removeItem('wovcc_pending_password');
      } catch (e) {
        console.warn('[Activate] Unable to clear old localStorage', e);
      }

      if (!activationToken) {
        console.error('[Activate] No activation token found in URL parameters');
        showError('No activation token found. Please check your email or try signing up again.');
        return;
      }

      console.log('[Activate] Starting activation with token:', activationToken.substring(0, 10) + '...');

      updateStatus('processing', 'Creating Your Account', 'Please wait while we set up your membership...');

      var attempts = 0;
      var maxAttempts = 10;

      while (attempts < maxAttempts) {
        attempts++;
        try {
          var result = await window.WOVCCAuth.activate(activationToken);

          if (result && result.success) {
            // Account activated successfully
            updateStatus('success', 'Welcome to WOVCC!', 'Your membership is now active. Redirecting to your members area...');

            try {
              await window.WOVCCAuth.refreshUserProfile();
            } catch (e) {
              console.warn('[Activate] Failed to refresh profile', e);
            }
            window.WOVCCAuth.updateNavbar();

            setTimeout(function () {
              window.location.href = '/membership';
            }, 2000);
            return;
          } else if (result && result.status === 'pending') {
            // Account still being created, will retry
            console.log('[Activate] Account still being created, attempt ' + attempts);
          } else {
            // Activation failed with error
            showError(result.message || 'Failed to activate account');
            return;
          }
        } catch (e) {
          console.error('[Activate] Activation attempt error:', e);
        }

        if (attempts < maxAttempts) {
          await new Promise(function (resolve) { setTimeout(resolve, 2000); });
        }
      }

      // Max attempts reached
      showTimeout();
    })();
  }
  onPage('/join/activate', initActivatePage);

  // 500.html javascript: URL will be fixed in template by switching to a normal button + click listener.
  document.addEventListener('DOMContentLoaded', function () {
    var tryAgainLink = document.querySelector('[data-js-action="reload-page"]');
    if (tryAgainLink) {
      tryAgainLink.addEventListener('click', function (e) {
        e.preventDefault();
        window.location.reload();
      });
    }
  });

  /**
   * CONTACT PAGE CONTROLLER (/contact)
   * Handles contact form submission without inline JS and supports SPA transitions.
   */
  function initContactPage() {
    // Scroll to top immediately when initializing contact page
    window.scrollTo(0, 0);

    var form = document.getElementById('contact-form');
    if (!form) return;

    var successBox = document.getElementById('contact-success');
    var errorBox = document.getElementById('contact-error');
    var submitBtn = document.getElementById('contact-submit');

    function showBox(box, message) {
      if (!box) return;
      box.textContent = message;
      box.style.display = 'block';
    }

    function hideBoxes() {
      if (successBox) successBox.style.display = 'none';
      if (errorBox) errorBox.style.display = 'none';
    }

    // Avoid duplicate listeners on SPA transitions by replacing the form node
    var freshForm = form.cloneNode(true);
    form.parentNode.replaceChild(freshForm, form);
    form = freshForm;

    form.addEventListener('submit', function (e) {
      e.preventDefault();
      hideBoxes();

      var name = (document.getElementById('contact-name').value || '').trim();
      var email = (document.getElementById('contact-email').value || '').trim();
      var phone = (document.getElementById('contact-phone').value || '').trim();
      var subject = (document.getElementById('contact-subject').value || '').trim();
      var message = (document.getElementById('contact-message').value || '').trim();

      if (!name || !email || !subject || !message) {
        showBox(errorBox, 'Please complete all required fields.');
        return;
      }

      var payload = {
        name: name,
        email: email,
        subject: subject,
        message: message
      };

      // Add phone number if provided
      if (phone) {
        payload.phone = phone;
      }

      var originalText = submitBtn ? submitBtn.textContent : '';
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = 'Sending...';
      }

      fetch('/api/contact', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json'
        },
        body: JSON.stringify(payload)
      })
        .then(function (res) {
          return res.json().catch(function () { return {}; }).then(function (data) {
            return { res: res, data: data };
          });
        })
        .then(function (result) {
          var res = result.res;
          var data = result.data || {};
          if (res.ok && data.success) {
            form.reset();
            showBox(successBox, 'Your message has been sent successfully.');
          } else {
            var msg =
              data.error ||
              data.message ||
              'Something went wrong sending your message. Please try again.';
            showBox(errorBox, msg);
          }
        })
        .catch(function (err) {
          console.error('Contact form error:', err);
          showBox(errorBox, 'Network error sending message. Please try again.');
        })
        .finally(function () {
          if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.textContent = originalText;
          }
        });
    });
  }

  // Wire contact page for direct load and SPA transitions
  onPage('/contact', initContactPage);
})();
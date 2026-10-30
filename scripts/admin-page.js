(function () {
  'use strict';

  // Ensure global showNotification is available as a fallback-safe wrapper
  if (!window.showNotification) {
    window.showNotification = function (message, type = 'info') {
      console.log('[' + String(type).toUpperCase() + '] ' + message);
      var mainNotifier = typeof window.showNotification === 'function' && window.showNotification !== arguments.callee;
      if (mainNotifier) {
        try {
          mainNotifier(message, type);
        } catch (e) {
          console.error('Notification error:', e);
        }
      }
    };
  }

  // DOM-based notification implementation used by some admin scripts
  function showDomNotification(message, type) {
    type = type || 'info';

    var existingContainer = document.getElementById('notification-container');
    var container = existingContainer;
    if (!container) {
      container = document.createElement('div');
      container.id = 'notification-container';
      container.className = 'notification-container';
      document.body.appendChild(container);
    }

    var notification = document.createElement('div');
    notification.className = 'notification-toast';
    notification.textContent = message;
    if (type === 'error') {
      notification.classList.add('notification-error');
    } else if (type === 'success') {
      notification.classList.add('notification-success');
    } else if (type === 'warning') {
      notification.classList.add('notification-warning');
    } else {
      notification.classList.add('notification-info');
    }

    container.appendChild(notification);

    // Auto-dismiss with a simple fade effect (CSS-driven)
    setTimeout(function () {
      notification.classList.add('notification-hide');
      setTimeout(function () {
        if (notification.parentNode) {
          notification.parentNode.removeChild(notification);
        }
      }, 500);
    }, 3000);
  }

  // Expose DOM notification so existing admin modules can use it if needed
  window.showDomNotification = window.showDomNotification || showDomNotification;

  function waitForDependencies(callback, maxAttempts) {
    maxAttempts = typeof maxAttempts === 'number' ? maxAttempts : 50;
    var attempts = 0;
    var interval = setInterval(function () {
      attempts++;
      if (window.WOVCCAuth && window.wovccApi) {
        clearInterval(interval);
        callback();
      } else if (attempts >= maxAttempts) {
        clearInterval(interval);
        console.error('Admin page: Required dependencies not loaded');
        callback();
      }
    }, 100);
  }

  var adminModulesPromise = null;
  var adminModuleSources = [
    '/scripts/vendor/quill-2.0.3.js',
    '/scripts/admin-newsletter.js',
    '/scripts/admin-dashboard.js',
    '/scripts/admin-events.js',
    '/scripts/admin-users.js',
    '/scripts/admin-content.js',
    '/scripts/admin-sponsors.js',
    '/scripts/admin-beer-images.js',
    '/scripts/admin-help.js'
  ];

  function loadAdminModules() {
    if (adminModulesPromise) return adminModulesPromise;
    adminModulesPromise = Promise.all(adminModuleSources.map(function (source) {
      return new Promise(function (resolve, reject) {
        var script = document.createElement('script');
        script.src = source + '?v=' + encodeURIComponent((window.APP_CONFIG && window.APP_CONFIG.assetVersion) || '');
        script.onload = resolve;
        script.onerror = function () { reject(new Error('Failed to load ' + source)); };
        document.body.appendChild(script);
      });
    }));
    return adminModulesPromise;
  }

  function initAdminPage() {
    waitForDependencies(function () {
      var isAdmin = checkAdminAccess();
      if (!isAdmin) {
        setupTabs();
        return;
      }
      loadAdminModules().then(function () {
        setupTabs();
        initAdminPanel();
      }).catch(function (error) {
        console.error('Admin modules could not be loaded:', error);
        showDomNotification('The admin tools could not be loaded. Please refresh the page.', 'error');
      });
    });
  }

  // Initialize with a small fade-in animation for a smoother experience
  function runAdminInitWithAnimation() {
    var adminContent = document.getElementById('admin-content');
    if (adminContent) {
      // Apply a lightweight fade-in; CSS can refine this using the class.
      adminContent.classList.add('admin-content-transition');
      // Remove the class after animation completes to avoid stacking
      setTimeout(function () {
        adminContent.classList.remove('admin-content-transition');
      }, 300);
    }
    initAdminPage();
  }

  // Initial page load
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', runAdminInitWithAnimation);
  } else {
    runAdminInitWithAnimation();
  }

  // SPA transitions: re-run init (with animation) when navigating to /admin
  document.addEventListener('pageTransitionComplete', function (e) {
    if (e && e.detail && e.detail.path === '/admin') {
      // Reset the tabsInitialized flag since DOM elements have been replaced
      // This ensures event listeners are attached to the new tab buttons
      tabsInitialized = false;
      runAdminInitWithAnimation();
    }
  });

  var tabsInitialized = false; // Track if tabs have been setup to prevent duplicate listeners

  function checkAdminAccess() {
    try {
      if (!window.WOVCCAuth || typeof window.WOVCCAuth.isAdmin !== 'function') {
        console.warn('WOVCCAuth.isAdmin not available yet');
        return;
      }

      var isAdmin = !!window.WOVCCAuth.isAdmin();
      var accessDenied = document.getElementById('access-denied-section');
      var adminContent = document.getElementById('admin-content');

      if (!accessDenied || !adminContent) {
        return;
      }

      // Hide both sections initially to prevent flash
      accessDenied.style.display = 'none';
      adminContent.style.display = 'none';

      if (!isAdmin) {
        accessDenied.style.display = 'block';
        adminContent.style.display = 'none';
      } else {
        accessDenied.style.display = 'none';
        adminContent.style.display = 'block';
      }

      // Mark auth check as complete to show content
      document.body.classList.add('auth-checked');
      return isAdmin;
    } catch (err) {
      console.error('Error checking admin access:', err);
    }
  }

  function setupTabs() {
    if (tabsInitialized) return;
    tabsInitialized = true;

    var tabs = document.querySelectorAll('.admin-tab');
    if (!tabs || !tabs.length) return;

    document.querySelectorAll('.tab-content').forEach(function (content) {
      content.setAttribute('role', 'tabpanel');
      content.setAttribute('aria-labelledby', content.id.replace('-tab-content', '-tab'));
    });

    function activateTab(tabName, updateUrl) {
      var selectedTab = document.querySelector('.admin-tab[data-tab="' + CSS.escape(tabName) + '"]');
      if (!selectedTab) {
        tabName = 'dashboard';
        selectedTab = document.querySelector('.admin-tab[data-tab="dashboard"]');
      }

      document.querySelectorAll('.admin-tab').forEach(function (tab) {
        var selected = tab === selectedTab;
        tab.classList.toggle('active', selected);
        tab.setAttribute('aria-selected', selected ? 'true' : 'false');
      });

      document.querySelectorAll('.tab-content').forEach(function (content) {
        var visible = content.id === tabName + '-tab-content';
        content.hidden = !visible;
        content.style.display = visible ? 'block' : 'none';
      });

      if (updateUrl && window.history && window.history.replaceState) {
        window.history.replaceState(null, '', '/admin?tab=' + encodeURIComponent(tabName));
      }

      if (tabName === 'dashboard' && window.AdminDashboard && typeof window.AdminDashboard.init === 'function') {
        window.AdminDashboard.init();
      }
      if (tabName === 'users' && window.AdminUsers && typeof window.AdminUsers.initializeUsersTab === 'function') {
        window.AdminUsers.initializeUsersTab();
      }
      if (tabName === 'events' && window.AdminEvents && typeof window.AdminEvents.loadAdminEvents === 'function') {
        window.AdminEvents.loadAdminEvents();
      }
      if (tabName === 'sponsors' && window.AdminSponsors && typeof window.AdminSponsors.loadSponsors === 'function') {
        window.AdminSponsors.loadSponsors();
      }
      if (tabName === 'beer-images' && window.AdminBeerImages && typeof window.AdminBeerImages.loadBeerImages === 'function') {
        window.AdminBeerImages.loadBeerImages();
      }
      if (tabName === 'content' && window.AdminContent && typeof window.AdminContent.loadContentSnippets === 'function') {
        window.AdminContent.loadContentSnippets();
      }
      if (tabName === 'newsletter' && window.AdminNewsletter) {
        window.AdminNewsletter.init();
      }
      if (tabName === 'help' && window.AdminHelp && typeof window.AdminHelp.initChat === 'function') {
        window.AdminHelp.initChat();
      }
    }

    tabs.forEach(function (tab) {
      tab.addEventListener('click', function () {
        activateTab(this.getAttribute('data-tab'), true);
      });
    });

    var requestedTab = new URLSearchParams(window.location.search).get('tab');
    activateTab(requestedTab || 'dashboard', false);
  }

  async function initAdminPanel() {
    // Initialize dashboard since it's the default tab
    if (window.AdminDashboard && typeof window.AdminDashboard.init === 'function') {
      window.AdminDashboard.init();
    }
  }

  // Export a minimal API if needed later
  window.AdminPage = window.AdminPage || {
    initAdminPage: initAdminPage
  };
})();

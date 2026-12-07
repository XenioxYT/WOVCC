/**
 * WOVCC Page Transitions & Motion Orchestrator
 * Silky 60fps GPU-composited route transitions, hover prefetching,
 * hero micro-stagger, and scroll-triggered element reveals.
 */
(function () {
    "use strict";

    const EXIT_DURATION_MS = 135;
    const PROGRESS_DELAY_MS = 120;
    const NO_CACHE_PATHS = ["/events", "/admin", "/membership", "/members"];
    const prefersReducedMotion = () =>
        window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    class PageTransitions {
        constructor() {
            this.isTransitioning = false;
            this.currentPage = window.location.pathname;
            this.cache = new Map();
            this.inflight = new Map();
            this.revealObserver = null;
            this.progressEl = null;
            this.progressTimer = null;

            this._clickHandler = this._handleClick.bind(this);
            this._prefetchHandler = this._handlePrefetch.bind(this);
            this._popstateHandler = this._handlePopstate.bind(this);

            this.init();
        }

        init() {
            if ("scrollRestoration" in history) {
                history.scrollRestoration = "manual";
            }

            this.injectBaseStyles();
            this.createProgressBar();
            this.wrapContent();
            this.setupNavigationInterceptors();
            this.setupHistoryNavigation();

            requestAnimationFrame(() => {
                document.body.classList.add("page-loaded");
                this.animatePageEntrance(true);
            });
        }

        destroy() {
            document.removeEventListener("click", this._clickHandler);
            document.removeEventListener("pointerenter", this._prefetchHandler, true);
            document.removeEventListener("focusin", this._prefetchHandler, true);
            window.removeEventListener("popstate", this._popstateHandler);

            if (this.revealObserver) {
                this.revealObserver.disconnect();
                this.revealObserver = null;
            }
            if (this.progressTimer) {
                clearTimeout(this.progressTimer);
            }
            if (this.progressEl) {
                this.progressEl.remove();
            }
            const style = document.getElementById("page-transition-styles");
            if (style) style.remove();

            this.cache.clear();
            this.inflight.clear();
            this.isTransitioning = false;
            this.currentPage = null;
        }

        injectBaseStyles() {
            if (document.getElementById("page-transition-styles")) return;
            const style = document.createElement("style");
            style.id = "page-transition-styles";
            style.textContent = `
                #page-transition-wrapper { width: 100%; }
                .page-content-wrapper {
                    min-height: 60vh;
                    width: 100%;
                }
                /* NOTE: do NOT add will-change/transform/filter here.
                   Any of those makes this wrapper the containing block for
                   position:fixed descendants, which breaks all modals
                   (event editor, newsletter preview, etc.) by sizing them
                   against the full page height instead of the viewport. */
                body > .navbar {
                    position: -webkit-sticky;
                    position: sticky;
                    top: 0;
                    z-index: 1000;
                }
                body:not(.auth-checked) #login-section,
                body:not(.auth-checked) #members-content,
                body:not(.auth-checked) #access-denied-section,
                body:not(.auth-checked) #admin-content {
                    visibility: hidden !important;
                }
                body.auth-checked #login-section,
                body.auth-checked #members-content,
                body.auth-checked #access-denied-section,
                body.auth-checked #admin-content {
                    visibility: visible !important;
                }
            `;
            document.head.appendChild(style);
        }

        createProgressBar() {
            if (document.getElementById("wovcc-route-progress")) {
                this.progressEl = document.getElementById("wovcc-route-progress");
                return;
            }
            const bar = document.createElement("div");
            bar.id = "wovcc-route-progress";
            bar.className = "route-progress";
            bar.setAttribute("aria-hidden", "true");
            document.body.appendChild(bar);
            this.progressEl = bar;
        }

        showProgress() {
            if (!this.progressEl) return;
            clearTimeout(this.progressTimer);
            this.progressTimer = setTimeout(() => {
                if (!this.progressEl) return;
                this.progressEl.classList.remove("is-done");
                this.progressEl.classList.add("is-active");
            }, PROGRESS_DELAY_MS);
        }

        hideProgress() {
            clearTimeout(this.progressTimer);
            if (!this.progressEl) return;
            if (this.progressEl.classList.contains("is-active")) {
                this.progressEl.classList.remove("is-active");
                this.progressEl.classList.add("is-done");
                setTimeout(() => {
                    if (this.progressEl) this.progressEl.classList.remove("is-done");
                }, 260);
            }
        }

        wrapContent() {
            if (document.querySelector("#page-transition-wrapper")) return;

            const navbar = document.querySelector(".navbar");
            const sponsors = document.querySelector(".sponsors-band-container");
            const newsletter = document.querySelector(".newsletter-section");
            const footer = document.querySelector(".footer");
            const boundary = sponsors || newsletter || footer;

            const contentElements = [];
            let currentElement = navbar ? navbar.nextElementSibling : document.body.firstElementChild;
            while (currentElement && currentElement !== boundary) {
                if (
                    currentElement.tagName !== "SCRIPT" &&
                    currentElement !== navbar &&
                    currentElement.id !== "wovcc-route-progress"
                ) {
                    contentElements.push(currentElement);
                }
                currentElement = currentElement.nextElementSibling;
            }

            const wrapper = document.createElement("div");
            wrapper.id = "page-transition-wrapper";

            const contentWrapper = document.createElement("div");
            contentWrapper.className = "page-content-wrapper";
            contentWrapper.id = "page-content-wrapper";

            contentElements.forEach((el) => contentWrapper.appendChild(el));
            wrapper.appendChild(contentWrapper);

            if (sponsors) wrapper.appendChild(sponsors);
            if (newsletter) wrapper.appendChild(newsletter);
            if (footer) wrapper.appendChild(footer);

            if (navbar) {
                navbar.parentNode.insertBefore(wrapper, navbar.nextSibling);
            } else {
                document.body.appendChild(wrapper);
            }
        }

        _isInternalSpaHref(link) {
            if (!link) return null;
            const href = link.getAttribute("href");
            if (
                !href ||
                href.startsWith("http") ||
                href.startsWith("#") ||
                href.startsWith("mailto:") ||
                href.startsWith("tel:") ||
                href.includes("?") ||
                link.hasAttribute("target") ||
                link.hasAttribute("download") ||
                link.id === "logout-btn"
            ) {
                return null;
            }
            const isNavOrInternal =
                link.classList.contains("nav-link") ||
                link.closest(".navbar") ||
                link.closest(".btn") ||
                link.closest(".event-card") ||
                href.startsWith("/events") ||
                href.startsWith("/matches") ||
                href.startsWith("/members") ||
                href.startsWith("/membership") ||
                href.startsWith("/join") ||
                href.startsWith("/login") ||
                href.startsWith("/contact") ||
                href.startsWith("/admin") ||
                href.startsWith("/privacy") ||
                href === "/";
            return isNavOrInternal ? href : null;
        }

        _handlePrefetch(e) {
            const link = e.target && e.target.closest ? e.target.closest("a") : null;
            const href = this._isInternalSpaHref(link);
            if (!href || href === this.currentPage) return;
            if (NO_CACHE_PATHS.some((p) => href.startsWith(p))) return;
            if (this.cache.has(href) || this.inflight.has(href)) return;
            this.fetchPage(href).catch(() => {});
        }

        _handleClick(e) {
            if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) {
                return;
            }
            const link = e.target.closest("a");
            const href = this._isInternalSpaHref(link);
            if (!href) return;

            e.preventDefault();
            this.navigateToPage(href);
        }

        setupNavigationInterceptors() {
            document.addEventListener("click", this._clickHandler);
        }

        _handlePopstate(e) {
            const target = (e.state && e.state.path) || window.location.pathname;
            if (target && target !== this.currentPage) {
                this.navigateToPage(target, false);
            }
        }

        setupHistoryNavigation() {
            window.addEventListener("popstate", this._popstateHandler);
            const fullPath = window.location.pathname + window.location.search;
            history.replaceState({ path: fullPath }, "", fullPath);
        }

        async navigateToPage(path, pushState = true) {
            if (this.isTransitioning || path === this.currentPage) return;

            this.isTransitioning = true;
            window._spaNavigating = true;

            const reduced = prefersReducedMotion();
            this.showProgress();

            const navMenu = document.getElementById("nav-menu");
            const navToggle = document.querySelector(".nav-toggle");
            if (navMenu && navMenu.classList.contains("active")) {
                navMenu.classList.remove("active");
                if (navToggle) {
                    navToggle.classList.remove("active");
                    navToggle.setAttribute("aria-expanded", "false");
                }
            }

            document.body.classList.remove("page-entering");
            document.body.classList.add("page-transitioning", "page-leaving");
            document.body.classList.remove("auth-checked");

            document.dispatchEvent(new CustomEvent("pageTransitionStart", { detail: { path } }));

            try {
                const exitWait = reduced ? Promise.resolve() : this.sleep(EXIT_DURATION_MS);
                const [html] = await Promise.all([this.fetchPage(path), exitWait]);

                await this.loadStylesheets(html);

                document.body.classList.add("page-entering");

                const scriptsPromise = this.updateContent(html, path);

                const prevScrollBehavior = document.documentElement.style.scrollBehavior;
                document.documentElement.style.scrollBehavior = "auto";
                document.documentElement.scrollTop = 0;
                document.body.scrollTop = 0;
                window.scrollTo(0, 0);
                document.documentElement.style.scrollBehavior = prevScrollBehavior;

                if (pushState) {
                    history.pushState({ path }, "", path);
                }
                this.currentPage = path;
                this.updateActiveNavLink(path);

                await this.nextFrame();
                await this.nextFrame();
                document.body.classList.remove("page-transitioning", "page-leaving", "page-entering");
                this.animatePageEntrance(false);
                this.hideProgress();

                await scriptsPromise;
                this.initializePageScripts(path);
            } catch (error) {
                console.error("[PageTransitions] Navigation error:", error);
                this.hideProgress();
                window.location.href = path;
                return;
            } finally {
                this.isTransitioning = false;
                window._spaNavigating = false;
                const navbar = document.querySelector(".navbar");
                if (navbar) void navbar.offsetHeight;
            }
        }

        async fetchPage(path) {
            const isUncacheable = NO_CACHE_PATHS.some((p) => path.startsWith(p));
            if (!isUncacheable && this.cache.has(path)) {
                return this.cache.get(path);
            }
            if (this.inflight.has(path)) {
                return this.inflight.get(path);
            }

            const fetchOptions = {
                headers: { "X-Requested-With": "XMLHttpRequest" }
            };
            if (isUncacheable) {
                fetchOptions.headers["Cache-Control"] = "no-cache";
            }

            const req = fetch(path, fetchOptions)
                .then((res) => {
                    if (!res.ok) throw new Error(`HTTP error ${res.status}`);
                    return res.text();
                })
                .then((html) => {
                    if (!isUncacheable) {
                        if (this.cache.size >= 12) {
                            const oldest = this.cache.keys().next().value;
                            this.cache.delete(oldest);
                        }
                        this.cache.set(path, html);
                    }
                    return html;
                })
                .finally(() => {
                    this.inflight.delete(path);
                });

            this.inflight.set(path, req);
            return req;
        }

        updateContent(html, path) {
            const parser = new DOMParser();
            const doc = parser.parseFromString(html, "text/html");
            const newBodyContent = doc.body;
            const currentContent = document.querySelector("#page-content-wrapper");

            if (!newBodyContent || !currentContent) {
                return Promise.resolve();
            }

            const contentSections = [];
            const scriptsToLoad = [];

            Array.from(newBodyContent.children).forEach((child) => {
                const tagName = child.tagName.toLowerCase();
                const className = typeof child.className === "string" ? child.className : "";

                if (
                    tagName === "nav" ||
                    className.includes("navbar") ||
                    className.includes("sponsors-band-container") ||
                    className.includes("newsletter-section") ||
                    className.includes("footer") ||
                    child.id === "page-transition-wrapper"
                ) {
                    return;
                }

                if (tagName === "script") {
                    if (child.src) scriptsToLoad.push(child);
                    return;
                }

                contentSections.push(child);
            });

            currentContent.innerHTML = "";
            contentSections.forEach((section) => {
                currentContent.appendChild(section.cloneNode(true));
            });

            const newTitle = doc.querySelector("title");
            if (newTitle) document.title = newTitle.textContent;

            const newDesc = doc.querySelector('meta[name="description"]');
            const curDesc = document.querySelector('meta[name="description"]');
            if (newDesc && curDesc) {
                curDesc.setAttribute("content", newDesc.getAttribute("content") || "");
            }

            const newScripts = scriptsToLoad.filter((script) => {
                const src = script.getAttribute("src");
                return src && !this.isScriptAlreadyLoaded(src);
            });

            return this.loadScriptsSequentially(newScripts);
        }

        animatePageEntrance(isInitialLoad) {
            const container = document.querySelector("#page-content-wrapper") || document.body;
            if (!container) return;

            if (this.revealObserver) {
                this.revealObserver.disconnect();
                this.revealObserver = null;
            }

            if (prefersReducedMotion()) {
                container.querySelectorAll("[data-hero-stagger], .ui-reveal").forEach((el) => {
                    el.classList.add("is-revealed");
                });
                return;
            }

            const heroItems = container.querySelectorAll("[data-hero-stagger]");
            heroItems.forEach((el) => {
                el.classList.remove("is-revealed");
                el.classList.add("ui-hero-motion");
            });

            requestAnimationFrame(() => {
                heroItems.forEach((el) => el.classList.add("is-revealed"));
            });

            if (this.currentPage && this.currentPage.startsWith("/admin")) {
                return;
            }

            const revealTargets = Array.from(
                container.querySelectorAll(
                    "section.section > .container, .ui-cta-band__inner, .ui-event-card, .contact-sidebar-card, .contact-form-card, .membership-card, .join-form-card"
                )
            ).filter((el) => {
                if (el.closest('[style*="display: none"]') || el.closest("[hidden]")) return false;
                return true;
            });

            if (!revealTargets.length || !("IntersectionObserver" in window)) return;

            const viewportH = window.innerHeight || 900;
            const deferred = [];

            revealTargets.forEach((el) => {
                const rect = el.getBoundingClientRect();
                if (rect.top < viewportH * 0.94) {
                    el.classList.add("ui-reveal");
                    requestAnimationFrame(() => el.classList.add("is-revealed"));
                } else {
                    el.classList.add("ui-reveal");
                    deferred.push(el);
                }
            });

            if (deferred.length) {
                this.revealObserver = new IntersectionObserver(
                    (entries, obs) => {
                        let visibleBatch = 0;
                        entries.forEach((entry) => {
                            if (!entry.isIntersecting) return;
                            const delay = Math.min(visibleBatch, 4) * 45;
                            visibleBatch += 1;
                            entry.target.style.transitionDelay = `${delay}ms`;
                            entry.target.classList.add("is-revealed");
                            obs.unobserve(entry.target);
                        });
                    },
                    { rootMargin: "0px 0px -36px 0px", threshold: 0.04 }
                );
                deferred.forEach((el) => this.revealObserver.observe(el));
            }
        }

        loadStylesheets(html) {
            const doc = new DOMParser().parseFromString(html, "text/html");
            const loaded = new Set(
                Array.from(document.querySelectorAll('link[rel="stylesheet"]'), (link) => link.href)
            );
            const pending = Array.from(doc.head.querySelectorAll('link[rel="stylesheet"][href]'))
                .map((link) => new URL(link.getAttribute("href"), window.location.href).href)
                .filter((href) => !loaded.has(href))
                .map(
                    (href) =>
                        new Promise((resolve) => {
                            const link = document.createElement("link");
                            link.rel = "stylesheet";
                            link.href = href;
                            link.onload = link.onerror = resolve;
                            document.head.appendChild(link);
                        })
                );
            return Promise.all(pending);
        }

        isScriptAlreadyLoaded(src) {
            const targetPath = src.split("?")[0];
            const scripts = document.querySelectorAll("script[src]");
            for (const script of scripts) {
                const existing = script.getAttribute("src") || "";
                if (existing === src || existing.split("?")[0] === targetPath) {
                    return true;
                }
            }
            return false;
        }

        async loadScriptsSequentially(scriptElements) {
            for (const oldScript of scriptElements) {
                await this.loadScript(oldScript);
            }
        }

        loadScript(oldScript) {
            return new Promise((resolve) => {
                const newScript = document.createElement("script");
                Array.from(oldScript.attributes).forEach((attr) => {
                    newScript.setAttribute(attr.name, attr.value);
                });
                newScript.onload = () => resolve();
                newScript.onerror = () => resolve();
                document.body.appendChild(newScript);
            });
        }

        updateActiveNavLink(path) {
            document.querySelectorAll(".nav-link").forEach((link) => {
                link.classList.remove("active");
                const href = link.getAttribute("href");
                if (href === path || (path === "/" && href === "/")) {
                    link.classList.add("active");
                }
            });
        }

        initializePageScripts(path) {
            document.dispatchEvent(new CustomEvent("pageTransitionComplete", { detail: { path } }));
            if (typeof window.highlightActivePage === "function") {
                window.highlightActivePage();
            }
        }

        nextFrame() {
            return new Promise((resolve) => requestAnimationFrame(() => resolve()));
        }

        sleep(ms) {
            return new Promise((resolve) => setTimeout(resolve, ms));
        }
    }

    function initPageTransitions() {
        if (window.pageTransitions && typeof window.pageTransitions.destroy === "function") {
            window.pageTransitions.destroy();
        }
        window.pageTransitions = new PageTransitions();
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initPageTransitions);
    } else {
        initPageTransitions();
    }
})();

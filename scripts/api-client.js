(function() {
    'use strict';
    // Use server-injected config if available, fallback to hostname detection
    const DEBUG_API = window.APP_CONFIG ? window.APP_CONFIG.isDebug : (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1');
    const debugApi = {
        log: (...args) => DEBUG_API && console.log(...args),
        warn: (...args) => DEBUG_API && console.warn(...args),
        error: (...args) => console.error(...args),
        info: (...args) => DEBUG_API && console.info(...args)
    };
    const API_CONFIG = {
        baseURL: window.APP_CONFIG ? window.APP_CONFIG.apiBase : (
            window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1'
                ? 'http://localhost:5000/api'
                : `${window.location.origin}/api`
        ),
        timeout: 10000
    };
    class WOVCCApi {
        constructor(config) {
            this.baseURL = config.baseURL;
            this.timeout = config.timeout;
            this.cachedData = null;
            this.cacheTimestamp = null;
            this.cacheMaxAge = 5 * 60 * 1000;
            this.lastUpdated = null;
            this._fetchPromise = null; // Prevent duplicate concurrent fetches
        }
        formatRelativeTime(isoString) {
            if (!isoString) return 'Unknown';
            const now = new Date();
            const then = new Date(isoString);
            const diffMs = now - then;
            const diffSec = Math.floor(diffMs / 1000);
            const diffMin = Math.floor(diffSec / 60);
            const diffHour = Math.floor(diffMin / 60);
            const diffDay = Math.floor(diffHour / 24);
            if (diffSec < 60) return 'just now';
            if (diffMin < 60) return `${diffMin} minute${diffMin!==1?'s':''} ago`;
            if (diffHour < 24) return `${diffHour} hour${diffHour!==1?'s':''} ago`;
            if (diffDay < 7) return `${diffDay} day${diffDay!==1?'s':''} ago`;
            return then.toLocaleDateString('en-GB', {
                day: 'numeric',
                month: 'short',
                year: 'numeric'
            });
        }
        getLastUpdated() {
            if (!this.lastUpdated) return null;
            return {
                relative: this.formatRelativeTime(this.lastUpdated),
                full: new Date(this.lastUpdated).toLocaleString('en-GB', {
                    day: 'numeric',
                    month: 'long',
                    year: 'numeric',
                    hour: '2-digit',
                    minute: '2-digit'
                })
            };
        }
        async _fetch(endpoint, options = {}) {
            const controller = new AbortController();
            const timeoutId = setTimeout(() => controller.abort(), this.timeout);
            try {
                const response = await fetch(`${this.baseURL}${endpoint}`, {
                    ...options,
                    signal: controller.signal
                });
                clearTimeout(timeoutId);
                if (!response.ok) {
                    throw new Error(`API Error:${response.status}`);
                }
                return await response.json();
            } catch (error) {
                clearTimeout(timeoutId);
                if (error.name === 'AbortError') {
                    throw new Error('Request timeout');
                }
                console.error(`API Error(${endpoint}):`, error);
                throw error;
            }
        }
        async _fetchAllData() {
            const now = Date.now();
            if (this.cachedData && this.cacheTimestamp && (now - this.cacheTimestamp < this.cacheMaxAge)) {
                debugApi.log('Using cached data');
                return this.cachedData;
            }
            // Prevent duplicate concurrent fetches - return existing promise if one is in progress
            if (this._fetchPromise) {
                debugApi.log('Fetch already in progress, returning existing promise');
                return this._fetchPromise;
            }
            try {
                debugApi.log('Fetching fresh data from API...');
                this._fetchPromise = this._fetch('/data?source=file');
                const data = await this._fetchPromise;
                if (data.success) {
                    this.cachedData = data;
                    this.cacheTimestamp = Date.now();
                    this.lastUpdated = data.last_updated || null;
                    console.log(`Data fetched successfully(last updated:${data.last_updated})`);
                    return data;
                } else {
                    throw new Error('API returned unsuccessful response');
                }
            } catch (error) {
                debugApi.error('Failed to fetch all data:', error);
                if (this.cachedData) {
                    debugApi.warn('Using stale cached data as fallback');
                    return this.cachedData;
                }
                throw error;
            } finally {
                this._fetchPromise = null;
            }
        }
        async healthCheck() {
            try {
                const data = await this._fetch('/health');
                return data;
            } catch (error) {
                debugApi.error('Health check failed:', error);
                return {
                    status: 'error',
                    message: error.message
                };
            }
        }
        async getTeams() {
            try {
                const data = await this._fetchAllData();
                return data.teams || [];
            } catch (error) {
                debugApi.error('Failed to fetch teams:', error);
                return [];
            }
        }
        async getFixtures(teamId = 'all') {
            try {
                const data = await this._fetchAllData();
                let fixtures = data.fixtures || [];
                if (teamId && teamId !== 'all') {
                    fixtures = fixtures.filter(f => f.team_id === teamId || f.team_id === String(teamId));
                }
                fixtures.sort((a, b) => {
                    const dateA = new Date(a.date_iso || a.date_str);
                    const dateB = new Date(b.date_iso || b.date_str);
                    return dateA - dateB;
                });
                return fixtures;
            } catch (error) {
                debugApi.error('Failed to fetch fixtures:', error);
                return [];
            }
        }
        async getResults(teamId = 'all', limit = 10) {
            try {
                const data = await this._fetchAllData();
                let results = data.results || [];
                if (teamId && teamId !== 'all') {
                    results = results.filter(r => r.team_id === teamId || r.team_id === String(teamId));
                }
                results.sort((a, b) => {
                    const dateA = new Date(a.date_iso || a.date_str);
                    const dateB = new Date(b.date_iso || b.date_str);
                    return dateB - dateA;
                });
                if (limit && limit > 0) {
                    results = results.slice(0, limit);
                }
                return results;
            } catch (error) {
                debugApi.error('Failed to fetch results:', error);
                return [];
            }
        }
        async checkMatchStatus() {
            try {
                const data = await this._fetchAllData();
                const fixtures = data.fixtures || [];
                const today = new Date().toISOString().split('T')[0];
                const hasMatchesToday = fixtures.some(f => f.date_iso === today);
                return hasMatchesToday;
            } catch (error) {
                debugApi.error('Failed to check match status:', error);
                return false;
            }
        }
        clearCache() {
            this.cachedData = null;
            this.cacheTimestamp = null;
            this.lastUpdated = null;
            debugApi.log('Local cache cleared');
        }
        renderLastUpdated(container) {
            if (!container) return;
            const lastUpdated = this.getLastUpdated();
            if (!lastUpdated) {
                container.innerHTML = '';
                return;
            }
            container.innerHTML = `<div class="last-updated-display" style="text-align:center;margin-top:15px;padding:10px 0;color:var(--text-light);font-size:0.85rem;"><span style="color:var(--text-light);">Last updated:</span><span class="last-updated-time" style="color:var(--primary-color);font-weight:500;margin-left:5px;cursor:help;" title="${lastUpdated.full}">${lastUpdated.relative}</span></div>`;
        }
        async refreshData() {
            this.clearCache();
            return await this._fetchAllData();
        }
        _formatMatchSummary(summary) {
            if (!summary) return "";
            const trimmed = String(summary).trim();
            // Only normalize ALL-CAPS Play-Cricket summaries to clean sentence case
            if (trimmed !== trimmed.toUpperCase()) return trimmed;
            const lower = trimmed.toLowerCase();
            let formatted = lower.charAt(0).toUpperCase() + lower.slice(1);
            // Restore common cricket acronyms & club abbreviations
            formatted = formatted.replace(/\b(cc|xi|wovcc|ecb|ov)\b/gi, (m) => m.toUpperCase());
            formatted = formatted.replace(/\bu(\d{1,2})s?\b/gi, (m) => "U" + m.slice(1).toLowerCase());
            // Title-case words before CC
            formatted = formatted.replace(/([a-z][a-z\x27-]+)(?=\s+(?:[a-z][a-z\x27-]+\s+){0,3}CC\b)/gi, (w) => {
                if (["by", "on", "of", "the", "and", "in", "for"].includes(w.toLowerCase())) return w.toLowerCase();
                return w.charAt(0).toUpperCase() + w.slice(1).toLowerCase();
            });
            return formatted;
        }
        _iconSvg(name) {
            if (name === "clock") {
                return `<svg class="ui-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"></circle><polyline points="12 7 12 12 15.5 14"></polyline></svg>`;
            }
            if (name === "map-pin") {
                return `<svg class="ui-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"></path><circle cx="12" cy="10" r="3"></circle></svg>`;
            }
            return "";
        }
        _renderFormGuide(formGuide) {
            if (!formGuide || !formGuide.length) return "";
            let html = `<div class="ui-form-guide"><span class="ui-form-guide__label">Form</span>`;
            formGuide.forEach(function (f) {
                const fUpper = String(f).toUpperCase();
                let cls = "ui-form-pip--n";
                if (fUpper === "W") cls = "ui-form-pip--w";
                else if (fUpper === "L") cls = "ui-form-pip--l";
                else if (fUpper === "D" || fUpper === "T") cls = "ui-form-pip--d";
                html += `<span class="ui-form-pip ${cls}">${fUpper}</span>`;
            });
            html += `</div>`;
            return html;
        }
        renderFixturesSkeleton(container, count = 2) {
            if (!container) return;
            let html = "";
            for (let i = 0; i < count; i++) {
                html += `<div class="fixture-card-link"><div class="fixture-card match-card"><div class="match-card__header"><div class="skeleton-loader" style="width:140px;height:14px;"></div><div class="skeleton-loader" style="width:110px;height:14px;"></div></div><div class="match-card__scores"><div class="skeleton-loader" style="width:76%;height:16px;"></div><div class="skeleton-loader" style="width:68%;height:16px;"></div></div></div></div>`;
            }
            container.innerHTML = html;
        }
        renderResultsSkeleton(container, count = 2) {
            if (!container) return;
            let html = "";
            for (let i = 0; i < count; i++) {
                html += `<div class="result-card-link"><div class="result-card match-card"><div class="match-card__header"><div class="skeleton-loader" style="width:160px;height:14px;"></div><div class="skeleton-loader" style="width:110px;height:14px;"></div></div><div class="match-card__scores"><div class="skeleton-loader" style="width:82%;height:16px;"></div><div class="skeleton-loader" style="width:74%;height:16px;"></div></div></div></div>`;
            }
            container.innerHTML = html;
        }
        renderLoadingSpinner(container, message = "Loading...") {
            if (!container) return;
            container.innerHTML = `<div class="loading-spinner-container"><div class="skeleton-spinner"></div><span>${message}</span></div>`;
        }
        renderFixtures(fixtures, container, limit = null) {
            if (!container) return;
            if (!fixtures || fixtures.length === 0) {
                container.innerHTML = `<div class="ui-empty-state">No upcoming fixtures scheduled for this team.</div>`;
                return;
            }
            const displayFixtures = limit ? fixtures.slice(0, limit) : fixtures;
            let html = "";
            displayFixtures.forEach((fixture) => {
                const timeText = fixture.time ? `${fixture.time}` : "";
                const locationText = fixture.location ? `${fixture.location}` : "";
                const matchUrlRaw = fixture.match_url || "#";
                let matchUrl = matchUrlRaw;
                let isLiveLink = false;

                if (String(matchUrlRaw).includes("/website/results/")) {
                    isLiveLink = true;
                } else {
                    const m = String(matchUrlRaw).match(/match_details\?id=(\d+)/);
                    if (m && m[1]) {
                        const id = m[1];
                        const hasResult = this.cachedData && Array.isArray(this.cachedData.results) && this.cachedData.results.some(function (r) {
                            if (!r || !r.match_url) return false;
                            const ru = String(r.match_url);
                            return ru.includes(`/website/results/${id}`) || ru.endsWith(`/${id}`) || ru.includes(id);
                        });
                        let matchHasStarted = false;
                        if (fixture.date_iso) {
                            const now = new Date();
                            const timePart = fixture.time ? fixture.time.trim() : "13:00";
                            const matchDateTime = new Date(`${fixture.date_iso}T${timePart}:00`);
                            if (!isNaN(matchDateTime.getTime()) && now >= matchDateTime) {
                                matchHasStarted = true;
                            }
                        }
                        if (hasResult || matchHasStarted) {
                            matchUrl = `https://wov.play-cricket.com/website/results/${id}`;
                            isLiveLink = true;
                        }
                    }
                }

                const liveBadgeHtml = isLiveLink
                    ? `<span class="ui-badge ui-badge--live"><span class="ui-status-dot" aria-hidden="true"></span>Live</span>`
                    : "";
                const dateDisplay = fixture.date_str || fixture.date_iso || "";
                const formGuideHtml = this._renderFormGuide(fixture.form_guide);
                const metaHtml = (timeText || locationText || formGuideHtml)
                    ? `<div class="match-card__footer"><div class="match-card__meta-list">${timeText ? `<span class="ui-meta-item ui-tabular">${this._iconSvg("clock")}<span>${timeText}</span></span>` : ""}${locationText ? `<span class="ui-meta-item">${this._iconSvg("map-pin")}<span>${locationText}</span></span>` : ""}</div>${formGuideHtml}</div>`
                    : "";

                html += `<a href="${matchUrl}" target="_blank" rel="noopener noreferrer" class="fixture-card-link fixture-item"><article class="fixture-card match-card"><div class="match-card__header"><div class="match-card__team-meta"><span class="match-card__team-name">${fixture.team_name_scraping || "Team"}</span>${liveBadgeHtml}</div><span class="match-card__date">${dateDisplay}</span></div><div class="match-card__scores"><div class="match-card__row"><div class="match-card__side"><span class="match-card__side-tag">Home</span><span>${fixture.home_team}</span></div></div><div class="match-card__row"><div class="match-card__side"><span class="match-card__side-tag">Away</span><span>${fixture.away_team}</span></div></div></div>${metaHtml}</article></a>`;
            });
            container.innerHTML = html;
        }
        renderResults(results, container, limit = null) {
            if (!container) return;
            if (!results || results.length === 0) {
                container.innerHTML = `<div class="ui-empty-state">No recent results available for this team.</div>`;
                return;
            }
            const displayResults = limit ? results.slice(0, limit) : results;
            let html = "";
            displayResults.forEach((result) => {
                let resultClass = "draw";
                let resultLabel = "Draw";
                let badgeClass = "ui-badge--draw";

                if (result.is_win) {
                    resultClass = "win";
                    resultLabel = "Won";
                    badgeClass = "ui-badge--win";
                } else if (result.is_loss) {
                    resultClass = "loss";
                    resultLabel = "Lost";
                    badgeClass = "ui-badge--loss";
                } else if (result.is_abandoned) {
                    resultClass = "abandoned";
                    resultLabel = "Abandoned";
                    badgeClass = "ui-badge--neutral";
                } else if (result.is_tied) {
                    resultClass = "draw";
                    resultLabel = "Tied";
                    badgeClass = "ui-badge--draw";
                }

                const isHome = result.home_team && result.home_team.toLowerCase().includes("wickersley");
                const opponentLogo = isHome ? result.away_logo_url : result.home_logo_url;
                const logoHtml = opponentLogo
                    ? `<img src="${opponentLogo}" class="opponent-logo match-card__club-logo" alt="Opponent crest">`
                    : "";
                const formGuideHtml = this._renderFormGuide(result.form_guide);
                const summaryText = this._formatMatchSummary(result.summary);
                const dateDisplay = result.date_str || result.date_iso || "";
                const matchUrl = result.match_url || "#";

                const footerHtml = (summaryText || formGuideHtml)
                    ? `<div class="match-card__footer">${summaryText ? `<span class="match-card__summary">${summaryText}</span>` : "<span></span>"}${formGuideHtml}</div>`
                    : "";

                html += `<a href="${matchUrl}" target="_blank" rel="noopener noreferrer" class="result-card-link result-item"><article class="result-card match-card ${resultClass}"><div class="match-card__header"><div class="match-card__team-meta">${logoHtml}<span class="match-card__team-name">${result.team_name_scraping || "Team"}</span><span class="ui-badge ${badgeClass}">${resultLabel}</span></div><span class="match-card__date">${dateDisplay}</span></div><div class="match-card__scores"><div class="match-card__row"><div class="match-card__side"><span class="match-card__side-tag">Home</span><span>${result.home_team}</span></div>${result.home_score ? `<span class="match-card__score">${result.home_score}</span>` : ""}</div><div class="match-card__row"><div class="match-card__side"><span class="match-card__side-tag">Away</span><span>${result.away_team}</span></div>${result.away_score ? `<span class="match-card__score">${result.away_score}</span>` : ""}</div></div>${footerHtml}</article></a>`;
            });
            container.innerHTML = html;
            container.querySelectorAll(".opponent-logo").forEach(function (img) {
                img.addEventListener("error", function () { this.style.display = "none"; });
            });
        }
    }
    const wovccApi = new WOVCCApi(API_CONFIG);
    window.wovccApi = wovccApi;
    window.WOVCCApi = WOVCCApi;
})();
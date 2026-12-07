/* WOVCC Newsletter Studio — 3-pane email builder. Server owns validation, audience & delivery state. */
(function () {
  "use strict";

  const SETTINGS_ID = "__settings__";
  const sectionNames = {
    rich_text: "Text & images",
    image: "Featured image",
    events: "Club events",
    fixtures: "Cricket fixtures",
    results: "Cricket results",
    football_wov_45s: "WOV 45s Football",
    football_sunday_league: "Wickersley CC FC",
  };
  const automaticTypes = [
    "events",
    "fixtures",
    "results",
    "football_wov_45s",
    "football_sunday_league",
  ];
  const weekdays = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
  ];
  const eyeOpen =
    '<svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>';
  const eyeClosed =
    '<svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 3l18 18"/><path d="M10.6 5.1A10.6 10.6 0 0 1 12 5c6.4 0 10 7 10 7a17.6 17.6 0 0 1-3.2 4.2M6.6 6.6A17.4 17.4 0 0 0 2 12s3.6 7 10 7a9.7 9.7 0 0 0 5.4-1.6"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/></svg>';

  let state = null;

  function element(id) {
    return state.root.querySelector("#" + id);
  }
  function selectedSection() {
    if (state.selectedId === SETTINGS_ID) return null;
    return state.document.sections.find((s) => s.id === state.selectedId);
  }
  function escapeHtml(value) {
    return String(value == null ? "" : value).replace(
      /[&<>"']/g,
      (ch) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[ch],
    );
  }

  async function api(path = "", options = {}) {
    const response = await window.WOVCCAuth.authenticatedFetch(
      "/admin/newsletter" + path,
      {
        ...options,
        headers: { "X-Newsletter-Admin": "1", ...options.headers },
      },
    );
    const payload = await response.json();
    if (!response.ok || !payload.success) {
      throw new Error(payload.error || "The newsletter request failed.");
    }
    return payload;
  }

  function feedback(message, error = false) {
    const box = element("nl-feedback");
    box.textContent = message;
    box.classList.toggle("is-error", error);
    box.hidden = false;
  }

  function markDirty() {
    state.dirty = true;
    state.changeNumber += 1;
    const pill = element("nl-save-state");
    pill.textContent = "Unsaved changes";
    pill.classList.add("is-dirty");
    element("nl-save").disabled = false;
    updateSendState();
    schedulePreview();
  }

  function formatUkDateTime(iso) {
    if (!iso) return "—";
    return (
      new Date(iso).toLocaleString("en-GB", {
        weekday: "short",
        day: "numeric",
        month: "short",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
        timeZone: "Europe/London",
      }) + " UK"
    );
  }

  function activeQueueCampaign() {
    return (state.history || []).find((ed) =>
      ["queued", "sending", "waiting", "paused"].includes(ed.status),
    );
  }

  function campaignPresentation(edition) {
    const scheduledMs = edition.scheduled_at ? Date.parse(edition.scheduled_at) : 0;
    const isFuture = edition.status === "queued" && scheduledMs > Date.now();
    if (isFuture) {
      return {
        label: "Scheduled",
        pillClass: "is-scheduled",
        headline: `Starts ${formatUkDateTime(edition.scheduled_at)} · Not started yet`,
        subline: `Locked ${formatUkDateTime(edition.created_at)} · ${edition.recipient_count} recipients`,
      };
    }
    if (edition.status === "sending" || edition.status === "queued") {
      return {
        label: "Sending now",
        pillClass: "is-sending",
        headline: `Sending · ${edition.sent_count} / ${edition.recipient_count} accepted by Brevo`,
        subline: `Started ${formatUkDateTime(edition.scheduled_at || edition.created_at)}`,
      };
    }
    if (edition.status === "waiting") {
      return {
        label: "Waiting for next batch",
        pillClass: "is-waiting",
        headline: `Batch in progress · ${edition.sent_count} / ${edition.recipient_count} accepted`,
        subline: edition.next_attempt_at
          ? `Next batch: ${formatUkDateTime(edition.next_attempt_at)}`
          : "Waiting for daily allowance",
      };
    }
    if (edition.status === "paused") {
      return {
        label: "Paused",
        pillClass: "is-paused",
        headline: `Paused · ${edition.sent_count} / ${edition.recipient_count} accepted`,
        subline: `Created ${formatUkDateTime(edition.created_at)}`,
      };
    }
    if (edition.status === "cancelled") {
      return {
        label: "Cancelled",
        pillClass: "is-cancelled",
        headline: `Cancelled · ${edition.sent_count} / ${edition.recipient_count} sent before cancelling`,
        subline: `Created ${formatUkDateTime(edition.created_at)}`,
      };
    }
    if (edition.status === "expired") {
      return {
        label: "Expired",
        pillClass: "is-cancelled",
        headline: `Expired · ${edition.sent_count} / ${edition.recipient_count} sent`,
        subline: `Created ${formatUkDateTime(edition.created_at)}`,
      };
    }
    return {
      label: "Sent",
      pillClass: "is-sent",
      headline: `Sent ${formatUkDateTime(edition.scheduled_at || edition.created_at)} · ${edition.sent_count} / ${edition.recipient_count} accepted`,
      subline: edition.skipped_count ? `${edition.skipped_count} skipped` : "",
    };
  }

  function effectiveCapacity() {
    const { active, used_today: used, smtp_configured: smtp } = state.capacity;
    const limit = state.settings.daily_limit;
    const available = limit
      ? Math.max(
          0,
          Math.min(
            limit -
              state.settings.daily_reserve -
              (state.capacity.newsletters_today || 0),
            limit - used,
          ),
        )
      : null;
    return {
      active,
      available,
      smtp,
      ready:
        smtp &&
        active > 0 &&
        (state.settings.batch_mode ||
          available === null ||
          active <= available),
    };
  }

  function updateSendState() {
    if (!state.ready) return;
    const capacity = effectiveCapacity();
    const activeJob = activeQueueCampaign();
    element("nl-send").disabled =
      state.dirty || !capacity.ready || state.sending || Boolean(activeJob);
    element("nl-send-now").disabled =
      state.dirty ||
      !capacity.smtp ||
      !capacity.active ||
      (capacity.available !== null && capacity.available < 1) ||
      state.sending ||
      Boolean(activeJob);
    element("nl-test").disabled = !capacity.smtp || capacity.available === 0;
    let hint = "";
    if (!capacity.smtp) hint = "Brevo SMTP needs configuring on the server.";
    else if (!capacity.active) hint = "No subscribed contacts available.";
    else if (activeJob)
      hint = "Another edition is currently scheduled or sending. Cancel it in Schedule or History first.";
    else if (!capacity.ready)
      hint = "Enable fixed weekday groups in Schedule to fit the daily limit.";
    else if (state.dirty) hint = "Save your draft before sending.";
    element("nl-send-hint").textContent = hint;
  }

  function renderOverview() {
    const capacity = effectiveCapacity();
    element("nl-audience-count").textContent = capacity.active.toLocaleString();
    element("nl-audience-active").textContent =
      capacity.active.toLocaleString();
    element("nl-audience-unsubscribed").textContent =
      state.capacity.unsubscribed.toLocaleString();
    element("nl-audience-bounced").textContent =
      state.capacity.bounced.toLocaleString();
    const next = state.settings.next_send_at;
    element("nl-next-date").textContent = next
      ? new Date(next).toLocaleDateString("en-GB", {
          weekday: "short",
          day: "numeric",
          month: "short",
          timeZone: "Europe/London",
        })
      : "Unscheduled";
    element("nl-next-time").textContent =
      `${weekdays[state.settings.send_weekday]} · ${state.settings.send_time} · UK`;
    element("nl-delivery-state").textContent = state.settings.enabled
      ? "Weekly auto on"
      : "Paused";
    element("nl-delivery-detail").textContent = state.settings.enabled
      ? "Sends automatically"
      : "Enable in Schedule";
    const notice = element("nl-capacity-notice");
    const showNotice = !capacity.smtp || !capacity.active || (!capacity.ready && state.settings.enabled);
    notice.hidden = !showNotice;
    if (!capacity.smtp) {
      notice.textContent =
        "Brevo SMTP is not configured on the server. You can design and preview freely.";
    } else if (!capacity.active) {
      notice.textContent =
        "No active subscribers are available. Check Contacts for details.";
    } else if (!capacity.ready) {
      notice.textContent =
        "Enable fixed weekday groups in Schedule to send within the daily Brevo limit.";
    }
    const autoPill = element("nl-auto-pill");
    if (autoPill) {
      autoPill.textContent = state.settings.enabled ? "Auto-send ON" : "Paused";
      autoPill.classList.toggle("is-on", state.settings.enabled);
    }
    const dayName = weekdays[state.settings.send_weekday];
    const nextFull = next ? formatUkDateTime(next) : `${dayName} at ${state.settings.send_time} UK`;
    const sentence = element("nl-schedule-sentence");
    if (sentence) {
      sentence.innerHTML = state.settings.enabled
        ? `Every <strong>${dayName} at ${escapeHtml(state.settings.send_time)} UK time</strong>, WOVCC will automatically build a fresh edition with the latest events, cricket, and football scores, and send it to <strong>${capacity.active.toLocaleString()} active subscribers</strong>. Next send: <strong>${escapeHtml(nextFull)}</strong>.`
        : `Weekly automation is currently <strong>paused</strong>. Turn on automatic weekly send below and click <strong>Save schedule</strong> to send every ${dayName} at ${escapeHtml(state.settings.send_time)} UK time.`;
    }
    const popStatus = element("nl-popover-status");
    const activeJob = activeQueueCampaign();
    if (popStatus) {
      if (activeJob) {
        const pres = campaignPresentation(activeJob);
        popStatus.innerHTML = `<strong>${escapeHtml(pres.label)}:</strong> ${escapeHtml(pres.headline)}`;
      } else if (state.settings.enabled) {
        popStatus.innerHTML = `<strong>Weekly auto-send is ON</strong> — next automatic send is <strong>${escapeHtml(nextFull)}</strong> (pulls fresh weekend scores automatically). You do not need to lock a snapshot.`;
      } else {
        popStatus.innerHTML = `<strong>Weekly auto-send is paused.</strong> Use <em>Send now</em> to send immediately, or turn on automation in <em>Schedule</em>.`;
      }
    }
    const lockNote = element("nl-schedule-lock-note");
    if (lockNote) {
      lockNote.innerHTML = `Freezes today’s preview now and schedules it for <strong>${escapeHtml(nextFull)}</strong>. Skips auto-pulling weekend scores.`;
    }
    element("nl-budget-detail").textContent =
      capacity.available === null
        ? `Paid Brevo plan (no daily cap) — all ${capacity.active.toLocaleString()} active subscribers receive each edition together. ${state.capacity.used_today} emails submitted today.`
        : `Daily newsletter cap: ${state.settings.daily_limit - state.settings.daily_reserve} (reserving ${state.settings.daily_reserve}). Submitted today: ${state.capacity.newsletters_today || 0} newsletters, ${state.capacity.other_emails_today || 0} other. Remaining: ${capacity.available}.`;
    element("nl-group-summary").textContent =
      capacity.available === null
        ? "No daily splitting needed on the Paid plan."
        : (state.groups || []).length
          ? state.groups
              .map(
                (g) =>
                  `${weekdays[(state.settings.send_weekday + g.group) % 7]}: ${g.contacts}`,
              )
              .join(" · ")
          : "Weekly groups are assigned when saving or queueing.";
    const imported = state.settings.audience_imported_at;
    element("nl-import-status").textContent = imported
      ? `${state.importedContacts || 0} original records imported on ` +
        new Date(imported).toLocaleDateString("en-GB", {
          timeZone: "Europe/London",
        }) +
        "."
      : "Contacts are stored locally by WOVCC.";
    element("nl-excluded-count").textContent =
      `${state.capacity.invalid || 0} invalid · ${state.capacity.held || 0} held · ${state.capacity.pending || 0} pending.`;
    element("nl-provider-status").textContent =
      state.provider && state.provider.connected
        ? "Webhooks connected. Latest event: " +
          new Date(state.provider.last_event_at).toLocaleString("en-GB")
        : "Delivery callbacks are not connected yet.";
    element("nl-webhook-url").value = state.provider ? state.provider.url : "";
    const layoutLabels = { spotlight: "Spotlight", classic: "Classic", compact: "Digest" };
    element("nl-settings-summary").textContent =
      `${layoutLabels[state.document.layout] || "Spotlight"} · ${state.document.title || "Untitled"}`;
    updateSendState();
  }

  function renderSections() {
    const sections = state.document.sections;
    element("nl-settings-select").classList.toggle(
      "is-selected",
      state.selectedId === SETTINGS_ID,
    );
    element("nl-settings-select").setAttribute(
      "aria-pressed",
      String(state.selectedId === SETTINGS_ID),
    );
    element("nl-section-counter").textContent = `${sections.length} / 20`;

    element("nl-section-list").innerHTML = sections
      .map((section, index) => {
        const isAuto = automaticTypes.includes(section.type);
        const count = state.counts[section.id];
        const pillHtml = isAuto
          ? `<span class="nl-row-pill ${count === 0 ? "is-empty" : ""}">${count === undefined ? "…" : count}</span>`
          : "";
        return `
      <li class="nl-section-row ${section.id === state.selectedId ? "is-selected" : ""} ${section.enabled ? "" : "is-excluded"}"
          data-section-id="${escapeHtml(section.id)}" draggable="true">
        <span class="nl-drag-grip" title="Drag to reorder" aria-hidden="true">⋮⋮</span>
        <button type="button" class="nl-section-select" data-section-action="select" aria-pressed="${section.id === state.selectedId}">
          <span style="min-width:0;flex:1">
            <strong>${escapeHtml(section.title || sectionNames[section.type])}</strong>
            <small>${escapeHtml(sectionNames[section.type])}${section.enabled ? "" : " · hidden"}</small>
          </span>
        </button>
        ${pillHtml}
        <button type="button" class="nl-visibility" data-section-action="toggle" aria-pressed="${section.enabled}" aria-label="${section.enabled ? "Hide" : "Show"} section ${index + 1}" title="${section.enabled ? "Click to hide" : "Click to show"}">${section.enabled ? eyeOpen : eyeClosed}</button>
      </li>`;
      })
      .join("");

    state.root.querySelectorAll("[data-add-section]").forEach((btn) => {
      btn.disabled = sections.length >= 20;
    });
  }

  function renderEditor() {
    const section = selectedSection();
    const isSettings = !section;
    element("nl-email-settings-panel").hidden = !isSettings;
    element("nl-section-editor").hidden = isSettings;
    if (isSettings) return;

    const index = state.document.sections.findIndex((s) => s.id === section.id);
    state.inlineImage = null;
    element("nl-inline-image-tools").hidden = true;
    element("nl-section-badge").textContent = sectionNames[section.type] || section.type;
    element("nl-section-type").textContent = section.title || sectionNames[section.type];
    element("nl-section-title").value = section.title;
    element("nl-section-enabled").checked = section.enabled;
    element("nl-section-up").disabled = index <= 0;
    element("nl-section-down").disabled = index >= state.document.sections.length - 1;
    element("nl-section-remove").disabled = state.document.sections.length <= 1;

    const isAuto = automaticTypes.includes(section.type);
    element("nl-rich-text-panel").hidden = section.type !== "rich_text";
    element("nl-image-panel").hidden = section.type !== "image";
    element("nl-automatic-panel").hidden = !isAuto;

    if (section.type === "rich_text") {
      state.loadingEditor = true;
      state.quill.setContents([], "silent");
      state.quill.clipboard.dangerouslyPasteHTML(0, section.html || "", "silent");
      state.loadingEditor = false;
    }

    if (isAuto) {
      const isFootball = [
        "football_wov_45s",
        "football_sunday_league",
      ].includes(section.type);
      const isSundayFootball = section.type === "football_sunday_league";
      element("nl-section-limit").value = section.limit;
      element("nl-section-days").value = section.days;
      element("nl-days-label").textContent = [
        "results",
        "football_wov_45s",
        "football_sunday_league",
      ].includes(section.type)
        ? "Days to look back"
        : "Days ahead";
      element("nl-event-images-field").hidden =
        section.type !== "events" && !isSundayFootball;
      element("nl-images-label").textContent = isSundayFootball
        ? "Include Facebook match photos"
        : "Include event images";
      element("nl-section-images").checked = section.images !== false;
      element("nl-football-fixtures-field").hidden = !isFootball;
      element("nl-section-show-fixtures").checked = section.show_fixtures !== false;
      element("nl-football-writeup-field").hidden = !isSundayFootball;
      element("nl-section-include-writeup").checked =
        section.include_writeup !== false;
      element("nl-football-refresh-row").hidden = !isFootball;
      element("nl-football-custom-panel").hidden = !isFootball;
      element("nl-fb-inline-image-tools").hidden = true;
      state.fbInlineImage = null;
      if (isFootball) {
        element("nl-section-custom-fallback").checked =
          section.custom_only_when_empty === true;
        state.loadingEditor = true;
        state.fbQuill.setContents([], "silent");
        state.fbQuill.clipboard.dangerouslyPasteHTML(
          0,
          section.custom_html || "",
          "silent",
        );
        state.loadingEditor = false;
      }
      element("nl-auto-description").textContent = {
        events:
          "Published, scheduled events from the edition date onwards. Cancelled and postponed events are excluded.",
        fixtures:
          "Upcoming cricket fixtures from Play-Cricket starting on the edition date.",
        results:
          "Completed cricket results before the edition date with scores and scorecards.",
        football_wov_45s:
          "Automatically pulls WOV 45s scores and upcoming fixtures from FA Full-Time.",
        football_sunday_league:
          "Automatically pulls Wickersley CC FC scores from FA Full-Time alongside match writeups and photos from @JokerWickFC on Facebook.",
      }[section.type];
      renderSectionCount();
    }

    if (section.type === "image") {
      element("nl-image-alt").value = section.alt || "";
      element("nl-image-caption").value = section.caption || "";
      element("nl-image-width").value = section.width;
      element("nl-image-align").value = section.alignment;
      const image = element("nl-feature-image");
      image.hidden = !section.image_url;
      if (section.image_url) image.src = section.image_url;
      else image.removeAttribute("src");
    }
  }

  function renderSectionCount() {
    const section = selectedSection();
    if (!section || !automaticTypes.includes(section.type)) return;
    const count = state.counts[section.id];
    element("nl-auto-count").textContent =
      count === undefined
        ? "Updating preview…"
        : count === 0
          ? "0 items in this date range (section hidden from email)"
          : `${count} item${count === 1 ? "" : "s"} included in this preview`;
  }

  function selectSection(id) {
    state.selectedId = id;
    renderSections();
    renderEditor();
  }

  function schedulePreview() {
    clearTimeout(state.previewTimer);
    element("nl-preview-status").textContent = "Updating preview…";
    state.previewTimer = setTimeout(refreshPreview, 450);
  }

  function scalePreview() {
    if (!state || !state.root.isConnected) return;
    const surface = element("nl-preview-surface");
    const frame = element("nl-preview-frame");
    const isMobile = surface.classList.contains("is-mobile");
    const targetWidth = isMobile ? 375 : 660;
    const available = Math.max(1, surface.clientWidth - 28);
    const scale = Math.min(1, available / targetWidth);
    frame.style.width = targetWidth + "px";
    frame.style.transform = scale < 0.99 ? `scale(${scale})` : "none";
    frame.style.height =
      scale < 0.99
        ? Math.max(520, surface.clientHeight - 28) / scale + "px"
        : Math.max(520, surface.clientHeight - 28) + "px";
    frame.style.marginLeft =
      Math.max(0, (available - targetWidth * scale) / 2) + "px";
  }

  async function refreshPreview() {
    if (!state || !state.ready || !state.root.isConnected) return;
    const current = state;
    const sequence = ++current.previewSequence;
    try {
      const preview = await api("/preview", {
        method: "POST",
        body: JSON.stringify({
          document: current.document,
          edition_date: element("nl-edition-date").value,
          daily_limit: current.settings.daily_limit,
        }),
      });
      if (state !== current || sequence !== current.previewSequence) return;
      element("nl-preview-frame").srcdoc = preview.html;
      element("nl-preview-subject").textContent = preview.subject;
      current.counts = preview.counts || {};
      renderSections();
      renderSectionCount();
      if (element("nl-football-updated")) {
        element("nl-football-updated").textContent = preview.football_updated_at
          ? "Last synced " +
            new Date(
              preview.football_updated_at +
                (preview.football_updated_at.endsWith("Z") ? "" : "Z"),
            ).toLocaleString("en-GB", { timeZone: "Europe/London" })
          : "Waiting for first sync";
      }
      const stale =
        preview.cricket_updated_at &&
        Date.now() -
          Date.parse(
            preview.cricket_updated_at +
              (preview.cricket_updated_at.endsWith("Z") ? "" : "Z"),
          ) >
          48 * 3600 * 1000;
      element("nl-preview-status").textContent = stale
        ? "Preview ready · cricket cache is over 48h old"
        : "Preview up to date";
    } catch (error) {
      if (state !== current || sequence !== current.previewSequence) return;
      element("nl-preview-status").textContent = error.message;
    }
  }

  async function withBusy(button, message, task) {
    const label = button.textContent;
    button.textContent = message;
    button.disabled = true;
    try {
      return await task();
    } catch (error) {
      feedback(error.message, true);
      return null;
    } finally {
      button.textContent = label;
      button.disabled = false;
      updateSendState();
    }
  }

  async function saveDraft() {
    const changeNumber = state.changeNumber;
    const snapshot = JSON.parse(
      JSON.stringify({ ...state.settings, document: state.document }),
    );
    await withBusy(element("nl-save"), "Saving…", async () => {
      const payload = await api("", {
        method: "PUT",
        body: JSON.stringify(snapshot),
      });
      state.settings.revision = payload.settings.revision;
      state.capacity = payload.capacity;
      state.history = payload.history;
      if (changeNumber === state.changeNumber) {
        state.settings = payload.settings;
        state.document = payload.settings.document;
        state.dirty = false;
        const pill = element("nl-save-state");
        pill.textContent = "Saved";
        pill.classList.remove("is-dirty");
        element("nl-edition-date").value = payload.edition_date;
        renderSections();
      }
      renderOverview();
      renderHistory();
      schedulePreview();
      feedback(
        state.settings.enabled
          ? "Design and weekly schedule saved."
          : "Draft saved.",
      );
    });
    element("nl-save").disabled = !state.dirty;
  }

  function renderCampaignCard(edition) {
    const active = ["queued", "sending", "waiting", "paused"].includes(
      edition.status,
    );
    const pres = campaignPresentation(edition);
    const total = Math.max(1, edition.recipient_count || 0);
    const pct = Math.min(100, Math.round(((edition.sent_count || 0) / total) * 100));
    let statsHtml = "";
    if (edition.status === "cancelled" || edition.status === "expired") {
      statsHtml = `${edition.sent_count} sent · ${edition.skipped_count} skipped`;
    } else if (pres.label === "Scheduled") {
      statsHtml = `0 sent yet · ${edition.recipient_count} recipients queued`;
    } else if (edition.stats) {
      statsHtml = `${edition.stats.unique_opens} opens (${edition.stats.open_rate}%) · ${edition.stats.unique_clicks} clicks${edition.stats.pending ? ` · ${edition.stats.pending} waiting` : ""}`;
    }
    return `<article class="nl-history-card ${active ? "is-active-card" : ""}">
      <div class="nl-history-top">
        <div>
          <h4>${escapeHtml(edition.subject)}</h4>
          <p class="nl-history-meta">${escapeHtml(pres.headline)}${pres.subline ? " · " + escapeHtml(pres.subline) : ""}</p>
        </div>
        <div class="nl-history-actions">
          <span class="nl-status-pill ${pres.pillClass}">${escapeHtml(pres.label)}</span>
          ${edition.status === "paused" ? `<button type="button" class="nl-btn nl-btn-outline" data-campaign-id="${edition.id}" data-campaign-action="resume">Resume</button>` : ""}
          ${active ? `<button type="button" class="nl-btn nl-btn-outline" data-campaign-id="${edition.id}" data-campaign-action="cancel">Cancel</button>` : ""}
        </div>
      </div>
      <div class="nl-progress-track"><div class="nl-progress-bar" style="width:${pct}%"></div></div>
      <div class="nl-history-stats"><span>${statsHtml}</span></div>
      ${edition.error ? `<p class="nl-history-meta" style="color:#8f2d22">${escapeHtml(edition.error)}</p>` : ""}
    </article>`;
  }

  function renderHistory() {
    const queueBox = element("nl-schedule-queue");
    const activeList = (state.history || []).filter((ed) =>
      ["queued", "sending", "waiting", "paused"].includes(ed.status),
    );
    const pastList = (state.history || []).filter(
      (ed) => !["queued", "sending", "waiting", "paused"].includes(ed.status),
    );

    if (queueBox) {
      queueBox.innerHTML = activeList.length
        ? `<div class="nl-history-list">${activeList.map(renderCampaignCard).join("")}</div>`
        : `<div class="nl-info-box">${state.settings.enabled ? "No locked snapshot queued — your weekly schedule will build and send a fresh edition automatically." : "Nothing queued right now."}</div>`;
    }

    const container = element("nl-history-list");
    if (!state.history.length) {
      container.innerHTML =
        '<div class="nl-info-box">Sent and scheduled editions will appear here.</div>';
      return;
    }
    const parts = [];
    if (activeList.length) {
      parts.push('<div class="nl-history-group-title">Scheduled &amp; active</div>');
      parts.push(...activeList.map(renderCampaignCard));
    }
    if (pastList.length) {
      parts.push('<div class="nl-history-group-title">Past editions</div>');
      parts.push(...pastList.map(renderCampaignCard));
    }
    container.innerHTML = parts.join("");
  }

  async function refreshHistory() {
    const payload = await api();
    state.capacity = payload.capacity;
    state.history = payload.history;
    state.provider = payload.provider;
    state.importedContacts = payload.imported_contacts;
    state.groups = payload.groups;
    if (!state.dirty) state.settings = payload.settings;
    renderHistory();
    renderOverview();
  }

  function durationLabel(seconds) {
    if (seconds == null) return "—";
    return seconds >= 60
      ? `${Math.floor(seconds / 60)}m ${seconds % 60}s`
      : `${seconds}s`;
  }

  async function refreshStats() {
    const chosen = element("nl-stats-edition").value;
    const payload = await api(
      "/stats" + (chosen ? "?edition=" + encodeURIComponent(chosen) : ""),
    );
    element("nl-stats-edition").innerHTML = payload.editions
      .map(
        (ed) =>
          `<option value="${escapeHtml(ed.id)}">${escapeHtml(ed.date ? new Date(ed.date).toLocaleDateString("en-GB") : "")} · ${escapeHtml(ed.subject)} (${escapeHtml(ed.source)})</option>`,
      )
      .join("");
    if (payload.selected) element("nl-stats-edition").value = payload.selected;
    const metrics = payload.metrics;
    if (!metrics) {
      element("nl-stats-source").textContent =
        "Statistics appear after sending an edition.";
      element("nl-stats-cards").innerHTML = "";
      element("nl-stats-trend").innerHTML = "";
      return;
    }
    element("nl-stats-source").textContent =
      `${metrics.source} · ${metrics.recipients} recipients · ${metrics.sent_at ? new Date(metrics.sent_at).toLocaleString("en-GB") : ""}`;
    const cards = [
      ["Accepted", metrics.accepted.toLocaleString(), "SMTP submissions"],
      [
        "Delivered",
        metrics.source === "WOVCC" && !(state.provider && state.provider.connected)
          ? "—"
          : metrics.delivered.toLocaleString(),
        metrics.source === "WOVCC" && !(state.provider && state.provider.connected)
          ? "Connect webhook"
          : `${metrics.delivery_unknown} pending`,
      ],
      ["Unique opens", metrics.unique_opens.toLocaleString(), `${metrics.open_rate}% open rate`],
      ["Link clicks", metrics.unique_clicks.toLocaleString(), `${metrics.click_rate}% click rate`],
      ["Bounces", metrics.hard_bounces.toLocaleString(), "Excluded automatically"],
      ["Waiting", metrics.pending.toLocaleString(), "Scheduled batches"],
      ["Online read", durationLabel(metrics.average_online_seconds), `${metrics.online_sessions} online visits`],
      ["Inbox read", "—", "Not exposed by email clients"],
    ];
    element("nl-stats-cards").innerHTML = cards
      .map(
        ([label, value, detail]) =>
          `<div class="nl-metric-card"><span class="nl-label">${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong><small>${escapeHtml(detail)}</small></div>`,
      )
      .join("");
    element("nl-stats-trend").innerHTML = payload.recent
      .map(
        (ed) =>
          `<div class="nl-trend-row"><div><strong>${escapeHtml(ed.subject)}</strong><small>${escapeHtml(ed.source)} · ${ed.unique_opens} opens · ${ed.unique_clicks} clicks</small></div><div class="nl-trend-track"><span style="width:${Math.max(0, Math.min(100, Number(ed.open_rate)))}%"></span></div><span>${ed.open_rate}%</span></div>`,
      )
      .join("");
  }

  async function refreshContacts(reset = false) {
    if (reset) state.contactPage = 1;
    const query = new URLSearchParams({
      page: String(state.contactPage || 1),
      status: element("nl-contact-status").value,
      q: element("nl-contact-search").value,
    });
    const payload = await api("/audience?" + query.toString());
    const names = {
      active: "Subscribed",
      held: "Held for review",
      pending: "Awaiting confirmation",
    };
    element("nl-contact-rows").innerHTML = payload.contacts.length
      ? payload.contacts
          .map(
            (c) =>
              `<tr><td><strong>${escapeHtml(c.email)}</strong><small>${escapeHtml(c.name)}</small></td><td><span class="nl-contact-status">${escapeHtml(names[c.status] || c.status)}</span></td><td>${c.send_weekday == null ? "—" : weekdays[c.send_weekday]}</td><td>${escapeHtml(c.reason || "Opted in")}</td></tr>`,
          )
          .join("")
      : '<tr><td colspan="4">No matching contacts.</td></tr>';
    element("nl-contact-page").textContent =
      `Page ${payload.page} of ${Math.max(1, Math.ceil(payload.total / 30))} · ${payload.total} contacts`;
    element("nl-contacts-prev").disabled = payload.page <= 1;
    element("nl-contacts-next").disabled = payload.page * 30 >= payload.total;
  }

  function chooseImage(target) {
    state.imageTarget = target;
    const activeQuill = target === "fb_inline" ? state.fbQuill : state.quill;
    state.imageRange = activeQuill.getSelection() || {
      index: Math.max(0, activeQuill.getLength() - 1),
      length: 0,
    };
    element("nl-image-file").value = "";
    element("nl-image-file").click();
  }

  async function uploadImage(file) {
    if (!file) return;
    if (file.size > 5 * 1024 * 1024) {
      feedback("Choose an image smaller than 5 MB.", true);
      return;
    }
    const sectionId = state.selectedId;
    const target = state.imageTarget;
    const range = state.imageRange;
    feedback("Uploading image…");
    try {
      const body = new FormData();
      body.append("image", file);
      const payload = await api("/images", { method: "POST", body });
      const section = state.document.sections.find((s) => s.id === sectionId);
      if (!section) return;
      if (target === "feature") {
        section.image_url = payload.url;
        if (state.selectedId === sectionId) renderEditor();
      } else if (target === "fb_inline") {
        if (
          state.selectedId === sectionId &&
          ["football_wov_45s", "football_sunday_league"].includes(section.type)
        ) {
          const index = Math.min(range.index, state.fbQuill.getLength() - 1);
          state.fbQuill.insertEmbed(index, "image", payload.url, "user");
          state.fbQuill.formatText(index, 1, "width", "100%", "user");
          state.fbQuill.insertText(index + 1, "\n", "user");
          state.fbQuill.setSelection(index + 2, 0, "silent");
        } else {
          section.custom_html =
            (section.custom_html || "") +
            `<p><img src="${escapeHtml(payload.url)}" alt="" width="100%"></p>`;
        }
      } else if (state.selectedId === sectionId && section.type === "rich_text") {
        const index = Math.min(range.index, state.quill.getLength() - 1);
        state.quill.insertEmbed(index, "image", payload.url, "user");
        state.quill.formatText(index, 1, "width", "100%", "user");
        state.quill.insertText(index + 1, "\n", "user");
        state.quill.setSelection(index + 2, 0, "silent");
      } else {
        section.html += `<p><img src="${escapeHtml(payload.url)}" alt="" width="100%"></p>`;
      }
      markDirty();
      feedback("Image added.");
    } catch (error) {
      feedback(error.message, true);
    }
  }

  function buildQuillInstance({
    mountId,
    placeholder,
    targetKind,
    toolsId,
    prefix,
    imageStateKey,
    onChange,
  }) {
    const quill = new Quill(element(mountId), {
      theme: "snow",
      placeholder,
      modules: {
        toolbar: {
          container: [
            [{ header: [2, 3, false] }],
            ["bold", "italic", "underline"],
            [{ list: "bullet" }, { list: "ordered" }],
            [{ align: [] }],
            ["link", "image"],
            ["clean"],
          ],
          handlers: { image: () => chooseImage(targetKind) },
        },
      },
      formats: [
        "header",
        "bold",
        "italic",
        "underline",
        "list",
        "align",
        "link",
        "image",
        "width",
        "alt",
      ],
    });
    quill.on("text-change", () => {
      if (state.loadingEditor) return;
      onChange(quill);
    });
    quill.root.addEventListener("click", (event) => {
      quill.root
        .querySelectorAll(".is-selected-image")
        .forEach((img) => img.classList.remove("is-selected-image"));
      const image = event.target.closest("img");
      state[imageStateKey] = image;
      element(toolsId).hidden = !image;
      if (!image) return;
      image.classList.add("is-selected-image");
      element(prefix + "width").value = image.getAttribute("width") || "100%";
      element(prefix + "alt").value = image.getAttribute("alt") || "";
      const index = quill.getIndex(Quill.find(image));
      element(prefix + "align").value = quill.getFormat(index, 1).align || "";
    });
    for (const type of ["paste", "drop"]) {
      quill.root.addEventListener(
        type,
        (event) => {
          const transfer = event.clipboardData || event.dataTransfer;
          const file =
            transfer &&
            Array.from(transfer.files).find((f) => f.type.startsWith("image/"));
          if (!file) return;
          event.preventDefault();
          event.stopImmediatePropagation();
          state.imageTarget = targetKind;
          state.imageRange = quill.getSelection() || {
            index: quill.getLength() - 1,
            length: 0,
          };
          uploadImage(file);
        },
        true,
      );
    }
    quill.root.addEventListener("dragover", (e) => e.preventDefault());
    const Delta = Quill.import("delta");
    quill.clipboard.addMatcher("IMG", (node, delta) =>
      node.src.startsWith("data:") ? new Delta() : delta,
    );
    return quill;
  }

  function createRichEditor() {
    state.quill = buildQuillInstance({
      mountId: "nl-rich-editor",
      placeholder: "Write your section update here…",
      targetKind: "inline",
      toolsId: "nl-inline-image-tools",
      prefix: "nl-inline-",
      imageStateKey: "inlineImage",
      onChange: (quill) => {
        const sec = selectedSection();
        if (!sec || sec.type !== "rich_text") return;
        sec.html = quill.getSemanticHTML();
        markDirty();
      },
    });
    state.fbQuill = buildQuillInstance({
      mountId: "nl-football-custom-editor",
      placeholder: "Paste match score, report, or drop photos here…",
      targetKind: "fb_inline",
      toolsId: "nl-fb-inline-image-tools",
      prefix: "nl-fb-inline-",
      imageStateKey: "fbInlineImage",
      onChange: (quill) => {
        const sec = selectedSection();
        if (
          !sec ||
          !["football_wov_45s", "football_sunday_league"].includes(sec.type)
        )
          return;
        sec.custom_html = quill.getSemanticHTML();
        markDirty();
      },
    });
  }

  function changeInlineImage(format, value, isFootball = false) {
    const image = isFootball ? state.fbInlineImage : state.inlineImage;
    const quill = isFootball ? state.fbQuill : state.quill;
    const sec = selectedSection();
    if (!image || !image.isConnected || !sec) return;
    const index = quill.getIndex(Quill.find(image));
    if (format === "align")
      quill.formatLine(index, 1, "align", value || false, "user");
    else quill.formatText(index, 1, format, value, "user");
    if (isFootball) sec.custom_html = quill.getSemanticHTML();
    else sec.html = quill.getSemanticHTML();
    markDirty();
  }

  function moveSelectedSection(delta) {
    const sec = selectedSection();
    if (!sec) return;
    const index = state.document.sections.findIndex((s) => s.id === sec.id);
    const target = index + delta;
    if (target < 0 || target >= state.document.sections.length) return;
    [state.document.sections[index], state.document.sections[target]] = [
      state.document.sections[target],
      state.document.sections[index],
    ];
    renderSections();
    renderEditor();
    markDirty();
  }

  function bindControls() {
    // Email & header fields
    const documentFields = {
      "nl-subject": "subject",
      "nl-preheader": "preheader",
      "nl-title": "title",
      "nl-intro": "intro",
      "nl-header-label": "header_label",
      "nl-closing-heading": "closing_heading",
      "nl-closing-label": "closing_label",
      "nl-closing-url": "closing_url",
    };
    for (const [id, key] of Object.entries(documentFields)) {
      element(id).addEventListener("input", (event) => {
        state.document[key] = event.target.value;
        renderOverview();
        markDirty();
      });
    }
    element("nl-insert-date").addEventListener("click", () => {
      const inp = element("nl-subject");
      if (!inp.value.includes("{date}")) {
        inp.value = (inp.value ? inp.value.trim() + " · " : "") + "{date}";
        state.document.subject = inp.value;
        markDirty();
      }
      inp.focus();
    });
    state.root.querySelectorAll('input[name="nl-layout"]').forEach((radio) => {
      radio.addEventListener("change", () => {
        state.document.layout = radio.value;
        renderOverview();
        markDirty();
      });
    });

    // Settings selection button
    element("nl-settings-select").addEventListener("click", () => {
      selectSection(SETTINGS_ID);
    });

    // Selected section fields
    element("nl-section-title").addEventListener("input", (event) => {
      const sec = selectedSection();
      if (!sec) return;
      sec.title = event.target.value;
      element("nl-section-type").textContent =
        event.target.value || sectionNames[sec.type];
      renderSections();
      markDirty();
    });
    element("nl-section-enabled").addEventListener("change", (event) => {
      const sec = selectedSection();
      if (!sec) return;
      sec.enabled = event.target.checked;
      renderSections();
      markDirty();
    });
    element("nl-section-up").addEventListener("click", () => moveSelectedSection(-1));
    element("nl-section-down").addEventListener("click", () => moveSelectedSection(1));
    element("nl-section-remove").addEventListener("click", () => {
      const sec = selectedSection();
      if (!sec || state.document.sections.length <= 1) return;
      const index = state.document.sections.findIndex((s) => s.id === sec.id);
      state.document.sections.splice(index, 1);
      state.selectedId = state.document.sections[Math.max(0, index - 1)].id;
      renderSections();
      renderEditor();
      markDirty();
    });

    const sectionFields = {
      "nl-section-limit": ["limit", Number],
      "nl-section-days": ["days", Number],
      "nl-image-alt": ["alt", String],
      "nl-image-caption": ["caption", String],
      "nl-image-width": ["width", Number],
      "nl-image-align": ["alignment", String],
    };
    for (const [id, [key, convert]] of Object.entries(sectionFields)) {
      element(id).addEventListener("input", (event) => {
        const sec = selectedSection();
        if (!sec) return;
        sec[key] = convert(event.target.value);
        markDirty();
      });
    }
    state.root.querySelectorAll("[data-days-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const sec = selectedSection();
        if (!sec) return;
        const val = Number(btn.dataset.daysPreset);
        sec.days = val;
        element("nl-section-days").value = val;
        markDirty();
      });
    });

    element("nl-section-images").addEventListener("change", (event) => {
      const sec = selectedSection();
      if (!sec) return;
      sec.images = event.target.checked;
      markDirty();
    });
    element("nl-section-show-fixtures").addEventListener("change", (event) => {
      const sec = selectedSection();
      if (!sec) return;
      sec.show_fixtures = event.target.checked;
      markDirty();
    });
    element("nl-section-include-writeup").addEventListener("change", (event) => {
      const sec = selectedSection();
      if (!sec) return;
      sec.include_writeup = event.target.checked;
      markDirty();
    });
    element("nl-section-custom-fallback").addEventListener("change", (event) => {
      const sec = selectedSection();
      if (!sec) return;
      sec.custom_only_when_empty = event.target.checked;
      markDirty();
    });
    element("nl-football-custom-clear").addEventListener("click", () => {
      const sec = selectedSection();
      if (!sec) return;
      sec.custom_html = "";
      state.loadingEditor = true;
      state.fbQuill.setContents([], "silent");
      state.loadingEditor = false;
      element("nl-fb-inline-image-tools").hidden = true;
      state.fbInlineImage = null;
      markDirty();
    });
    element("nl-fb-inline-width").addEventListener("change", (e) =>
      changeInlineImage("width", e.target.value, true),
    );
    element("nl-fb-inline-align").addEventListener("change", (e) =>
      changeInlineImage("align", e.target.value, true),
    );
    element("nl-fb-inline-alt").addEventListener("input", (e) =>
      changeInlineImage("alt", e.target.value, true),
    );
    element("nl-refresh-football").addEventListener("click", () =>
      withBusy(element("nl-refresh-football"), "Syncing…", async () => {
        const payload = await api("/football/refresh", {
          method: "POST",
          body: "{}",
        });
        feedback(payload.message);
        clearTimeout(state.fbRefreshTimer);
        state.fbRefreshTimer = setTimeout(() => {
          refreshPreview().catch(() => {});
        }, 25000);
      }),
    );

    // Schedule / audience settings
    const settingFields = {
      "nl-weekday": ["send_weekday", Number],
      "nl-send-time": ["send_time", String],
      "nl-plan": ["daily_limit", Number],
      "nl-reserve": ["daily_reserve", Number],
    };
    for (const [id, [key, convert]] of Object.entries(settingFields)) {
      element(id).addEventListener("change", (event) => {
        state.settings[key] = convert(event.target.value);
        markDirty();
        renderOverview();
      });
    }
    element("nl-enabled").addEventListener("change", (event) => {
      state.settings.enabled = event.target.checked;
      markDirty();
      renderOverview();
    });
    for (const [id, key] of [
      ["nl-batch-mode", "batch_mode"],
      ["nl-tracking-enabled", "tracking_enabled"],
    ]) {
      element(id).addEventListener("change", (event) => {
        state.settings[key] = event.target.checked;
        markDirty();
        renderOverview();
      });
    }

    // Topbar actions & popovers
    element("nl-save").addEventListener("click", saveDraft);
    const pubToggle = element("nl-publish-toggle");
    const pubPopover = element("nl-publish-popover");
    pubToggle.addEventListener("click", (e) => {
      e.stopPropagation();
      const open = pubPopover.hidden;
      pubPopover.hidden = !open;
      pubToggle.setAttribute("aria-expanded", String(open));
    });
    document.addEventListener("click", (e) => {
      if (!pubPopover.hidden && !e.target.closest(".nl-publish-wrap")) {
        pubPopover.hidden = true;
        pubToggle.setAttribute("aria-expanded", "false");
      }
      const addPal = element("nl-add-palette");
      if (addPal && !addPal.hidden && !e.target.closest(".nl-add-wrap")) {
        addPal.hidden = true;
        element("nl-add-toggle").setAttribute("aria-expanded", "false");
      }
    });

    element("nl-add-toggle").addEventListener("click", (e) => {
      e.stopPropagation();
      const pal = element("nl-add-palette");
      const open = pal.hidden;
      pal.hidden = !open;
      element("nl-add-toggle").setAttribute("aria-expanded", String(open));
    });

    // Preview controls
    element("nl-refresh-preview").addEventListener("click", refreshPreview);
    const previewPane = state.root.querySelector(".nl-preview-pane");
    const openPreviewBtn = element("nl-open-preview");
    const closePreviewBtn = element("nl-close-preview");
    const setPreviewOpen = (open) => {
      if (!previewPane) return;
      previewPane.classList.toggle("is-open", open);
      document.body.classList.toggle("nl-preview-modal-open", open);
      if (open) {
        requestAnimationFrame(() => {
          scalePreview();
        });
      }
    };
    if (openPreviewBtn) {
      openPreviewBtn.addEventListener("click", () => setPreviewOpen(true));
    }
    if (closePreviewBtn) {
      closePreviewBtn.addEventListener("click", () => setPreviewOpen(false));
    }
    if (previewPane) {
      previewPane.addEventListener("click", (ev) => {
        if (ev.target === previewPane) setPreviewOpen(false);
      });
    }
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && previewPane && previewPane.classList.contains("is-open")) {
        setPreviewOpen(false);
      }
    });
    element("nl-edition-date").addEventListener("change", schedulePreview);
    element("nl-date-today").addEventListener("click", () => {
      const now = new Date();
      const yyyy = now.getFullYear();
      const mm = String(now.getMonth() + 1).padStart(2, "0");
      const dd = String(now.getDate()).padStart(2, "0");
      element("nl-edition-date").value = `${yyyy}-${mm}-${dd}`;
      refreshPreview();
    });
    for (const device of ["desktop", "mobile"]) {
      element("nl-" + device).addEventListener("click", () => {
        for (const name of ["desktop", "mobile"]) {
          element("nl-" + name).classList.toggle("is-active", name === device);
          element("nl-" + name).setAttribute("aria-pressed", String(name === device));
        }
        element("nl-preview-surface").classList.toggle(
          "is-mobile",
          device === "mobile",
        );
        scalePreview();
      });
    }

    // Mobile edit/preview switch
    state.root.querySelectorAll("[data-nl-mobile-pane]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pane = btn.dataset.nlMobilePane;
        state.root.querySelector(".nl-builder").dataset.mobilePane = pane;
        state.root.querySelectorAll("[data-nl-mobile-pane]").forEach((b) => {
          b.classList.toggle("is-active", b === btn);
        });
        if (pane === "preview") scalePreview();
      });
    });

    // Workspace tabs
    state.root.querySelectorAll("[data-nl-tab]").forEach((button) => {
      button.addEventListener("click", () => {
        for (const name of ["compose", "schedule", "stats", "audience", "history"]) {
          element("nl-" + name).hidden = name !== button.dataset.nlTab;
        }
        state.root.querySelectorAll("[data-nl-tab]").forEach((tab) => {
          tab.classList.toggle("is-active", tab === button);
          tab.setAttribute("aria-pressed", String(tab === button));
        });
        if (button.dataset.nlTab === "compose") scalePreview();
        if (button.dataset.nlTab === "history")
          refreshHistory().catch((err) => feedback(err.message, true));
        if (button.dataset.nlTab === "stats")
          refreshStats().catch((err) => feedback(err.message, true));
        if (button.dataset.nlTab === "audience")
          refreshContacts().catch((err) => feedback(err.message, true));
      });
    });

    // Section list click + drag-and-drop reordering
    const listEl = element("nl-section-list");
    listEl.addEventListener("click", (event) => {
      const button = event.target.closest("[data-section-action]");
      if (!button) return;
      const id = button.closest("[data-section-id]").dataset.sectionId;
      const index = state.document.sections.findIndex((s) => s.id === id);
      const action = button.dataset.sectionAction;
      if (action === "select") {
        selectSection(id);
        return;
      }
      if (action === "toggle") {
        state.document.sections[index].enabled =
          !state.document.sections[index].enabled;
        renderSections();
        if (state.selectedId === id) renderEditor();
        markDirty();
      }
    });

    let dragId = null;
    listEl.addEventListener("dragstart", (event) => {
      const row = event.target.closest("[data-section-id]");
      if (!row) return;
      dragId = row.dataset.sectionId;
      row.classList.add("is-dragging");
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", dragId);
    });
    listEl.addEventListener("dragend", () => {
      dragId = null;
      listEl.querySelectorAll(".nl-section-row").forEach((r) => {
        r.classList.remove("is-dragging", "is-drop-target");
      });
    });
    listEl.addEventListener("dragover", (event) => {
      event.preventDefault();
      const row = event.target.closest("[data-section-id]");
      listEl.querySelectorAll(".is-drop-target").forEach((r) => r.classList.remove("is-drop-target"));
      if (row && row.dataset.sectionId !== dragId) row.classList.add("is-drop-target");
    });
    listEl.addEventListener("drop", (event) => {
      event.preventDefault();
      const targetRow = event.target.closest("[data-section-id]");
      if (!dragId || !targetRow || targetRow.dataset.sectionId === dragId) return;
      const from = state.document.sections.findIndex((s) => s.id === dragId);
      const to = state.document.sections.findIndex(
        (s) => s.id === targetRow.dataset.sectionId,
      );
      if (from < 0 || to < 0) return;
      const [moved] = state.document.sections.splice(from, 1);
      state.document.sections.splice(to, 0, moved);
      renderSections();
      if (state.selectedId === dragId) renderEditor();
      markDirty();
    });

    // Add section palette
    element("nl-add-palette").addEventListener("click", (event) => {
      const button = event.target.closest("[data-add-section]");
      if (!button || state.document.sections.length >= 20) return;
      const type = button.dataset.addSection;
      const section = {
        id: "section-" + crypto.randomUUID(),
        type,
        title: sectionNames[type],
        enabled: true,
      };
      if (type === "rich_text") section.html = "<p></p>";
      else if (type === "image")
        Object.assign(section, {
          image_url: "",
          alt: "",
          caption: "",
          width: 100,
          alignment: "center",
        });
      else if (type === "football_wov_45s" || type === "football_sunday_league")
        Object.assign(section, {
          days: 7,
          limit: 4,
          images: type === "football_sunday_league",
          show_fixtures: true,
          include_writeup: type === "football_sunday_league",
          custom_html: "",
          custom_only_when_empty: false,
        });
      else
        Object.assign(section, {
          days: type === "results" ? 7 : 14,
          limit: 6,
          images: true,
        });
      state.document.sections.push(section);
      element("nl-add-palette").hidden = true;
      element("nl-add-toggle").setAttribute("aria-expanded", "false");
      selectSection(section.id);
      markDirty();
      element("nl-section-title").focus();
    });

    // Images
    const uploadBtn = element("nl-upload-feature");
    uploadBtn.addEventListener("click", () => chooseImage("feature"));
    uploadBtn.addEventListener("dragover", (e) => e.preventDefault());
    uploadBtn.addEventListener("drop", (e) => {
      e.preventDefault();
      const file = Array.from(e.dataTransfer.files || []).find((f) =>
        f.type.startsWith("image/"),
      );
      if (file) {
        state.imageTarget = "feature";
        uploadImage(file);
      }
    });
    element("nl-image-file").addEventListener("change", (event) =>
      uploadImage(event.target.files[0]),
    );
    element("nl-inline-width").addEventListener("change", (e) =>
      changeInlineImage("width", e.target.value),
    );
    element("nl-inline-align").addEventListener("change", (e) =>
      changeInlineImage("align", e.target.value),
    );
    element("nl-inline-alt").addEventListener("input", (e) =>
      changeInlineImage("alt", e.target.value),
    );

    // Send & Test
    element("nl-test").addEventListener("click", () =>
      withBusy(element("nl-test"), "Sending…", async () => {
        const payload = await api("/test", {
          method: "POST",
          body: JSON.stringify({
            document: state.document,
            edition_date: element("nl-edition-date").value,
          }),
        });
        feedback(payload.message);
        await refreshHistory();
      }),
    );
    element("nl-send").addEventListener("click", async () => {
      const nextFull = state.settings.next_send_at
        ? formatUkDateTime(state.settings.next_send_at)
        : `${weekdays[state.settings.send_weekday]} at ${state.settings.send_time} UK`;
      if (
        !window.confirm(
          `Lock today’s preview and schedule it for ${nextFull} (${state.capacity.active} subscribers)?\n\n• 0 emails will send before ${nextFull}.\n• Note: locking now skips auto-pulling weekend scores at send time.`,
        )
      )
        return;
      pubPopover.hidden = true;
      state.sending = true;
      updateSendState();
      try {
        await withBusy(element("nl-send"), "Queueing…", async () => {
          const payload = await api("/send", {
            method: "POST",
            body: JSON.stringify({
              document: state.document,
              edition_date: element("nl-edition-date").value,
            }),
          });
          feedback(
            `Edition ${payload.campaign.status}. Track progress in History.`,
          );
          await refreshHistory();
        });
      } finally {
        state.sending = false;
        updateSendState();
      }
    });
    element("nl-send-now").addEventListener("click", async () => {
      const capacity = effectiveCapacity();
      const scope =
        capacity.available === null
          ? `Send this edition NOW to all ${state.capacity.active} active WOVCC subscribers?`
          : `Send this edition NOW to ${state.capacity.active} active subscribers (up to ${capacity.available} remaining under today's limit)?`;
      if (!window.confirm(scope)) return;
      pubPopover.hidden = true;
      state.sending = true;
      updateSendState();
      try {
        await withBusy(element("nl-send-now"), "Starting…", async () => {
          const payload = await api("/send", {
            method: "POST",
            body: JSON.stringify({
              document: state.document,
              edition_date: element("nl-edition-date").value,
              send_now: true,
            }),
          });
          feedback(
            `Sending now to ${payload.campaign.recipient_count} subscribers. Delivery starts within a minute.`,
          );
          await refreshHistory();
        });
      } finally {
        state.sending = false;
        updateSendState();
      }
    });

    // Stats, contacts, history
    element("nl-refresh-stats").addEventListener("click", () =>
      withBusy(element("nl-refresh-stats"), "Refreshing…", refreshStats),
    );
    element("nl-stats-edition").addEventListener("change", () =>
      refreshStats().catch((err) => feedback(err.message, true)),
    );
    element("nl-contact-status").addEventListener("change", () =>
      refreshContacts(true).catch((err) => feedback(err.message, true)),
    );
    element("nl-contact-search").addEventListener("input", () => {
      clearTimeout(state.contactTimer);
      state.contactTimer = setTimeout(
        () => refreshContacts(true).catch((err) => feedback(err.message, true)),
        350,
      );
    });
    for (const [id, step] of [
      ["nl-contacts-prev", -1],
      ["nl-contacts-next", 1],
    ]) {
      element(id).addEventListener("click", () => {
        state.contactPage = (state.contactPage || 1) + step;
        refreshContacts().catch((err) => feedback(err.message, true));
      });
    }
    element("nl-clean-contacts").addEventListener("click", () =>
      withBusy(element("nl-clean-contacts"), "Checking…", async () => {
        const payload = await api("/audience/clean", {
          method: "POST",
          body: "{}",
        });
        state.capacity = payload.capacity;
        element("nl-cleanup-result").textContent =
          `Checked ${payload.cleanup.checked} active addresses. ${payload.cleanup.newly_excluded} excluded. ${payload.cleanup.unknown_domains} unknown domains unchanged.`;
        renderOverview();
        await refreshContacts(true);
      }),
    );
    element("nl-export-contacts").addEventListener("click", () =>
      withBusy(element("nl-export-contacts"), "Exporting…", async () => {
        const response = await window.WOVCCAuth.authenticatedFetch(
          "/admin/newsletter/audience/export",
        );
        if (!response.ok) throw new Error("Contacts could not be exported.");
        const url = URL.createObjectURL(await response.blob());
        const link = document.createElement("a");
        link.href = url;
        link.download = "wovcc-newsletter-contacts.csv";
        link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      }),
    );
    element("nl-reveal-webhook").addEventListener("click", () =>
      withBusy(element("nl-reveal-webhook"), "Loading…", async () => {
        const payload = await api("/provider");
        element("nl-webhook-secret").type = "text";
        element("nl-webhook-secret").value = payload.header_value;
      }),
    );
    element("nl-save-schedule").addEventListener("click", saveDraft);
    element("nl-refresh-queue").addEventListener("click", () =>
      withBusy(element("nl-refresh-queue"), "Refreshing…", refreshHistory),
    );
    element("nl-refresh-history").addEventListener("click", () =>
      withBusy(element("nl-refresh-history"), "Refreshing…", refreshHistory),
    );
    for (const containerId of ["nl-history-list", "nl-schedule-queue"]) {
      element(containerId).addEventListener("click", (event) => {
        const button = event.target.closest("[data-campaign-action]");
        if (!button) return;
        withBusy(button, "Updating…", async () => {
          await api(
            `/campaigns/${button.dataset.campaignId}/${button.dataset.campaignAction}`,
            { method: "POST", body: "{}" },
          );
          await refreshHistory();
        });
      });
    }
  }

  async function init() {
    const root = document.getElementById("newsletter-studio");
    if (!root || (state && state.root === root && (state.ready || state.loading)))
      return;
    if (state) {
      clearTimeout(state.previewTimer);
      clearTimeout(state.fbRefreshTimer);
      clearInterval(state.historyTimer);
      if (state.previewObserver) state.previewObserver.disconnect();
    }
    state = {
      root,
      loading: true,
      ready: false,
      dirty: false,
      changeNumber: 0,
      counts: {},
      previewSequence: 0,
      loadingEditor: false,
      sending: false,
    };
    try {
      const payload = await api();
      state.settings = payload.settings;
      state.document = payload.settings.document;
      state.capacity = payload.capacity;
      state.history = payload.history;
      state.provider = payload.provider;
      state.importedContacts = payload.imported_contacts;
      state.groups = payload.groups;
      state.selectedId =
        (state.document.sections[0] && state.document.sections[0].id) ||
        SETTINGS_ID;
      state.ready = true;

      element("nl-subject").value = state.document.subject;
      element("nl-preheader").value = state.document.preheader;
      element("nl-title").value = state.document.title;
      element("nl-intro").value = state.document.intro;
      element("nl-header-label").value = state.document.header_label;
      element("nl-closing-heading").value = state.document.closing_heading;
      element("nl-closing-label").value = state.document.closing_label;
      element("nl-closing-url").value = state.document.closing_url;
      element("nl-weekday").value = state.settings.send_weekday;
      element("nl-send-time").value = state.settings.send_time;
      element("nl-enabled").checked = state.settings.enabled;
      element("nl-batch-mode").checked = state.settings.batch_mode;
      element("nl-tracking-enabled").checked = state.settings.tracking_enabled;
      element("nl-plan").value = state.settings.daily_limit;
      element("nl-reserve").value = state.settings.daily_reserve;
      element("nl-edition-date").value = payload.edition_date;
      const layoutRadio = state.root.querySelector(
        `input[name="nl-layout"][value="${state.document.layout}"]`,
      );
      if (layoutRadio) layoutRadio.checked = true;

      createRichEditor();
      bindControls();
      renderSections();
      renderEditor();
      renderOverview();
      renderHistory();

      state.previewObserver = new ResizeObserver(scalePreview);
      state.previewObserver.observe(element("nl-preview-surface"));
      scalePreview();
      element("nl-save-state").textContent = "Saved";
      root.setAttribute("aria-busy", "false");
      await refreshPreview();

      state.historyTimer = setInterval(() => {
        if (
          state.root.isConnected &&
          document.visibilityState === "visible" &&
          state.history.some(
            (ed) =>
              ["queued", "sending"].includes(ed.status) ||
              (ed.status === "waiting" &&
                (!ed.next_attempt_at ||
                  Date.parse(ed.next_attempt_at) <= Date.now())),
          )
        ) {
          refreshHistory().catch((err) =>
            console.error("Newsletter status refresh:", err),
          );
        }
      }, 15000);
    } catch (error) {
      feedback(error.message + " Reload the page to try again.", true);
      root.setAttribute("aria-busy", "false");
    } finally {
      state.loading = false;
    }
  }

  window.addEventListener("beforeunload", (event) => {
    if (state && state.root.isConnected && state.dirty) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
  window.AdminNewsletter = { init };
})();

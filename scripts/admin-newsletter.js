/* Newsletter studio. Server owns validation, audience consent and delivery state. */
(function () {
  "use strict";

  const sectionNames = {
    rich_text: "Text & images",
    image: "Featured image",
    events: "Club events",
    fixtures: "Upcoming fixtures",
    results: "Match results",
  };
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
    '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>';
  const eyeClosed =
    '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 3l18 18"/><path d="M10.6 5.1A10.6 10.6 0 0 1 12 5c6.4 0 10 7 10 7a17.6 17.6 0 0 1-3.2 4.2M6.6 6.6A17.4 17.4 0 0 0 2 12s3.6 7 10 7a9.7 9.7 0 0 0 5.4-1.6"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/></svg>';
  let state = null;

  function element(id) {
    return state.root.querySelector("#" + id);
  }
  function selectedSection() {
    return state.document.sections.find(
      (section) => section.id === state.selectedId,
    );
  }
  function escapeHtml(value) {
    return String(value == null ? "" : value).replace(
      /[&<>"']/g,
      (char) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[char],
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
    if (!response.ok || !payload.success)
      throw new Error(payload.error || "The newsletter request failed.");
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
    element("nl-save-state").textContent = "Unsaved changes";
    element("nl-save").disabled = false;
    updateSendState();
    schedulePreview();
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
    element("nl-send").disabled =
      state.dirty || !capacity.ready || state.sending;
    element("nl-test").disabled = !capacity.smtp || capacity.available === 0;
    let hint = "This edition will be queued for your active subscribers.";
    if (!capacity.smtp)
      hint = "Brevo SMTP needs configuring before you can send.";
    else if (!capacity.active)
      hint = "There are no subscribed contacts available for sending.";
    else if (!capacity.ready)
      hint = "Enable daily batching to send this edition over several days.";
    else if (
      state.settings.batch_mode &&
      capacity.available !== null &&
      capacity.active > capacity.available
    )
      hint = `Each fixed weekday group will receive one copy, keeping ${state.settings.daily_reserve} daily sends for other mail.`;
    else if (state.dirty)
      hint = "Save your changes before sending this edition.";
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
          weekday: "long",
          day: "numeric",
          month: "short",
          timeZone: "Europe/London",
        })
      : "Choose a send day";
    element("nl-next-time").textContent =
      `${weekdays[state.settings.send_weekday]} · ${state.settings.send_time} · UK time`;
    element("nl-delivery-state").textContent = state.settings.enabled
      ? "Weekly sending on"
      : "Paused";
    element("nl-delivery-detail").textContent = state.settings.enabled
      ? "Latest content, saved design"
      : "Enable in Schedule & audience";
    const notice = element("nl-capacity-notice");
    notice.hidden =
      capacity.ready && state.settings.enabled && !state.settings.daily_limit;
    if (
      state.settings.batch_mode &&
      state.settings.daily_limit &&
      capacity.active
    ) {
      const budget = Math.max(
        1,
        state.settings.daily_limit - state.settings.daily_reserve,
      );
      const days = Math.ceil(capacity.active / budget);
      notice.innerHTML = `<strong>Fixed weekday groups are ready.</strong> Up to ${budget} newsletter emails per day, with ${state.settings.daily_reserve} sends for other mail. Groups begin on ${weekdays[state.settings.send_weekday]}; each contact keeps the same weekday every week.`;
    } else if (
      capacity.available !== null &&
      capacity.active > capacity.available
    ) {
      notice.textContent =
        "Enable daily batching in Schedule & audience to send this edition within the free daily allowance.";
    } else if (!capacity.smtp) {
      notice.textContent =
        "Brevo SMTP is not configured on the server. You can still design and preview your newsletter.";
    } else if (!capacity.active) {
      notice.textContent =
        "No active subscribers are available. Review your contacts and their exclusion reasons.";
    } else {
      notice.innerHTML =
        "<strong>Your design is ready for review.</strong> Weekly sending is paused. Enable the schedule when you are ready to send.";
    }
    element("nl-budget-detail").textContent =
      capacity.available === null
        ? `${state.capacity.used_today} emails submitted by this website today. The newsletter will use your Brevo monthly allowance.`
        : `Daily newsletter cap: ${state.settings.daily_limit - state.settings.daily_reserve}. Reserved for other mail: ${state.settings.daily_reserve}. Submitted today: ${state.capacity.newsletters_today || 0} newsletters and ${state.capacity.other_emails_today || 0} other emails. Available newsletter sends: ${capacity.available}.`;
    element("nl-group-summary").textContent = (state.groups || []).length
      ? state.groups
          .map(
            (group) =>
              `${weekdays[(state.settings.send_weekday + group.group) % 7]}: ${group.contacts} contacts`,
          )
          .join(" · ")
      : "Weekly groups are assigned when the audience is saved or the first edition is queued.";
    const imported = state.settings.audience_imported_at;
    element("nl-import-status").textContent = imported
      ? `${state.importedContacts || 0} original contact records transferred on ` +
        new Date(imported).toLocaleString("en-GB", {
          timeZone: "Europe/London",
        }) +
        " (UK time)."
      : "Your contacts are stored locally by WOVCC.";
    element("nl-excluded-count").textContent =
      `${state.capacity.invalid || 0} invalid addresses · ${state.capacity.held || 0} held for review · ${state.capacity.pending || 0} awaiting confirmation.`;
    element("nl-provider-status").textContent =
      state.provider && state.provider.connected
        ? "Delivery callbacks are connected. Latest event: " +
          new Date(state.provider.last_event_at).toLocaleString("en-GB")
        : "Delivery callbacks are not connected yet. SMTP acceptance and local engagement statistics are available; final delivery and asynchronous bounces remain unknown.";
    element("nl-webhook-url").value = state.provider ? state.provider.url : "";
    updateSendState();
  }

  function renderSections() {
    element("nl-section-list").innerHTML = state.document.sections
      .map(
        (section, index) => `
      <li class="nl-section-row ${section.id === state.selectedId ? "is-selected" : ""} ${section.enabled ? "" : "is-excluded"}" data-section-id="${escapeHtml(section.id)}">
        <button type="button" class="nl-section-select" data-section-action="select" aria-pressed="${section.id === state.selectedId}">
          <span class="nl-section-number">${String(index + 1).padStart(2, "0")}</span>
          <span><strong>${escapeHtml(section.title || sectionNames[section.type])}</strong><small>${escapeHtml(sectionNames[section.type])}${section.enabled ? "" : " · hidden"}</small></span>
        </button>
        <div class="nl-section-row-actions">
          <button type="button" class="nl-icon-button nl-visibility" data-section-action="toggle" aria-pressed="${section.enabled}" aria-label="${section.enabled ? "Hide" : "Show"} section ${index + 1}" title="${section.enabled ? "Shown in email · click to hide" : "Hidden from email · click to show"}">${section.enabled ? eyeOpen : eyeClosed}</button>
          <button type="button" class="nl-icon-button" data-section-action="up" aria-label="Move section ${index + 1} up" ${index === 0 ? "disabled" : ""}>↑</button>
          <button type="button" class="nl-icon-button" data-section-action="down" aria-label="Move section ${index + 1} down" ${index === state.document.sections.length - 1 ? "disabled" : ""}>↓</button>
          <button type="button" class="nl-icon-button" data-section-action="remove" aria-label="Remove section ${index + 1}" ${state.document.sections.length === 1 ? "disabled" : ""}>×</button>
        </div>
      </li>`,
      )
      .join("");
    state.root.querySelectorAll("[data-add-section]").forEach((button) => {
      button.disabled = state.document.sections.length >= 20;
    });
  }

  function renderEditor() {
    const section = selectedSection();
    if (!section) return;
    state.inlineImage = null;
    element("nl-inline-image-tools").hidden = true;
    element("nl-section-title").value = section.title;
    element("nl-section-enabled").checked = section.enabled;
    element("nl-section-type").textContent =
      section.title || sectionNames[section.type];
    element("nl-rich-text-panel").hidden = section.type !== "rich_text";
    element("nl-image-panel").hidden = section.type !== "image";
    const automatic = ["events", "fixtures", "results"].includes(section.type);
    element("nl-automatic-panel").hidden = !automatic;
    if (section.type === "rich_text") {
      state.loadingEditor = true;
      state.quill.setContents([], "silent");
      state.quill.clipboard.dangerouslyPasteHTML(
        0,
        section.html || "",
        "silent",
      );
      state.loadingEditor = false;
    }
    if (automatic) {
      element("nl-section-limit").value = section.limit;
      element("nl-section-days").value = section.days;
      element("nl-days-label").textContent =
        section.type === "results" ? "Days to look back" : "Days ahead";
      element("nl-event-images-field").hidden = section.type !== "events";
      element("nl-section-images").checked = section.images;
      element("nl-auto-description").textContent = {
        events:
          "Includes published, scheduled events from the edition date onwards. Cancelled and postponed events are left out.",
        fixtures:
          "Includes upcoming fixtures from the same cricket data shown on the website, starting on the edition date.",
        results:
          "Includes completed match results from the days before the edition date, with scores and links to the scorecards.",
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
    const count = state.counts[section.id];
    element("nl-auto-count").textContent =
      count === undefined
        ? "Updating the preview…"
        : count === 0
          ? "No items in this date range. This section will be left out of the email."
          : `${count} item${count === 1 ? "" : "s"} in this edition. Content refreshes automatically for each weekly send.`;
  }

  function selectSection(id) {
    state.selectedId = id;
    renderSections();
    renderEditor();
  }

  function schedulePreview() {
    clearTimeout(state.previewTimer);
    element("nl-preview-status").textContent = "Updating preview…";
    state.previewTimer = setTimeout(refreshPreview, 650);
  }

  function scalePreview() {
    if (!state || !state.root.isConnected) return;
    const surface = element("nl-preview-surface");
    const frame = element("nl-preview-frame");
    // A true desktop viewport keeps desktop email media queries active even
    // when the editor's preview column is narrower than the email itself.
    const width = surface.classList.contains("is-mobile") ? 375 : 680;
    const available = Math.max(1, surface.clientWidth - 20);
    const scale = Math.min(1, available / width);
    frame.style.width = width + "px";
    frame.style.height = Math.max(400, surface.clientHeight - 20) / scale + "px";
    frame.style.transform = `scale(${scale})`;
    frame.style.marginLeft =
      Math.max(0, (available - width * scale) / 2) + "px";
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
      current.counts = preview.counts;
      renderSectionCount();
      const stale =
        preview.cricket_updated_at &&
        Date.now() -
          Date.parse(
            preview.cricket_updated_at +
              (preview.cricket_updated_at.endsWith("Z") ? "" : "Z"),
          ) >
          48 * 3600 * 1000;
      element("nl-preview-status").textContent = stale
        ? "Preview ready · cricket data is over 48 hours old"
        : "Preview up to date · edits stay here until you save";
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
        element("nl-save-state").textContent = "All changes saved";
        element("nl-edition-date").value = payload.edition_date;
        renderSections();
      }
      renderOverview();
      renderHistory();
      schedulePreview();
      feedback(
        state.settings.enabled
          ? "Design and weekly schedule saved."
          : "Draft saved. Weekly sending is paused.",
      );
    });
    element("nl-save").disabled = !state.dirty;
  }

  function renderHistory() {
    const container = element("nl-history-list");
    if (!state.history.length) {
      container.innerHTML =
        '<div class="nl-auto-note">New WOVCC editions will appear here. Historical campaign reports are available under Statistics.</div>';
      return;
    }
    container.innerHTML = state.history
      .map((edition) => {
        const active = ["queued", "sending", "waiting", "paused"].includes(
          edition.status,
        );
        return `<article class="nl-history-entry">
        <div><h4>${escapeHtml(edition.subject)}</h4><p>${escapeHtml(new Date(edition.created_at).toLocaleString("en-GB", { timeZone: "Europe/London" }))} · ${edition.sent_count} / ${edition.recipient_count} accepted by Brevo${edition.skipped_count ? " · " + edition.skipped_count + " skipped" : ""}</p></div>
        <div class="nl-history-actions"><span class="nl-status">${escapeHtml(edition.status)}</span>
          ${edition.status === "paused" ? `<button type="button" class="nl-button nl-button-outline" data-campaign-id="${edition.id}" data-campaign-action="resume">Resume remaining</button>` : ""}
          ${active ? `<button type="button" class="nl-button nl-button-outline" data-campaign-id="${edition.id}" data-campaign-action="cancel">Cancel</button>` : ""}
        </div>${edition.next_attempt_at ? `<p class="nl-history-error">Next batch: ${escapeHtml(new Date(edition.next_attempt_at).toLocaleString("en-GB", { timeZone: "Europe/London" }))} UK time</p>` : ""}${edition.stats ? `<p class="nl-hint">${edition.stats.unique_opens} estimated unique opens · ${edition.stats.unique_clicks} unique link clicks · ${edition.stats.pending} waiting</p>` : ""}${edition.error ? `<p class="nl-history-error">${escapeHtml(edition.error)}</p>` : ""}
      </article>`;
      })
      .join("");
  }

  async function refreshHistory() {
    const payload = await api();
    state.capacity = payload.capacity;
    state.history = payload.history;
    state.provider = payload.provider;
    state.importedContacts = payload.imported_contacts;
    state.groups = payload.groups;
    // Keep unsaved form values and their original revision for conflict detection.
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
        (edition) =>
          `<option value="${escapeHtml(edition.id)}">${escapeHtml(edition.date ? new Date(edition.date).toLocaleDateString("en-GB") : "")} · ${escapeHtml(edition.subject)} (${escapeHtml(edition.source)})</option>`,
      )
      .join("");
    if (payload.selected) element("nl-stats-edition").value = payload.selected;
    const metrics = payload.metrics;
    if (!metrics) {
      element("nl-stats-source").textContent =
        "Statistics appear after an edition is sent or historical reports are imported.";
      element("nl-stats-cards").innerHTML = "";
      element("nl-stats-trend").innerHTML = "";
      return;
    }
    element("nl-stats-source").textContent =
      `${metrics.source} · ${metrics.recipients} recipients · ${metrics.sent_at ? new Date(metrics.sent_at).toLocaleString("en-GB") : ""}`;
    const cards = [
      [
        "Accepted for sending",
        metrics.accepted.toLocaleString(),
        "SMTP submissions",
      ],
      [
        "Confirmed delivered",
        metrics.source === "WOVCC" &&
        !(state.provider && state.provider.connected)
          ? "—"
          : metrics.delivered.toLocaleString(),
        metrics.source === "WOVCC" &&
        !(state.provider && state.provider.connected)
          ? "Connect delivery callbacks to see this"
          : `${metrics.delivery_unknown} outcomes awaiting confirmation`,
      ],
      [
        "Estimated unique opens",
        metrics.unique_opens.toLocaleString(),
        `${metrics.open_rate}% recorded open rate`,
      ],
      [
        "Unique link clicks",
        metrics.unique_clicks.toLocaleString(),
        `${metrics.click_rate}% recorded click rate`,
      ],
      [
        "Permanent bounces",
        metrics.hard_bounces.toLocaleString(),
        "Known invalid recipients excluded",
      ],
      [
        "Waiting recipients",
        metrics.pending.toLocaleString(),
        "Assigned weekday or scheduled retry",
      ],
      [
        "Online reading time",
        durationLabel(metrics.average_online_seconds),
        `${metrics.online_sessions} measured active online visits`,
      ],
      [
        "Time inside the inbox",
        "Unavailable",
        "Email clients do not expose reading duration",
      ],
    ];
    element("nl-stats-cards").innerHTML = cards
      .map(
        ([label, value, detail]) =>
          `<div class="nl-metric-card"><span class="nl-label">${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong><small>${escapeHtml(detail)}</small></div>`,
      )
      .join("");
    element("nl-stats-trend").innerHTML = payload.recent
      .map(
        (edition) =>
          `<div class="nl-trend-row"><div><strong>${escapeHtml(edition.subject)}</strong><small>${escapeHtml(edition.source)} · ${edition.unique_opens} estimated opens · ${edition.unique_clicks} link clicks</small></div><div class="nl-trend-track"><span style="width:${Math.max(0, Math.min(100, Number(edition.open_rate)))}%"></span></div><span>${edition.open_rate}%</span></div>`,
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
            (contact) =>
              `<tr><td><strong>${escapeHtml(contact.email)}</strong><small>${escapeHtml(contact.name)}</small></td><td><span class="nl-contact-status">${escapeHtml(names[contact.status] || contact.status)}</span></td><td>${contact.send_weekday == null ? "—" : weekdays[contact.send_weekday]}</td><td>${escapeHtml(contact.reason || "Opted in to club news.")}</td></tr>`,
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
    state.imageRange = state.quill.getSelection() || {
      index: Math.max(0, state.quill.getLength() - 1),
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
    feedback("Uploading your image…");
    try {
      const body = new FormData();
      body.append("image", file);
      const payload = await api("/images", { method: "POST", body });
      const section = state.document.sections.find(
        (item) => item.id === sectionId,
      );
      if (!section) return;
      if (target === "feature") {
        section.image_url = payload.url;
        if (state.selectedId === sectionId) renderEditor();
      } else if (
        state.selectedId === sectionId &&
        section.type === "rich_text"
      ) {
        const index = Math.min(range.index, state.quill.getLength() - 1);
        state.quill.insertEmbed(index, "image", payload.url, "user");
        state.quill.formatText(index, 1, "width", "100%", "user");
        state.quill.insertText(index + 1, "\n", "user");
        state.quill.setSelection(index + 2, 0, "silent");
      } else {
        // Keep the upload if the admin selected another section while it completed.
        section.html += `<p><img src="${escapeHtml(payload.url)}" alt="" width="100%"></p>`;
      }
      markDirty();
      feedback(
        "Image added. You can set its size and alignment in the editor.",
      );
    } catch (error) {
      feedback(error.message, true);
    }
  }

  function createRichEditor() {
    state.quill = new Quill(element("nl-rich-editor"), {
      theme: "snow",
      placeholder: "Share a little news from the clubhouse…",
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
          handlers: { image: () => chooseImage("inline") },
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
    state.quill.on("text-change", () => {
      if (state.loadingEditor || selectedSection().type !== "rich_text") return;
      selectedSection().html = state.quill.getSemanticHTML();
      markDirty();
    });
    state.quill.root.addEventListener("click", (event) => {
      state.quill.root
        .querySelectorAll(".is-selected-image")
        .forEach((image) => image.classList.remove("is-selected-image"));
      const image = event.target.closest("img");
      state.inlineImage = image;
      element("nl-inline-image-tools").hidden = !image;
      if (!image) return;
      image.classList.add("is-selected-image");
      element("nl-inline-width").value = image.getAttribute("width") || "100%";
      element("nl-inline-alt").value = image.getAttribute("alt") || "";
      const index = state.quill.getIndex(Quill.find(image));
      element("nl-inline-align").value =
        state.quill.getFormat(index, 1).align || "";
    });
    for (const type of ["paste", "drop"]) {
      state.quill.root.addEventListener(
        type,
        (event) => {
          const transfer = event.clipboardData || event.dataTransfer;
          const file =
            transfer &&
            Array.from(transfer.files).find((item) =>
              item.type.startsWith("image/"),
            );
          if (!file) return;
          event.preventDefault();
          event.stopImmediatePropagation();
          state.imageTarget = "inline";
          state.imageRange = state.quill.getSelection() || {
            index: state.quill.getLength() - 1,
            length: 0,
          };
          uploadImage(file);
        },
        true,
      );
    }
    state.quill.root.addEventListener("dragover", (event) =>
      event.preventDefault(),
    );
    // Data URI images are uploaded through the handlers above, never stored in email HTML.
    const Delta = Quill.import("delta");
    state.quill.clipboard.addMatcher("IMG", (node, delta) =>
      node.src.startsWith("data:") ? new Delta() : delta,
    );
  }

  function changeInlineImage(format, value) {
    const image = state.inlineImage;
    if (!image || !image.isConnected) return;
    const index = state.quill.getIndex(Quill.find(image));
    if (format === "align")
      state.quill.formatLine(index, 1, "align", value || false, "user");
    else state.quill.formatText(index, 1, format, value, "user");
    // Quill keeps the image node when changing its formats. At an embed
    // boundary getLeaf(index) can return the preceding text node instead.
    selectedSection().html = state.quill.getSemanticHTML();
    markDirty();
  }

  function bindControls() {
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
        markDirty();
      });
    }
    state.root.querySelectorAll('input[name="nl-layout"]').forEach((radio) => {
      radio.addEventListener("change", () => {
        state.document.layout = radio.value;
        markDirty();
      });
    });
    element("nl-section-title").addEventListener("input", (event) => {
      selectedSection().title = event.target.value;
      element("nl-section-type").textContent =
        event.target.value || sectionNames[selectedSection().type];
      renderSections();
      markDirty();
    });
    element("nl-section-enabled").addEventListener("change", (event) => {
      selectedSection().enabled = event.target.checked;
      renderSections();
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
        selectedSection()[key] = convert(event.target.value);
        markDirty();
      });
    }
    element("nl-section-images").addEventListener("change", (event) => {
      selectedSection().images = event.target.checked;
      markDirty();
    });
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
    element("nl-save").addEventListener("click", saveDraft);
    element("nl-refresh-preview").addEventListener("click", refreshPreview);
    element("nl-edition-date").addEventListener("change", schedulePreview);
    for (const device of ["desktop", "mobile"]) {
      element("nl-" + device).addEventListener("click", () => {
        for (const name of ["desktop", "mobile"]) {
          element("nl-" + name).classList.toggle("is-active", name === device);
          element("nl-" + name).setAttribute(
            "aria-pressed",
            String(name === device),
          );
        }
        element("nl-preview-surface").classList.toggle(
          "is-mobile",
          device === "mobile",
        );
        scalePreview();
      });
    }
    state.root.querySelectorAll("[data-nl-tab]").forEach((button) => {
      button.addEventListener("click", () => {
        for (const name of [
          "compose",
          "schedule",
          "stats",
          "audience",
          "history",
        ])
          element("nl-" + name).hidden = name !== button.dataset.nlTab;
        state.root.querySelectorAll("[data-nl-tab]").forEach((tab) => {
          tab.classList.toggle("is-active", tab === button);
          tab.setAttribute("aria-pressed", String(tab === button));
        });
        if (button.dataset.nlTab === "history")
          refreshHistory().catch((error) => feedback(error.message, true));
        if (button.dataset.nlTab === "stats")
          refreshStats().catch((error) => feedback(error.message, true));
        if (button.dataset.nlTab === "audience")
          refreshContacts().catch((error) => feedback(error.message, true));
      });
    });
    element("nl-section-list").addEventListener("click", (event) => {
      const button = event.target.closest("[data-section-action]");
      if (!button) return;
      const id = button.closest("[data-section-id]").dataset.sectionId;
      const index = state.document.sections.findIndex(
        (section) => section.id === id,
      );
      const action = button.dataset.sectionAction;
      if (action === "select") {
        selectSection(id);
        return;
      }
      if (action === "toggle") {
        state.document.sections[index].enabled =
          !state.document.sections[index].enabled;
      } else if (action === "remove") {
        state.document.sections.splice(index, 1);
        if (state.selectedId === id)
          state.selectedId = state.document.sections[Math.max(0, index - 1)].id;
      } else {
        const target = index + (action === "up" ? -1 : 1);
        if (target < 0 || target >= state.document.sections.length) return;
        [state.document.sections[index], state.document.sections[target]] = [
          state.document.sections[target],
          state.document.sections[index],
        ];
      }
      renderSections();
      renderEditor();
      markDirty();
    });
    state.root.querySelector(".nl-add-section").addEventListener("click", (event) => {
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
      else
        Object.assign(section, {
          days: type === "results" ? 7 : 14,
          limit: 6,
          images: true,
        });
      state.document.sections.push(section);
      selectSection(section.id);
      markDirty();
      element("nl-section-title").focus();
    });
    element("nl-upload-feature").addEventListener("click", () =>
      chooseImage("feature"),
    );
    element("nl-image-file").addEventListener("change", (event) =>
      uploadImage(event.target.files[0]),
    );
    element("nl-inline-width").addEventListener("change", (event) =>
      changeInlineImage("width", event.target.value),
    );
    element("nl-inline-align").addEventListener("change", (event) =>
      changeInlineImage("align", event.target.value),
    );
    element("nl-inline-alt").addEventListener("input", (event) =>
      changeInlineImage("alt", event.target.value),
    );
    element("nl-test").addEventListener("click", () =>
      withBusy(element("nl-test"), "Sending test…", async () => {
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
      if (
        !window.confirm(
          `Queue this edition for ${state.capacity.active} WOVCC subscribers? Fixed groups will receive it on their assigned weekday, starting ${weekdays[state.settings.send_weekday]}.`,
        )
      )
        return;
      state.sending = true;
      await withBusy(element("nl-send"), "Queueing…", async () => {
        const payload = await api("/send", {
          method: "POST",
          body: JSON.stringify({
            document: state.document,
            edition_date: element("nl-edition-date").value,
          }),
        });
        feedback(
          `Edition ${payload.campaign.status}. You can follow its progress in Send history.`,
        );
        await refreshHistory();
      });
      state.sending = false;
      updateSendState();
    });
    element("nl-refresh-stats").addEventListener("click", () =>
      withBusy(element("nl-refresh-stats"), "Refreshing…", refreshStats),
    );
    element("nl-stats-edition").addEventListener("change", () =>
      refreshStats().catch((error) => feedback(error.message, true)),
    );
    element("nl-contact-status").addEventListener("change", () =>
      refreshContacts(true).catch((error) => feedback(error.message, true)),
    );
    element("nl-contact-search").addEventListener("input", () => {
      clearTimeout(state.contactTimer);
      state.contactTimer = setTimeout(
        () =>
          refreshContacts(true).catch((error) => feedback(error.message, true)),
        350,
      );
    });
    for (const [id, step] of [
      ["nl-contacts-prev", -1],
      ["nl-contacts-next", 1],
    ]) {
      element(id).addEventListener("click", () => {
        state.contactPage = (state.contactPage || 1) + step;
        refreshContacts().catch((error) => feedback(error.message, true));
      });
    }
    element("nl-clean-contacts").addEventListener("click", () =>
      withBusy(
        element("nl-clean-contacts"),
        "Checking addresses…",
        async () => {
          const payload = await api("/audience/clean", {
            method: "POST",
            body: "{}",
          });
          state.capacity = payload.capacity;
          element("nl-cleanup-result").textContent =
            `Checked ${payload.cleanup.checked} active addresses. ${payload.cleanup.newly_excluded} newly excluded. ${payload.cleanup.unknown_domains} domains could not be checked and were left unchanged.`;
          renderOverview();
          await refreshContacts(true);
        },
      ),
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
    element("nl-refresh-history").addEventListener("click", () =>
      withBusy(element("nl-refresh-history"), "Refreshing…", refreshHistory),
    );
    element("nl-history-list").addEventListener("click", (event) => {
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

  async function init() {
    const root = document.getElementById("newsletter-studio");
    if (
      !root ||
      (state && state.root === root && (state.ready || state.loading))
    )
      return;
    if (state) {
      clearTimeout(state.previewTimer);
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
      state.selectedId = state.document.sections[0].id;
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
      state.root.querySelector(
        `input[name="nl-layout"][value="${state.document.layout}"]`,
      ).checked = true;
      createRichEditor();
      bindControls();
      renderSections();
      renderEditor();
      renderOverview();
      renderHistory();
      state.previewObserver = new ResizeObserver(scalePreview);
      state.previewObserver.observe(element("nl-preview-surface"));
      scalePreview();
      element("nl-save-state").textContent = "All changes saved";
      root.setAttribute("aria-busy", "false");
      await refreshPreview();
      state.historyTimer = setInterval(() => {
        if (
          state.root.isConnected &&
          document.visibilityState === "visible" &&
          state.history.some(
            (edition) =>
              ["queued", "sending"].includes(edition.status) ||
              (edition.status === "waiting" &&
                (!edition.next_attempt_at ||
                  Date.parse(edition.next_attempt_at) <= Date.now())),
          )
        ) {
          refreshHistory().catch((error) =>
            console.error("Newsletter status refresh:", error),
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

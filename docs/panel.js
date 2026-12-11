(() => {
  const login = document.querySelector("#login");
  const app = document.querySelector("#app");
  const loginForm = document.querySelector("#login-form");
  const loginError = document.querySelector("#login-error");
  const guildSelect = document.querySelector("#guild-select");
  const channelSelect = document.querySelector("#channel-select");
  const communityChannelSelect = document.querySelector("#community-channel-select");
  const ticketList = document.querySelector("#ticket-list");
  const feed = document.querySelector("#message-feed");
  const toast = document.querySelector("#toast");
  const toastMessage = document.querySelector("#toast-message");
  const toastUndo = document.querySelector("#toast-undo");
  const archiveResults = document.querySelector("#archive-results");
  let csrf = "";
  let selectedGuild = "";
  let auditGuildChannels = [];
  let lastFeedKey = "";
  let toastTimer;
  let communityPostType = "prompt";
  let communityPromptIndex = 0;
  let ticketSearchTimer;
  let archiveSearchTimer;
  let archiveItems = [];
  let aiAvailable = false;
  let shortcutPrefixTimer;
  const communityPrompts = [
    "What is one small win from this week that you would like to share?",
    "What are you learning or exploring right now?",
    "What is a tool, tip, or resource that made your work easier lately?",
    "What kind of feedback would help you move a current idea forward?",
  ];
  const communityPostTitles = {
    prompt: "Conversation starter",
    question: "Community question",
    collaboration: "Find collaborators",
    introduction: "Introduction prompt",
    announcement: "Announcement",
  };
  const auditEventLabels = {
    message_edit: "Message edited",
    message_delete: "Message deleted",
    member_join: "Member joined",
    member_leave: "Member left",
    voice: "Voice activity",
    role_change: "Role changed",
    ban: "Ban or unban",
  };

  async function request(path, options = {}) {
    const response = await fetch(path, {
      credentials: "same-origin",
      ...options,
      headers: {
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.method === "POST" && csrf ? { "X-CSRF-Token": csrf } : {}),
        ...options.headers,
      },
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(body.error || "The request could not be completed.");
      error.status = response.status;
      throw error;
    }
    return body;
  }

  function showToast(message) {
    toastMessage.textContent = message;
    toastUndo.hidden = true;
    toast.classList.add("visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove("visible"), 3200);
  }

  function showUndoToast(message, undoId) {
    showToast(message);
    if (!undoId) return;
    toastUndo.hidden = false;
    toastUndo.dataset.undoId = undoId;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove("visible"), 8000);
  }

  function setSignedIn(value) {
    login.hidden = value;
    app.hidden = !value;
    if (!value) {
      csrf = "";
      lastFeedKey = "";
    }
  }

  function setConnection(connected, latency) {
    const element = document.querySelector("#connection");
    element.classList.toggle("online", connected);
    element.classList.toggle("offline", !connected);
    element.lastElementChild.textContent = connected ? "Connected" : "Disconnected";
    document.querySelector("#bot-status").textContent = connected ? "Online" : "Offline";
    document.querySelector("#bot-latency").textContent =
      connected && Number.isFinite(latency) ? `${latency} ms gateway latency` : "Waiting for Discord";
    const capability = document.querySelector("#cap-connection");
    capability.textContent = connected ? "Connected" : "Unavailable";
    capability.classList.toggle("good", connected);
    capability.classList.toggle("bad", !connected);
  }

  function updateSelect(select, items, selected, emptyLabel) {
    const previous = select.value;
    select.replaceChildren();
    if (!items.length) {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = emptyLabel;
      select.append(option);
      select.disabled = true;
      return;
    }
    select.disabled = false;
    for (const item of items) {
      const option = document.createElement("option");
      option.value = item.id;
      option.textContent = item.name;
      select.append(option);
    }
    const preferred = items.some((item) => item.id === previous) ? previous : selected;
    if (preferred) select.value = preferred;
  }

  function getCommunityDraft() {
    if (communityPostType === "announcement") {
      const title = document.querySelector("#community-announcement-title").value.trim();
      const message = document.querySelector("#community-announcement-message").value.trim();
      return {
        title: title || communityPostTitles.announcement,
        content: title && message ? `${title}\n\n${message}` : "",
        announcementTitle: title,
        announcementMessage: message,
      };
    }
    if (communityPostType === "prompt") {
      return {
        title: communityPostTitles.prompt,
        content: `Community conversation starter\n\n${communityPrompts[communityPromptIndex]}`,
      };
    }
    if (communityPostType === "question") {
      const question = document.querySelector("#community-question").value.trim();
      const context = document.querySelector("#community-context").value.trim();
      return {
        title: communityPostTitles.question,
        content: question
          ? `Question for the community\n\n${question}${context ? `\n\nContext\n${context}` : ""}`
          : "",
      };
    }
    if (communityPostType === "collaboration") {
      const project = document.querySelector("#community-project").value.trim();
      const lookingFor = document.querySelector("#community-looking-for").value.trim();
      const skills = document.querySelector("#community-skills").value.trim();
      return {
        title: communityPostTitles.collaboration,
        content: project && lookingFor
          ? `Looking for collaborators\n\nProject or idea\n${project}\n\nLooking for\n${lookingFor}${skills ? `\n\nSkills and topics\n${skills}` : ""}`
          : "",
      };
    }
    const introduction = document.querySelector("#community-introduction").value.trim();
    return {
      title: communityPostTitles.introduction,
      content: introduction ? `Introduction prompt\n\n${introduction}` : "",
    };
  }

  function updateCommunityPreview() {
    const draft = getCommunityDraft();
    const previewChannel = communityChannelSelect.selectedOptions[0]?.textContent;
    const announcement = communityPostType === "announcement";
    const hasContent = announcement
      ? Boolean(draft.announcementTitle && draft.announcementMessage)
      : Boolean(draft.content);
    const tooLong = announcement
      ? draft.announcementTitle.length > 200 || draft.announcementMessage.length > 3500
      : draft.content.length > 2000;
    document.querySelector("#community-prompt-text").textContent =
      communityPrompts[communityPromptIndex];
    document.querySelector("#community-preview-title").textContent = draft.title;
    document.querySelector("#community-preview-channel").textContent =
      communityChannelSelect.value && previewChannel ? `#${previewChannel}` : "Choose a channel";
    document.querySelector("#community-preview-message").textContent =
      (announcement ? draft.announcementMessage : draft.content) || "Your post preview will appear here.";
    document.querySelector("#community-character-count").textContent =
      `${draft.content.length} / ${announcement ? "3,702" : "2,000"}`;
    document.querySelector("#community-publish").disabled =
      !selectedGuild || !communityChannelSelect.value || !hasContent || tooLong;
  }

  function renderEngagement(engagement = {}) {
    const enabled = Boolean(engagement.levels_enabled);
    const levelsState = document.querySelector("#levels-enabled-state");
    levelsState.textContent = enabled ? "Leveling enabled" : "Leveling not set up";
    levelsState.classList.toggle("enabled", enabled);
    document.querySelector("#xp-member-count").textContent =
      Number(engagement.xp_members || 0).toLocaleString();
    document.querySelector("#xp-total").textContent =
      Number(engagement.total_xp || 0).toLocaleString();
    document.querySelector("#daily-checkin-count").textContent =
      Number(engagement.daily_checkins_today || 0).toLocaleString();

    const renderList = (selector, items, emptyText, getValues) => {
      const list = document.querySelector(selector);
      list.replaceChildren();
      if (!items.length) {
        const empty = document.createElement("li");
        empty.className = "engagement-empty";
        empty.textContent = emptyText;
        list.append(empty);
        return;
      }
      for (const item of items) {
        const row = document.createElement("li");
        for (const value of getValues(item)) {
          const text = document.createElement("span");
          text.textContent = value;
          row.append(text);
        }
        list.append(row);
      }
    };

    renderList("#xp-leaderboard", engagement.leaderboard || [], "No XP earned yet.", (item) => [
      item.name, `${Number(item.xp).toLocaleString()} XP`,
    ]);
    renderList("#level-rewards", engagement.level_rewards || [], "No level rewards configured.", (item) => [
      `Level ${item.level}`, item.name,
    ]);
    renderList("#self-roles", engagement.self_roles || [], "No self-assignable roles configured.", (name) => [
      name,
    ]);
  }

  function updateAuditChannel(select, selected, guildChannels) {
    const previous = select.value;
    select.replaceChildren();
    const empty = document.createElement("option");
    empty.value = "";
    empty.textContent = "Do not post to a channel";
    select.append(empty);
    for (const channel of guildChannels) {
      const option = document.createElement("option");
      option.value = channel.id;
      option.textContent = `#${channel.name}`;
      select.append(option);
    }
    const preferred = guildChannels.some((channel) => channel.id === previous)
      ? previous
      : selected;
    if (preferred && guildChannels.some((channel) => channel.id === preferred)) {
      select.value = preferred;
    }
    select.disabled = !guildChannels.length;
  }

  function renderAuditComparison(value, period, currentSelector, changeSelector) {
    const current = Number(value?.current || 0);
    const previous = Number(value?.previous || 0);
    document.querySelector(currentSelector).textContent =
      `${current.toLocaleString()} activity items`;
    const change = value?.change_percent;
    let message = `Previous ${period}: ${previous.toLocaleString()} activity items`;
    if (change !== null && change !== undefined) {
      const direction = change > 0 ? "up" : change < 0 ? "down" : "unchanged";
      message += ` · ${direction} ${Math.abs(change)}%`;
    }
    document.querySelector(changeSelector).textContent = message;
  }

  function renderAudit(state) {
    const settings = state.settings || {};
    const analytics = state.analytics || {};
    const guildChannels = auditGuildChannels;
    document.querySelectorAll("[data-log-channel]").forEach((select) => {
      const type = select.dataset.logChannel;
      updateAuditChannel(select, settings.channels?.[type] || "", guildChannels);
    });
    updateAuditChannel(
      document.querySelector("#audit-weekly-channel"),
      settings.weekly_channel_id || "",
      guildChannels,
    );
    document.querySelector("#audit-retention").value =
      String(settings.retention_days || 90);
    document.querySelector("#audit-export").href =
      `/api/logs/export?guild_id=${encodeURIComponent(selectedGuild)}`;
    document.querySelector("#audit-retention-note").textContent =
      `Logs are kept for ${settings.retention_days || 90} days. Recent events show the latest 100.`;

    renderAuditComparison(
      analytics.week_over_week, "week", "#audit-week-current", "#audit-week-change",
    );
    renderAuditComparison(
      analytics.month_over_month, "month", "#audit-month-current", "#audit-month-change",
    );

    const hours = analytics.heatmap || [];
    const maximum = Math.max(0, ...hours);
    const heatmap = document.querySelector("#audit-heatmap");
    heatmap.replaceChildren();
    for (let hour = 0; hour < 24; hour += 1) {
      const count = Number(hours[hour] || 0);
      const cell = document.createElement("div");
      cell.className = "audit-hour";
      cell.setAttribute("role", "listitem");
      cell.setAttribute(
        "aria-label",
        `${String(hour).padStart(2, "0")}:00 UTC, ${count} activity items`,
      );
      cell.title = `${String(hour).padStart(2, "0")}:00 UTC · ${count} activity items`;
      cell.style.setProperty(
        "--hour-intensity",
        maximum ? String(0.06 + (count / maximum) * 0.6) : "0.04",
      );
      const label = document.createElement("span");
      label.textContent = String(hour).padStart(2, "0");
      const total = document.createElement("span");
      total.textContent = count.toLocaleString();
      cell.append(label, total);
      heatmap.append(cell);
    }

    const inviters = document.querySelector("#audit-inviters");
    inviters.replaceChildren();
    for (const inviter of analytics.top_inviters || []) {
      const item = document.createElement("li");
      const name = document.createElement("span");
      name.textContent = inviter.name;
      const count = document.createElement("span");
      count.textContent = `${Number(inviter.invites).toLocaleString()} joins`;
      item.append(name, count);
      inviters.append(item);
    }
    if (!inviters.childElementCount) {
      const empty = document.createElement("li");
      empty.className = "engagement-empty";
      empty.textContent = "Invite tracking has no attributed joins yet.";
      inviters.append(empty);
    }

    const logList = document.querySelector("#audit-log-list");
    logList.replaceChildren();
    for (const record of state.logs || []) {
      const row = document.createElement("article");
      row.className = "audit-log-row";
      const type = document.createElement("span");
      type.className = "audit-log-type";
      type.textContent = auditEventLabels[record.event_type] || "Server event";
      const timestamp = document.createElement("time");
      timestamp.className = "audit-log-time";
      timestamp.dateTime = record.created_at;
      const date = new Date(record.created_at);
      timestamp.textContent = Number.isNaN(date.getTime())
        ? record.created_at
        : date.toLocaleString(undefined, { timeZone: "UTC", timeZoneName: "short" });
      const detail = document.createElement("p");
      detail.className = "audit-log-detail";
      detail.textContent = record.detail;
      row.append(type, timestamp, detail);
      logList.append(row);
    }
    if (!logList.childElementCount) {
      const empty = document.createElement("div");
      empty.className = "ticket-empty";
      empty.textContent = "No server events recorded yet.";
      logList.append(empty);
    }
  }

  async function refreshAudit() {
    if (app.hidden || !selectedGuild) return;
    try {
      const result = await request(
        `/api/logging?guild_id=${encodeURIComponent(selectedGuild)}`,
      );
      renderAudit(result);
    } catch (error) {
      if (error.status === 401) {
        setSignedIn(false);
      } else {
        const status = document.querySelector("#audit-settings-status");
        status.textContent = error.message;
        status.classList.add("error");
      }
    }
  }

  function selectCommunityPostType(type) {
    communityPostType = type;
    document.querySelectorAll("[data-community-type]").forEach((button) => {
      const selected = button.dataset.communityType === type;
      button.setAttribute("aria-pressed", String(selected));
    });
    document.querySelectorAll("[data-community-fields]").forEach((fields) => {
      fields.hidden = fields.dataset.communityFields !== type;
    });
    const status = document.querySelector("#community-status");
    status.textContent = "";
    status.classList.remove("error");
    updateCommunityPreview();
  }

  function setManagementOptions(select, items, placeholder, multiple = false) {
    const previous = multiple
      ? new Set(Array.from(select.selectedOptions, (option) => option.value))
      : new Set([select.value]);
    select.replaceChildren();
    if (!multiple) {
      const empty = document.createElement("option");
      empty.value = "";
      empty.textContent = placeholder;
      select.append(empty);
    }
    for (const item of items) {
      const option = document.createElement("option");
      option.value = item.id;
      option.textContent = item.name;
      select.append(option);
      if (previous.has(item.id)) option.selected = true;
    }
    select.disabled = !items.length;
  }

  function renderManagementList(selector, items, emptyText, makeRow) {
    const list = document.querySelector(selector);
    list.replaceChildren();
    if (!items.length) {
      const empty = document.createElement("li");
      empty.textContent = emptyText;
      list.append(empty);
      return;
    }
    for (const item of items) list.append(makeRow(item));
  }

  async function refreshManagement() {
    if (app.hidden || !selectedGuild) return;
    try {
      const state = await request(
        `/api/management?guild_id=${encodeURIComponent(selectedGuild)}`,
      );
      setManagementOptions(
        document.querySelector("#schedule-channel"), state.channels || [],
        "Choose a channel",
      );
      setManagementOptions(
        document.querySelector("#automation-channel"), state.channels || [],
        "Choose a channel",
      );
      setManagementOptions(
        document.querySelector("#management-role-select"), state.roles || [],
        "Choose a role",
      );
      setManagementOptions(
        document.querySelector("#management-member-select"), state.members || [],
        state.members?.length ? "" : "No cached members",
        true,
      );
      document.querySelector("#health-score").textContent = `${state.health.score}/100`;
      if (!state.members_intent_enabled && !state.members?.length) {
        document.querySelector("#bulk-role-status").textContent =
          "No members are cached. Enable Server Members Intent to load member lists.";
      } else if (state.members_limited) {
        document.querySelector("#bulk-role-status").textContent =
          "Only the first 200 cached members are shown.";
      } else {
        document.querySelector("#bulk-role-status").textContent = "";
      }
      renderManagementList(
        "#health-suggestions", (state.health.suggestions || []).map((text) => ({ text })),
        "No health suggestions.", (item) => {
          const row = document.createElement("li");
          row.textContent = item.text;
          return row;
        },
      );
      const botNameField = document.querySelector("#bot-name");
      if (document.activeElement !== botNameField) botNameField.value = state.bot_name;
      document.querySelector("#backup-download").href =
        `/api/backup?guild_id=${encodeURIComponent(selectedGuild)}`;
      const channelName = (id) => state.channels.find((item) => item.id === String(id))?.name ||
        "Unavailable channel";
      renderManagementList(
        "#scheduled-list", state.scheduled || [], "No scheduled posts.",
        (item) => {
          const row = document.createElement("li");
          const description = document.createElement("span");
          description.textContent =
            `${item.status}: ${item.action_type} ${item.title || item.content} · #${channelName(item.channel_id)} · ${new Date(item.run_at).toLocaleString()}`;
          row.append(description);
          if (item.status === "pending") {
            const cancel = document.createElement("button");
            cancel.type = "button";
            cancel.className = "ticket-action danger";
            cancel.textContent = "Cancel";
            cancel.addEventListener("click", async () => {
              if (!window.confirm(`Cancel scheduled post "${item.title || item.content}"?`)) {
                return;
              }
              try {
                await request("/api/manage/schedule/delete", {
                  method: "POST",
                  body: JSON.stringify({
                    guild_id: selectedGuild,
                    action_id: Number(item.action_id),
                    confirm: true,
                  }),
                });
                await refreshManagement();
              } catch (error) {
                showToast(error.message);
              }
            });
            row.append(cancel);
          }
          return row;
        },
      );
      renderManagementList(
        "#automation-list", state.automations || [], "No automations configured.",
        (item) => {
          const row = document.createElement("li");
          const description = document.createElement("span");
          description.textContent =
            `When a member joins, post in #${channelName(item.channel_id)}: ${item.content}`;
          const remove = document.createElement("button");
          remove.type = "button";
          remove.className = "ticket-action danger";
          remove.textContent = "Remove";
          remove.addEventListener("click", async () => {
            if (!window.confirm("Remove this member-join automation?")) return;
            try {
              await request("/api/manage/automation/delete", {
                method: "POST",
                body: JSON.stringify({
                  guild_id: selectedGuild,
                  automation_id: Number(item.automation_id),
                  confirm: true,
                }),
              });
              await refreshManagement();
            } catch (error) {
              showToast(error.message);
            }
          });
          row.append(description, remove);
          return row;
        },
      );
    } catch (error) {
      if (error.status === 401) setSignedIn(false);
    }
  }

  async function refreshState() {
    if (app.hidden) return;
    try {
      const query = selectedGuild ? `?guild_id=${encodeURIComponent(selectedGuild)}` : "";
      const state = await request(`/api/state${query}`);
      if (state.selected_guild_id && state.selected_guild_id !== selectedGuild) {
        selectedGuild = state.selected_guild_id;
      }
      updateSelect(guildSelect, state.guilds, state.selected_guild_id, "No servers available");
      updateSelect(channelSelect, state.channels, "", "No text channels available");
      auditGuildChannels = state.channels;
      updateSelect(
        communityChannelSelect, state.channels, channelSelect.value, "No text channels available",
      );
      document.querySelector("#listing-count").textContent = state.stats.active_listings;
      document.querySelector("#ticket-count").textContent = state.stats.open_tickets;
      document.querySelector("#channel-count").textContent = state.channels.length;
      setConnection(state.connected, state.latency_ms);
      const messageEnabled = state.message_content_enabled;
      const contentCapability = document.querySelector("#cap-content");
      contentCapability.textContent = messageEnabled ? "Enabled" : "Enable in bot settings";
      contentCapability.classList.toggle("good", messageEnabled);
      contentCapability.classList.toggle("bad", !messageEnabled);
      const intentNotice = document.querySelector("#intent-notice");
      intentNotice.hidden = messageEnabled;
      intentNotice.textContent =
        "Message text is not available. Enable ENABLE_MESSAGE_CONTENT_INTENT and the matching Discord Developer Portal intent to view live chat.";
      document.querySelector("#cap-members").textContent = "Not used by this panel";
      updateCommunityPreview();
      renderEngagement(state.engagement);
      refreshAudit();
      refreshManagement();
    } catch (error) {
      if (error.status === 401) {
        setSignedIn(false);
        showToast("Your session expired. Sign in again.");
      } else {
        setConnection(false, null);
      }
    }
  }

  function makeTicketButton(label, action, ticket, disabled = false, danger = false) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `ticket-action${danger ? " danger" : ""}`;
    button.textContent = label;
    button.disabled = disabled;
    button.addEventListener("click", async () => {
      const card = button.closest(".ticket-card");
      const extra = {};
      if (action === "rename") extra.name = card.querySelector("[data-ticket-name]").value;
      if (action === "add_member" || action === "remove_member") {
        extra.member_id = card.querySelector("[data-ticket-member]").value.trim();
      }
      if (action === "reply") {
        extra.content = card.querySelector("[data-ticket-reply]").value.trim();
      }
      await runTicketAction(ticket, action, extra);
    });
    return button;
  }

  async function runTicketAction(ticket, action, extra = {}) {
    const status = document.querySelector("#ticket-status-message");
    status.textContent = "";
    status.classList.remove("error");
    try {
      const result = await request("/api/tickets/action", {
        method: "POST",
        body: JSON.stringify({
          guild_id: selectedGuild,
          ticket_id: String(ticket.ticket_id),
          action,
          ...extra,
        }),
      });
      status.textContent = action === "close" ? "Ticket closed and transcript archived."
        : action === "reply" ? "Reply sent."
          : action === "claim" ? "Ticket claimed."
            : action === "release" ? "Ticket claim released."
              : "Ticket updated.";
      if (result.undo_id && action === "claim") showUndoToast(status.textContent, result.undo_id);
      else showToast(status.textContent);
      await refreshTickets();
      await refreshState();
    } catch (error) {
      status.textContent = error.message;
      status.classList.add("error");
    }
  }

  function renderTickets(tickets) {
    ticketList.replaceChildren();
    document.querySelector("#ticket-total").textContent =
      `${tickets.length} ticket${tickets.length === 1 ? "" : "s"} shown`;
    if (!tickets.length) {
      const empty = document.createElement("div");
      empty.className = "ticket-empty";
      empty.textContent = "No tickets match these filters.";
      ticketList.append(empty);
      updateTicketBulkControls();
      return;
    }
    const cannedReplies = [
      ["Thanks for the details. Our team is reviewing this and will reply soon.",
        "We’re reviewing this"],
      ["Could you share the steps to reproduce the issue and any error message?",
        "Request more details"],
      ["This ticket is marked as resolved. Reply here if anything is still unclear.",
        "Resolved"],
    ];
    for (const ticket of tickets) {
      const open = ticket.status === "open";
      const card = document.createElement("article");
      card.className = "ticket-card";

      const head = document.createElement("div");
      head.className = "ticket-card-head";
      const title = document.createElement("h3");
      if (open) {
        const select = document.createElement("input");
        select.type = "checkbox";
        select.className = "ticket-select";
        select.dataset.ticketSelect = ticket.ticket_id;
        select.setAttribute("aria-label", `Select ticket ${ticket.ticket_id}`);
        title.append(select);
      }
      const ticketNumber = document.createElement("span");
      ticketNumber.textContent = `#${ticket.ticket_id}`;
      title.append(ticketNumber, document.createTextNode(ticket.subject));
      const state = document.createElement("span");
      state.className = `ticket-state${open ? "" : " closed"}`;
      state.textContent = ticket.status;
      head.append(title, state);

      const meta = document.createElement("p");
      meta.className = "ticket-meta";
      const created = new Date(ticket.created_at);
      const createdLabel = Number.isNaN(created.getTime()) ? ticket.created_at
        : created.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
      const claimed = ticket.claimed_by_name
        || (ticket.claimed_by ? `Discord user ${ticket.claimed_by}` : "Unclaimed");
      const rating = ticket.rating ? `Rated ${ticket.rating}/5` : "Not rated";
      meta.textContent = `${ticket.category} · ${ticket.opener_name} · ${createdLabel} · ${claimed}${open ? "" : ` · ${rating}`}`;
      card.append(head, meta);

      const tools = document.createElement("div");
      tools.className = "ticket-tools";
      const renameGroup = document.createElement("div");
      const renameLabel = document.createElement("label");
      renameLabel.textContent = "Channel name";
      const nameInput = document.createElement("input");
      nameInput.type = "text";
      nameInput.maxLength = 100;
      nameInput.value = ticket.channel_name || "";
      nameInput.placeholder = "ticket-name";
      nameInput.dataset.ticketName = "";
      renameLabel.append(nameInput);
      renameGroup.append(renameLabel);

      const memberGroup = document.createElement("div");
      const memberLabel = document.createElement("label");
      memberLabel.textContent = "Discord member ID";
      const memberInput = document.createElement("input");
      memberInput.type = "text";
      memberInput.inputMode = "numeric";
      memberInput.placeholder = "Member ID";
      memberInput.dataset.ticketMember = "";
      memberLabel.append(memberInput);
      memberGroup.append(memberLabel);

      const replyGroup = document.createElement("div");
      const replyLabel = document.createElement("label");
      replyLabel.textContent = "Canned reply";
      const replySelect = document.createElement("select");
      for (const [value, label] of cannedReplies) {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = label;
        replySelect.append(option);
      }
      const replyInput = document.createElement("textarea");
      replyInput.rows = 2;
      replyInput.maxLength = 2000;
      replyInput.value = cannedReplies[0][0];
      replyInput.dataset.ticketReply = "";
      replySelect.addEventListener("change", () => { replyInput.value = replySelect.value; });
      replyLabel.append(replySelect);
      replyGroup.append(replyLabel, replyInput);
      tools.append(renameGroup, memberGroup, replyGroup);
      card.append(tools);

      const actions = document.createElement("div");
      actions.className = "ticket-action-row";
      actions.append(
        makeTicketButton(ticket.claimed_by_name || ticket.claimed_by ? "Release" : "Claim",
          ticket.claimed_by_name || ticket.claimed_by ? "release" : "claim", ticket, !open),
        makeTicketButton("Rename", "rename", ticket, !open),
        makeTicketButton("Add member", "add_member", ticket, !open),
        makeTicketButton("Remove member", "remove_member", ticket, !open),
        makeTicketButton("Send reply", "reply", ticket, !open),
        makeTicketButton("Close ticket", "close", ticket, !open, true),
      );
      const transcriptButton = document.createElement("button");
      transcriptButton.type = "button";
      transcriptButton.className = "ticket-action";
      transcriptButton.textContent = "View transcript";
      transcriptButton.addEventListener("click", async () => {
        const pre = card.querySelector(".ticket-transcript");
        const status = document.querySelector("#ticket-status-message");
        try {
          const query = new URLSearchParams({
            guild_id: selectedGuild,
            ticket_id: String(ticket.ticket_id),
          });
          const result = await request(`/api/tickets/transcript?${query}`);
          pre.textContent = result.transcript;
          pre.hidden = false;
        } catch (error) {
          status.textContent = error.message;
          status.classList.add("error");
        }
      });
      actions.append(transcriptButton);
      card.append(actions);
      const transcript = document.createElement("pre");
      transcript.className = "ticket-transcript";
      transcript.hidden = true;
      card.append(transcript);
      ticketList.append(card);
    }
    updateTicketBulkControls();
  }

  function selectedTicketIds() {
    return Array.from(ticketList.querySelectorAll("[data-ticket-select]:checked"))
      .map((checkbox) => checkbox.dataset.ticketSelect);
  }

  function updateTicketBulkControls() {
    const count = selectedTicketIds().length;
    document.querySelector("#tickets-bulk-claim").disabled = !count || count > 25;
    document.querySelector("#tickets-bulk-release").disabled = !count || count > 25;
    const selectable = ticketList.querySelectorAll("[data-ticket-select]");
    const selectAll = document.querySelector("#tickets-select-all");
    selectAll.checked = selectable.length > 0 && count === selectable.length;
    selectAll.indeterminate = count > 0 && count < selectable.length;
  }

  async function runBulkTicketAction(action) {
    const ticketIds = selectedTicketIds();
    if (!ticketIds.length || ticketIds.length > 25) return;
    const verb = action === "claim" ? "claim" : "release";
    if (!window.confirm(`${verb[0].toUpperCase()}${verb.slice(1)} ${ticketIds.length} selected tickets?`)) {
      return;
    }
    const status = document.querySelector("#ticket-status-message");
    status.textContent = "";
    status.classList.remove("error");
    try {
      const result = await request("/api/tickets/bulk-action", {
        method: "POST",
        body: JSON.stringify({ guild_id: selectedGuild, ticket_ids: ticketIds, action }),
      });
      status.textContent = `${result.updated.length} ticket${result.updated.length === 1 ? "" : "s"} ${action === "claim" ? "claimed" : "released"}${result.failed.length ? `; ${result.failed.length} could not be updated.` : "."}`;
      if (result.undo_id && action === "claim") {
        showUndoToast(status.textContent, result.undo_id);
      } else {
        showToast(status.textContent);
      }
      await refreshTickets();
    } catch (error) {
      status.textContent = error.message;
      status.classList.add("error");
    }
  }

  async function refreshTickets() {
    if (app.hidden || !selectedGuild) return;
    try {
      const query = new URLSearchParams({
        guild_id: selectedGuild,
        status: document.querySelector("#ticket-status-filter").value,
        search: document.querySelector("#ticket-search").value.trim(),
        category: document.querySelector("#ticket-category-filter").value,
      });
      const result = await request(`/api/tickets?${query}`);
      const categorySelect = document.querySelector("#ticket-category-filter");
      const selectedCategory = categorySelect.value;
      categorySelect.replaceChildren(new Option("All categories", ""));
      for (const category of result.categories) {
        categorySelect.append(new Option(category, category));
      }

      function selectedArchiveItems() {
        const selected = new Set(
          Array.from(archiveResults.querySelectorAll("[data-archive-select]:checked"))
            .map((checkbox) => checkbox.dataset.archiveSelect),
        );
        return archiveItems.filter((item) => selected.has(String(item.message_id)));
      }

      function renderArchive(items) {
        archiveItems = items;
        archiveResults.replaceChildren();
        document.querySelector("#archive-count").textContent =
          `${items.length} result${items.length === 1 ? "" : "s"} · 30-day archive`;
        if (!items.length) {
          const empty = document.createElement("div");
          empty.className = "ticket-empty";
          empty.textContent = "No archived messages or files match this search.";
          archiveResults.append(empty);
          updateArchiveControls();
          return;
        }
        for (const item of items) {
          const row = document.createElement("article");
          row.className = "archive-item";
          row.dataset.archiveId = item.message_id;
          const meta = document.createElement("div");
          meta.className = "archive-item-head";
          const checkbox = document.createElement("input");
          checkbox.type = "checkbox";
          checkbox.dataset.archiveSelect = item.message_id;
          checkbox.setAttribute("aria-label", `Select message by ${item.author_name}`);
          const author = document.createElement("strong");
          author.textContent = item.author_name;
          const channel = document.createElement("span");
          channel.textContent = `#${item.channel_name}`;
          const timestamp = document.createElement("time");
          timestamp.dateTime = item.created_at;
          const date = new Date(item.created_at);
          timestamp.textContent = Number.isNaN(date.getTime())
            ? item.created_at
            : date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
          meta.append(checkbox, author, channel, timestamp);
          row.append(meta);
          if (item.content) {
            const content = document.createElement("p");
            content.className = "archive-item-content";
            content.textContent = item.content;
            row.append(content);
          }
          const fileList = document.createElement("div");
          fileList.className = "archive-files";
          for (const file of item.attachments || []) {
            let safeUrl;
            try {
              safeUrl = new URL(file.url);
            } catch {
              continue;
            }
            if (safeUrl.protocol !== "https:" || !["cdn.discordapp.com", "media.discordapp.net"].includes(safeUrl.hostname)) {
              continue;
            }
            const link = document.createElement("a");
            link.href = safeUrl.href;
            link.target = "_blank";
            link.rel = "noreferrer";
            link.textContent = file.filename || "Open attachment";
            fileList.append(link);
          }
          if (fileList.childElementCount) row.append(fileList);
          archiveResults.append(row);
        }
        updateArchiveControls();
        if (document.querySelector("#auto-translate").checked && aiAvailable) {
          translateArchiveItems(items.slice(0, 10));
        }
      }

      function updateArchiveControls() {
        const selectedCount = selectedArchiveItems().length;
        document.querySelector("#archive-summary").disabled = !aiAvailable || !selectedCount;
        const checkboxes = archiveResults.querySelectorAll("[data-archive-select]");
        const selectAll = document.querySelector("#archive-select-all");
        selectAll.checked = checkboxes.length > 0 && selectedCount === checkboxes.length;
        selectAll.indeterminate = selectedCount > 0 && selectedCount < checkboxes.length;
      }

      async function refreshArchive() {
        if (app.hidden || !selectedGuild) return;
        const status = document.querySelector("#archive-status");
        try {
          const query = new URLSearchParams({
            guild_id: selectedGuild,
            q: document.querySelector("#archive-query").value.trim(),
          });
          const result = await request(`/api/archive?${query}`);
          aiAvailable = Boolean(result.ai_available);
          document.querySelector("#archive-ai-note").textContent = aiAvailable
            ? "AI uses the configured provider. Selected message text is sent externally only when you request a summary or draft, or enable auto-translation."
            : "AI summaries, announcement drafts, and translation are unavailable until a secure AI_API_URL, AI_API_KEY, and AI_MODEL are configured.";
          status.textContent = "";
          renderArchive(result.messages);
        } catch (error) {
          if (error.status === 401) setSignedIn(false);
          else status.textContent = error.message;
        }
      }

      async function translateArchiveItems(items) {
        const language = document.querySelector("#translate-language").value.trim();
        if (!items.length || !language) return;
        const status = document.querySelector("#archive-status");
        for (const item of items) {
          if (!item.content) continue;
          const row = archiveResults.querySelector(`[data-archive-id="${item.message_id}"]`);
          if (!row || row.querySelector(".archive-translation")) continue;
          try {
            const result = await request("/api/ai/translate", {
              method: "POST",
              body: JSON.stringify({ content: item.content, target_language: language }),
            });
            const translation = document.createElement("p");
            translation.className = "archive-translation";
            translation.textContent = result.translation;
            row.append(translation);
          } catch (error) {
            status.textContent = error.message;
            document.querySelector("#auto-translate").checked = false;
            break;
          }
        }
      }

      async function summarizeSelectedArchive() {
        const items = selectedArchiveItems();
        const content = items.map((item) =>
          `${item.author_name} in #${item.channel_name}: ${item.content}`,
        ).join("\n\n").slice(0, 8000);
        if (!content.trim()) {
          showToast("Select messages that include text to summarize.");
          return;
        }
        const button = document.querySelector("#archive-summary");
        const resultNode = document.querySelector("#archive-summary-result");
        button.disabled = true;
        resultNode.hidden = false;
        resultNode.textContent = "Preparing a summary…";
        try {
          const result = await request("/api/ai/summary", {
            method: "POST",
            body: JSON.stringify({ content }),
          });
          resultNode.textContent = result.summary;
        } catch (error) {
          resultNode.textContent = error.message;
        } finally {
          updateArchiveControls();
        }
      }
      if (result.categories.includes(selectedCategory)) categorySelect.value = selectedCategory;
      renderTickets(result.tickets);
    } catch (error) {
      if (error.status === 401) {
        setSignedIn(false);
      } else {
        document.querySelector("#ticket-total").textContent = "Unavailable";
        document.querySelector("#ticket-status-message").textContent = error.message;
        document.querySelector("#ticket-status-message").classList.add("error");
      }
    }
  }

  function renderMessages(messages) {
    const key = messages.map((message) =>
      `${message.guild_id}:${message.channel_id}:${message.author_id}:${message.created_at}:${message.content}`
    ).join("|");
    if (key === lastFeedKey) return;
    const nearBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 48;
    lastFeedKey = key;
    feed.replaceChildren();
    if (!messages.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      const mark = document.createElement("span");
      mark.className = "empty-mark";
      mark.textContent = "◌";
      const text = document.createElement("p");
      text.textContent = "Waiting for the next message";
      empty.append(mark, text);
      feed.append(empty);
      return;
    }
    const palette = ["", "alt", "warm"];
    for (const [index, message] of messages.entries()) {
      const row = document.createElement("article");
      row.className = "message-row";
      const avatar = document.createElement("span");
      avatar.className = `message-avatar ${palette[index % palette.length]}`;
      avatar.textContent = (message.author || "?").trim().slice(0, 1).toUpperCase();
      const body = document.createElement("div");
      const meta = document.createElement("div");
      meta.className = "message-meta";
      const author = document.createElement("span");
      author.className = "message-author";
      author.textContent = message.author;
      const channel = document.createElement("span");
      channel.className = "message-channel";
      channel.textContent = `#${message.channel_name}`;
      const time = document.createElement("time");
      time.className = "message-time";
      const parsed = new Date(message.created_at);
      time.textContent = Number.isNaN(parsed.getTime()) ? "" : parsed.toLocaleTimeString([], {
        hour: "numeric",
        minute: "2-digit",
      });
      meta.append(author, channel, time);
      body.append(meta);
      if (message.content) {
        const content = document.createElement("p");
        content.className = "message-content";
        content.textContent = message.content;
        body.append(content);
      }
      if (message.attachments) {
        const attachments = document.createElement("p");
        attachments.className = "attachment-note";
        attachments.textContent = `${message.attachments} attachment${message.attachments === 1 ? "" : "s"}`;
        body.append(attachments);
      }
      row.append(avatar, body);
      feed.append(row);
    }
    if (nearBottom) feed.scrollTop = feed.scrollHeight;
  }

  async function refreshMessages() {
    if (app.hidden) return;
    try {
      const query = selectedGuild ? `?guild_id=${encodeURIComponent(selectedGuild)}` : "";
      const result = await request(`/api/messages${query}`);
      renderMessages(result.messages);
    } catch (error) {
      if (error.status === 401) setSignedIn(false);
    }
  }

  async function startDashboard() {
    setSignedIn(true);
    await refreshState();
    await refreshMessages();
    await refreshArchive();
    await refreshTickets();
    await refreshAudit();
    if (!localStorage.getItem("mc_setup_complete")) {
      document.querySelector("#setup-dialog").showModal();
    }
  }

  loginForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    loginError.textContent = "";
    const password = new FormData(loginForm).get("password");
    try {
      const result = await request("/api/login", {
        method: "POST",
        body: JSON.stringify({ password }),
      });
      csrf = result.csrf;
      loginForm.reset();
      await startDashboard();
    } catch (error) {
      loginError.textContent = error.message;
    }
  });

  guildSelect.addEventListener("change", () => {
    selectedGuild = guildSelect.value;
    lastFeedKey = "";
    refreshState();
    refreshMessages();
    refreshArchive();
    refreshTickets();
    refreshAudit();
    refreshManagement();
  });

  async function submitManagementForm(form, path, body, statusSelector, successMessage) {
    const status = document.querySelector(statusSelector);
    const button = form.querySelector("button[type='submit']");
    if (button) button.disabled = true;
    status.textContent = "";
    status.classList.remove("error");
    try {
      await request(path, { method: "POST", body: JSON.stringify(body) });
      status.textContent = successMessage;
      showToast(successMessage);
      await refreshState();
      await refreshManagement();
    } catch (error) {
      status.textContent = error.message;
      status.classList.add("error");
    } finally {
      if (button) button.disabled = false;
    }
  }

  document.querySelector("#create-channel-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    submitManagementForm(
      form, "/api/manage/create_channel",
      { guild_id: selectedGuild, name: document.querySelector("#new-channel-name").value },
      "#create-channel-status", "Text channel created.",
    );
  });

  document.querySelector("#create-role-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    submitManagementForm(
      form, "/api/manage/create_role",
      { guild_id: selectedGuild, name: document.querySelector("#new-role-name").value },
      "#create-role-status", "Role created.",
    );
  });

  document.querySelector("#bulk-role-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const members = Array.from(
      document.querySelector("#management-member-select").selectedOptions,
    );
    if (!members.length || members.length > 25) {
      const status = document.querySelector("#bulk-role-status");
      status.textContent = "Select between 1 and 25 members.";
      status.classList.add("error");
      return;
    }
    const role = document.querySelector("#management-role-select");
    const action = document.querySelector("#management-role-action").value;
    const actionLabel = action === "add" ? "add" : "remove";
    const names = members.map((member) => member.textContent).join(", ");
    if (!window.confirm(`Confirm ${actionLabel} role "${role.selectedOptions[0]?.textContent}" for ${members.length} member(s): ${names}?`)) {
      return;
    }
    submitManagementForm(
      event.currentTarget, "/api/manage/member_roles",
      {
        guild_id: selectedGuild,
        role_id: role.value,
        member_ids: members.map((member) => member.value),
        action,
        confirm: true,
      },
      "#bulk-role-status", "Bulk role update completed.",
    );
  });

  document.querySelector("#identity-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    submitManagementForm(
      form, "/api/manage/identity",
      {
        guild_id: selectedGuild,
        name: document.querySelector("#bot-name").value,
        status: document.querySelector("#bot-activity").value,
      },
      "#identity-status", "Bot name and status updated.",
    );
  });

  document.querySelector("#schedule-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const runAt = document.querySelector("#schedule-time").value;
    if (!runAt) return;
    const form = event.currentTarget;
    submitManagementForm(
      form, "/api/manage/schedule",
      {
        guild_id: selectedGuild,
        action_type: document.querySelector("#schedule-type").value,
        channel_id: document.querySelector("#schedule-channel").value,
        title: document.querySelector("#schedule-title").value,
        content: document.querySelector("#schedule-content").value,
        run_at: new Date(runAt).toISOString(),
      },
      "#schedule-status", "Post scheduled.",
    );
  });

  document.querySelector("#automation-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    submitManagementForm(
      form, "/api/manage/automation",
      {
        guild_id: selectedGuild,
        trigger: document.querySelector("#automation-trigger").value,
        channel_id: document.querySelector("#automation-channel").value,
        content: document.querySelector("#automation-content").value,
      },
      "#automation-status", "Automation saved.",
    );
  });

  document.querySelector("#backup-download").addEventListener("click", (event) => {
    if (!selectedGuild) {
      event.preventDefault();
      showToast("Choose a server before creating a backup.");
    }
  });

  document.querySelector("#backup-json").addEventListener("input", (event) => {
    const preview = document.querySelector("#backup-preview");
    try {
      const backup = JSON.parse(event.currentTarget.value);
      if (
        backup.format !== "market-central-config" ||
        backup.version !== 1 ||
        backup.guild_id !== selectedGuild ||
        !backup.tables ||
        typeof backup.tables !== "object" ||
        Array.isArray(backup.tables)
      ) {
        preview.textContent = "Choose a version 1 backup for the selected server.";
        return;
      }
      const entries = Object.entries(backup.tables)
        .filter(([, rows]) => Array.isArray(rows) && rows.length)
        .map(([table, rows]) => `${table.replaceAll("_", " ")} (${rows.length})`);
      preview.textContent = entries.length
        ? `Merge ${entries.join(", ")} for server ${selectedGuild}. Unlisted settings will be kept.`
        : "This backup contains no settings to restore.";
    } catch {
      preview.textContent = "Paste a valid configuration JSON file to preview its contents.";
    }
  });

  document.querySelector("#backup-restore").addEventListener("click", async (event) => {
    const status = document.querySelector("#backup-status");
    const backup = document.querySelector("#backup-json").value;
    if (!backup.trim()) {
      status.textContent = "Paste a configuration backup first.";
      status.classList.add("error");
      return;
    }
    let parsed;
    try {
      parsed = JSON.parse(backup);
    } catch {
      status.textContent = "The configuration backup is not valid JSON.";
      status.classList.add("error");
      return;
    }
    if (
      parsed.format !== "market-central-config" ||
      parsed.version !== 1 ||
      parsed.guild_id !== selectedGuild ||
      !parsed.tables ||
      typeof parsed.tables !== "object" ||
      Array.isArray(parsed.tables)
    ) {
      status.textContent = "Choose a version 1 backup for the selected server.";
      status.classList.add("error");
      return;
    }
    const entries = Object.entries(parsed.tables)
      .filter(([, rows]) => Array.isArray(rows) && rows.length)
      .map(([table, rows]) => `${table} (${rows.length} row(s))`);
    if (!entries.length) {
      status.textContent = "This backup contains no settings to restore.";
      status.classList.add("error");
      return;
    }
    if (!window.confirm(
      `Restore ${entries.join(", ")} for server ${selectedGuild}? ` +
      "Matching settings will be merged; omitted settings and Discord server content stay unchanged.",
    )) {
      return;
    }
    const button = event.currentTarget;
    button.disabled = true;
    status.textContent = "";
    status.classList.remove("error");
    try {
      await request("/api/management/restore", {
        method: "POST",
        body: JSON.stringify({ guild_id: selectedGuild, backup, confirm: true }),
      });
      status.textContent = "Configuration restored.";
      showToast("Configuration restored.");
      await refreshState();
      await refreshManagement();
    } catch (error) {
      status.textContent = error.message;
      status.classList.add("error");
    } finally {
      button.disabled = false;
    }
  });

  document.querySelector("#audit-settings").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = document.querySelector("#audit-save");
    const status = document.querySelector("#audit-settings-status");
    button.disabled = true;
    status.textContent = "";
    status.classList.remove("error");
    const channels = {};
    document.querySelectorAll("[data-log-channel]").forEach((select) => {
      channels[select.dataset.logChannel] = select.value;
    });
    try {
      await request("/api/logging/config", {
        method: "POST",
        body: JSON.stringify({
          guild_id: selectedGuild,
          retention_days: Number(document.querySelector("#audit-retention").value),
          weekly_channel_id: document.querySelector("#audit-weekly-channel").value,
          channels,
        }),
      });
      status.textContent = "Log settings saved.";
      showToast("Log settings saved.");
      await refreshAudit();
    } catch (error) {
      status.textContent = error.message;
      status.classList.add("error");
    } finally {
      button.disabled = false;
    }
  });

  document.querySelector("#ticket-search").addEventListener("input", () => {
    clearTimeout(ticketSearchTimer);
    ticketSearchTimer = setTimeout(refreshTickets, 250);
  });
  document.querySelector("#ticket-status-filter").addEventListener("change", refreshTickets);
  document.querySelector("#ticket-category-filter").addEventListener("change", refreshTickets);
  document.querySelector("#archive-search-form").addEventListener("submit", (event) => {
    event.preventDefault();
    refreshArchive();
  });
  document.querySelector("#archive-query").addEventListener("input", () => {
    clearTimeout(archiveSearchTimer);
    archiveSearchTimer = setTimeout(refreshArchive, 300);
  });
  document.querySelector("#archive-summary").addEventListener("click", summarizeSelectedArchive);
  document.querySelector("#archive-results").addEventListener("change", updateArchiveControls);
  document.querySelector("#archive-select-all").addEventListener("change", (event) => {
    archiveResults.querySelectorAll("[data-archive-select]").forEach((checkbox) => {
      checkbox.checked = event.target.checked;
    });
    updateArchiveControls();
  });
  document.querySelector("#auto-translate").addEventListener("change", (event) => {
    if (!event.target.checked) {
      archiveResults.querySelectorAll(".archive-translation").forEach((item) => item.remove());
      return;
    }
    if (!aiAvailable) {
      showToast("Auto-translation is unavailable until an AI provider is configured.");
      event.target.checked = false;
      return;
    }
    translateArchiveItems(archiveItems.slice(0, 10));
  });
  document.querySelector("#translate-language").addEventListener("change", () => {
    if (document.querySelector("#auto-translate").checked && aiAvailable) {
      archiveResults.querySelectorAll(".archive-translation").forEach((item) => item.remove());
      translateArchiveItems(archiveItems.slice(0, 10));
    }
  });
  archiveResults.addEventListener("change", updateArchiveControls);
  document.querySelector("#tickets-select-all").addEventListener("change", (event) => {
    ticketList.querySelectorAll("[data-ticket-select]").forEach((checkbox) => {
      checkbox.checked = event.target.checked;
    });
    updateTicketBulkControls();
  });
  ticketList.addEventListener("change", updateTicketBulkControls);
  document.querySelector("#tickets-bulk-claim").addEventListener("click", () => runBulkTicketAction("claim"));
  document.querySelector("#tickets-bulk-release").addEventListener("click", () => runBulkTicketAction("release"));
  document.querySelector("#community-ai-draft").addEventListener("click", async () => {
    if (!aiAvailable) {
      showToast("AI announcement drafts are unavailable until an AI provider is configured.");
      return;
    }
    const title = document.querySelector("#community-announcement-title").value.trim();
    const brief = document.querySelector("#community-announcement-message").value.trim();
    const content = `Title: ${title || "Community update"}\n\nBrief or existing draft: ${brief || "Write a concise community announcement."}`;
    const button = document.querySelector("#community-ai-draft");
    button.disabled = true;
    try {
      const result = await request("/api/ai/draft", {
        method: "POST",
        body: JSON.stringify({ content }),
      });
      document.querySelector("#community-announcement-message").value = result.draft;
      updateCommunityPreview();
      showToast("AI draft added. Review it before publishing.");
    } catch (error) {
      showToast(error.message);
    } finally {
      button.disabled = false;
    }
  });
  document.querySelector("#toast-undo").addEventListener("click", async () => {
    const undoId = toastUndo.dataset.undoId;
    if (!undoId) return;
    toastUndo.disabled = true;
    try {
      await request("/api/undo", {
        method: "POST",
        body: JSON.stringify({ guild_id: selectedGuild, undo_id: undoId }),
      });
      showToast("Action undone.");
      await refreshTickets();
    } catch (error) {
      showToast(error.message);
    } finally {
      toastUndo.disabled = false;
    }
  });
  document.querySelector("#wizard-open").addEventListener("click", () => {
    document.querySelector("#setup-dialog").showModal();
  });
  document.querySelector("#help-open").addEventListener("click", () => {
    document.querySelector("#help-dialog").showModal();
  });
  document.querySelector("#setup-complete").addEventListener("click", () => {
    localStorage.setItem("mc_setup_complete", "true");
    document.querySelector("#setup-dialog").close();
  });
  document.addEventListener("keydown", (event) => {
    const target = event.target;
    const typing = target instanceof HTMLElement
      && (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName));
    if (typing || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === "/" && !event.shiftKey) {
      event.preventDefault();
      document.querySelector("#archive-query").focus();
    } else if (event.key === "?") {
      document.querySelector("#help-dialog").showModal();
    } else if (shortcutPrefixTimer && event.key.toLowerCase() === "h") {
      clearTimeout(shortcutPrefixTimer);
      shortcutPrefixTimer = null;
      location.hash = "#overview";
    } else if (event.key.toLowerCase() === "g") {
      clearTimeout(shortcutPrefixTimer);
      shortcutPrefixTimer = setTimeout(() => { shortcutPrefixTimer = null; }, 1000);
    }
  });

  document.querySelectorAll("[data-community-type]").forEach((button) => {
    button.addEventListener("click", () => selectCommunityPostType(button.dataset.communityType));
  });

  document.querySelector("#community-next-prompt").addEventListener("click", () => {
    communityPromptIndex = (communityPromptIndex + 1) % communityPrompts.length;
    updateCommunityPreview();
  });

  document.querySelectorAll(".community-input").forEach((input) => {
    input.addEventListener("input", () => {
      const status = document.querySelector("#community-status");
      status.textContent = "";
      status.classList.remove("error");
      updateCommunityPreview();
    });
  });

  communityChannelSelect.addEventListener("change", () => {
    const status = document.querySelector("#community-status");
    status.textContent = "";
    status.classList.remove("error");
    updateCommunityPreview();
  });

  document.querySelector("#community-publish").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const status = document.querySelector("#community-status");
    const draft = getCommunityDraft();
    const announcement = communityPostType === "announcement";
    const hasContent = announcement
      ? Boolean(draft.announcementTitle && draft.announcementMessage)
      : Boolean(draft.content);
    if (!selectedGuild || !communityChannelSelect.value || !hasContent) {
      status.textContent = "Complete the post and choose a destination channel.";
      status.classList.add("error");
      return;
    }
    const tooLong = announcement
      ? draft.announcementTitle.length > 200 || draft.announcementMessage.length > 3500
      : draft.content.length > 2000;
    if (tooLong) {
      status.textContent = announcement
        ? "Keep the title under 200 characters and the announcement under 3,500."
        : "Keep the post under 2,000 characters.";
      status.classList.add("error");
      return;
    }
    const channelId = communityChannelSelect.value;
    const channelName = communityChannelSelect.selectedOptions[0].textContent;
    const guildId = selectedGuild;
    button.disabled = true;
    status.textContent = "";
    status.classList.remove("error");
    try {
      const result = await request(announcement ? "/api/announce" : "/api/send", {
        method: "POST",
        body: JSON.stringify({
          channel_id: channelId,
          guild_id: guildId,
          ...(announcement
            ? { title: draft.announcementTitle, message: draft.announcementMessage }
            : { content: draft.content }),
        }),
      });
      status.textContent = `${announcement ? "Announcement posted" : "Published"} to #${channelName}.`;
      showUndoToast(
        announcement ? "Announcement posted." : "Community post published.",
        result.undo_id,
      );
    } catch (error) {
      status.textContent = error.message;
      status.classList.add("error");
    } finally {
      updateCommunityPreview();
    }
  });

  document.querySelector("#message-content").addEventListener("input", (event) => {
    document.querySelector("#char-count").textContent = `${event.target.value.length} / 2,000`;
  });

  document.querySelector("#send-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = document.querySelector("#send-button");
    const status = document.querySelector("#send-status");
    button.disabled = true;
    status.textContent = "";
    try {
      const result = await request("/api/send", {
        method: "POST",
        body: JSON.stringify({
          channel_id: channelSelect.value,
          guild_id: selectedGuild,
          content: document.querySelector("#message-content").value,
        }),
      });
      document.querySelector("#message-content").value = "";
      document.querySelector("#char-count").textContent = "0 / 2,000";
      status.textContent = "Message sent.";
      status.classList.remove("error");
      showUndoToast("Message sent to Discord.", result.undo_id);
    } catch (error) {
      status.textContent = error.message;
      status.classList.add("error");
    } finally {
      button.disabled = false;
    }
  });

  document.querySelector("#logout").addEventListener("click", async () => {
    try {
      await request("/api/logout", { method: "POST", body: "{}" });
    } catch {
      // The session may already have expired.
    }
    setSignedIn(false);
  });

  request("/api/session").then((result) => {
    if (result.authenticated) {
      csrf = result.csrf;
      startDashboard();
    }
  }).catch(() => {});

  document.querySelectorAll(".nav-link").forEach((link) => {
    link.addEventListener("click", () => {
      document.querySelectorAll(".nav-link").forEach((item) => {
        item.classList.remove("active");
        item.removeAttribute("aria-current");
      });
      link.classList.add("active");
      link.setAttribute("aria-current", "page");
    });
  });

  document.querySelector("#community-prompt-text").textContent =
    communityPrompts[communityPromptIndex];
  selectCommunityPostType("prompt");
  setInterval(refreshState, 12000);
  setInterval(refreshMessages, 2500);
  setInterval(refreshTickets, 15000);
  setInterval(refreshAudit, 30000);
})();

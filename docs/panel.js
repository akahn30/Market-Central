(() => {
  const login = document.querySelector("#login");
  const app = document.querySelector("#app");
  const loginForm = document.querySelector("#login-form");
  const loginError = document.querySelector("#login-error");
  const guildSelect = document.querySelector("#guild-select");
  const channelSelect = document.querySelector("#channel-select");
  const communityChannelSelect = document.querySelector("#community-channel-select");
  const feed = document.querySelector("#message-feed");
  const toast = document.querySelector("#toast");
  let csrf = "";
  let selectedGuild = "";
  let lastFeedKey = "";
  let toastTimer;
  let communityPostType = "prompt";
  let communityPromptIndex = 0;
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
    toast.textContent = message;
    toast.classList.add("visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove("visible"), 3200);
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
    } catch (error) {
      if (error.status === 401) {
        setSignedIn(false);
        showToast("Your session expired. Sign in again.");
      } else {
        setConnection(false, null);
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
      await request(announcement ? "/api/announce" : "/api/send", {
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
      showToast(announcement ? "Announcement posted." : "Community post published.");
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
      await request("/api/send", {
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
      showToast("Message sent to Discord.");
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
})();

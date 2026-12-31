function moduleDefaults(id) {
  try { return JSON.parse(localStorage.getItem("overstats.defaults." + id)) || {}; }
  catch { return {}; }
}

(function () {
  "use strict";

  const bootstrap = window.__OVERSTATS_UI_BOOTSTRAP__ || {};
  const modules = Array.isArray(bootstrap.modules) ? bootstrap.modules : [];
  const moduleMap = new Map(modules.map((item) => [item.id, item]));

  const MATCH_DETAIL_MODULE_ID = "dashen-match-detail";
  const SAMEPLAY_DETAIL_MODULE_ID = "dashen-sameplay-detail";
  const OW_GUESS_MODULE_ID = "ow-guess";
  const REPLY_BUNDLE_MODULE_IDS = new Set([
    MATCH_DETAIL_MODULE_ID,
    SAMEPLAY_DETAIL_MODULE_ID,
    OW_GUESS_MODULE_ID,
    "patch-notes",
  ]);

  const state = {
    activeModuleId: bootstrap.default_module_id || (modules[0] && modules[0].id) || "",
    mode: "json",
    rawDirty: false,
    imageObjectUrl: "",
    replyObjectUrls: [],
  };

  const elements = {
    moduleNav: document.getElementById("moduleNav"),
    moduleTitle: document.getElementById("moduleTitle"),
    moduleDescription: document.getElementById("moduleDescription"),
    activeEndpoint: document.getElementById("activeEndpoint"),
    modeSelect: document.getElementById("modeSelect"),
    targetTypeField: document.getElementById("targetTypeField"),
    targetValueField: document.getElementById("targetValueField"),
    targetTypeSelect: document.getElementById("targetTypeSelect"),
    targetValueInput: document.getElementById("targetValueInput"),
    dynamicFields: document.getElementById("dynamicFields"),
    payloadEditor: document.getElementById("payloadEditor"),
    requestForm: document.getElementById("requestForm"),
    submitButton: document.getElementById("submitButton"),
    resetJsonButton: document.getElementById("resetJsonButton"),
    requestStatus: document.getElementById("requestStatus"),
    responseMeta: document.getElementById("responseMeta"),
    jsonPreview: document.getElementById("jsonPreview"),
    imagePreview: document.getElementById("imagePreview"),
    patchNavigation: document.getElementById("patchNavigation"),
    imagePlaceholder: document.getElementById("imagePlaceholder"),
    replyPreview: document.getElementById("replyPreview"),
    replyPlaceholder: document.getElementById("replyPlaceholder"),
    replyMeta: document.getElementById("replyMeta"),
  };

  function getActiveModule() {
    return moduleMap.get(state.activeModuleId) || modules[0] || null;
  }

  function isReplyBundleModule(module) {
    return Boolean(module && REPLY_BUNDLE_MODULE_IDS.has(module.id));
  }

  function getEffectiveEndpoint(module) {
    if (!module) {
      return "";
    }
    if (module.id === "patch-notes") return "/api/v2/patch-notes/replies";
    if (isReplyBundleModule(module)) {
      return module.json_endpoint;
    }
    if (state.mode === "image" && module.image_endpoint) {
      return module.image_endpoint;
    }
    return module.json_endpoint;
  }

  function formatJson(value) {
    return JSON.stringify(value, null, 2);
  }

  function setStatus(message) {
    elements.requestStatus.textContent = message;
  }

  function setResponseMeta(message) {
    elements.responseMeta.textContent = message;
  }

  function setReplyMeta(message) {
    elements.replyMeta.textContent = message;
  }

  function revokeUrl(url) {
    if (!url) {
      return;
    }
    try {
      URL.revokeObjectURL(url);
    } catch (_error) {
      // Ignore invalid blob URLs.
    }
  }

  function clearImagePreview() {
    revokeUrl(state.imageObjectUrl);
    state.imageObjectUrl = "";
    elements.imagePreview.src = "";
    elements.imagePreview.classList.add("hidden");
    elements.imagePlaceholder.classList.remove("hidden");
  }

  function clearReplyPreview() {
    state.replyObjectUrls.forEach(revokeUrl);
    state.replyObjectUrls = [];
    elements.replyPreview.innerHTML = "";
    elements.replyPreview.classList.add("hidden");
    elements.replyPlaceholder.classList.remove("hidden");
    setReplyMeta("Available for OW guess and other reply bundle modules");
  }

  function showImagePreview(blob) {
    clearImagePreview();
    state.imageObjectUrl = URL.createObjectURL(blob);
    elements.imagePreview.src = state.imageObjectUrl;
    elements.imagePreview.classList.remove("hidden");
    elements.imagePlaceholder.classList.add("hidden");
  }

  function sanitizePreviewData(value, key) {
    if (Array.isArray(value)) {
      return value.map((item) => sanitizePreviewData(item, ""));
    }
    if (value && typeof value === "object") {
      const output = {};
      Object.keys(value).forEach((childKey) => {
        output[childKey] = sanitizePreviewData(value[childKey], childKey);
      });
      return output;
    }
    if (typeof value === "string" && key === "base64") {
      return "[base64 image omitted: " + value.length + " chars]";
    }
    return value;
  }

  function base64ToBlob(base64Text, mediaType) {
    const binary = window.atob(String(base64Text || ""));
    const bytes = new Uint8Array(binary.length);
    for (let index = 0; index < binary.length; index += 1) {
      bytes[index] = binary.charCodeAt(index);
    }
    return new Blob([bytes], {
      type: mediaType || "application/octet-stream",
    });
  }

  function extractFirstImageReply(replies) {
    if (!Array.isArray(replies)) {
      return null;
    }
    return replies.find((reply) => reply && reply.type === "image" && reply.base64) || null;
  }

  function showReplyImagePreview(reply) {
    if (!reply || reply.type !== "image") {
      clearImagePreview();
      return;
    }
    try {
      const blob = base64ToBlob(reply.base64, reply.media_type);
      showImagePreview(blob);
    } catch (_error) {
      clearImagePreview();
    }
  }

  function getReplyTitle(reply, module, imageIndex, imageTotal, textIndex, audioIndex) {
    if (!reply || typeof reply !== "object") {
      return "Reply";
    }
    const isOWGuessModule = Boolean(module && module.id === OW_GUESS_MODULE_ID);
    if (reply.type === "image") {
      if (isOWGuessModule) {
        return imageIndex === 0 ? "Question Image" : "Extra Image " + (imageIndex + 1);
      }
      if (imageIndex === 0) {
        return "Main Panel";
      }
      if (imageTotal >= 3 && imageIndex === 1) {
        return "Detailed Info";
      }
      if (imageTotal >= 3 && imageIndex === 2) {
        return "AI Summary";
      }
      if (imageTotal === 2 && imageIndex === 1) {
        return "Detailed Info";
      }
      return "Extra Image " + (imageIndex + 1);
    }
    if (reply.type === "text") {
      if (isOWGuessModule) {
        return textIndex === 0 ? "Question Prompt" : "Extra Prompt " + (textIndex + 1);
      }
      return textIndex === 0 ? "Text Note" : "Extra Note " + (textIndex + 1);
    }
    if (reply.type === "audio") {
      if (isOWGuessModule) {
        return audioIndex === 0 ? "Question Audio" : "Extra Audio " + (audioIndex + 1);
      }
      return audioIndex === 0 ? "Audio Reply" : "Extra Audio " + (audioIndex + 1);
    }
    if (reply.type === "meta") {
      return "Context";
    }
    return "Reply";
  }

  function renderReplyPreview(replies) {
    clearReplyPreview();
    if (!Array.isArray(replies) || !replies.length) {
      return;
    }

    const activeModule = getActiveModule();
    const displayReplies = replies.filter(
      (reply) => reply && (reply.type === "image" || reply.type === "text" || reply.type === "audio")
    );
    const imageReplies = displayReplies.filter((reply) => reply.type === "image");
    if (!displayReplies.length) {
      setReplyMeta("Replies were returned, but nothing displayable was found.");
      return;
    }

    let imageIndex = 0;
    let textIndex = 0;
    let audioIndex = 0;

    displayReplies.forEach((reply) => {
      const card = document.createElement("article");
      card.className = "reply-item";

      const head = document.createElement("div");
      head.className = "reply-item-head";

      const title = document.createElement("strong");
      title.className = "reply-item-title";
      title.textContent = getReplyTitle(reply, activeModule, imageIndex, imageReplies.length, textIndex, audioIndex);
      head.appendChild(title);

      const badge = document.createElement("span");
      badge.className = "reply-item-badge";
      if (reply.type === "image") {
        badge.textContent = reply.media_type || "image";
      } else if (reply.type === "audio") {
        badge.textContent = reply.media_type || "audio";
      } else {
        badge.textContent = "text";
      }
      head.appendChild(badge);

      card.appendChild(head);

      if (reply.type === "image") {
        try {
          const blob = base64ToBlob(reply.base64, reply.media_type);
          const imageUrl = URL.createObjectURL(blob);
          state.replyObjectUrls.push(imageUrl);

          const image = document.createElement("img");
          image.className = "reply-image";
          image.src = imageUrl;
          image.alt = title.textContent;
          card.appendChild(image);
        } catch (error) {
          const failure = document.createElement("pre");
          failure.className = "reply-text";
          failure.textContent = "Failed to decode image reply: " + String(error && error.message ? error.message : error);
          card.appendChild(failure);
        }
        imageIndex += 1;
      } else if (reply.type === "text") {
        const text = document.createElement("pre");
        text.className = "reply-text";
        text.textContent = String(reply.data || "");
        card.appendChild(text);
        textIndex += 1;
      } else if (reply.type === "audio") {
        try {
          const blob = base64ToBlob(reply.base64, reply.media_type);
          const audioUrl = URL.createObjectURL(blob);
          state.replyObjectUrls.push(audioUrl);

          const audio = document.createElement("audio");
          audio.className = "reply-audio";
          audio.controls = true;
          audio.preload = "metadata";
          audio.src = audioUrl;
          card.appendChild(audio);
        } catch (error) {
          const failure = document.createElement("pre");
          failure.className = "reply-text";
          failure.textContent = "Failed to decode audio reply: " + String(error && error.message ? error.message : error);
          card.appendChild(failure);
        }
        audioIndex += 1;
      }

      elements.replyPreview.appendChild(card);
    });

    elements.replyPreview.classList.remove("hidden");
    elements.replyPlaceholder.classList.add("hidden");
    setReplyMeta("Expanded " + displayReplies.length + " replies");
  }

  function renderModuleNav() {
    if (elements.moduleNav.childElementCount) {
      Array.from(elements.moduleNav.children).forEach((button, index) => {
        const active = modules[index].id === state.activeModuleId;
        button.classList.toggle("is-active", active);
        button.setAttribute("aria-pressed", String(active));
      });
      return;
    }
    modules.forEach((item) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "module-button" + (item.id === state.activeModuleId ? " is-active" : "");
      button.textContent = item.title;
      button.setAttribute("aria-pressed", String(item.id === state.activeModuleId));
      button.addEventListener("click", function () {
        if (state.activeModuleId === item.id) {
          return;
        }
        state.activeModuleId = item.id;
        state.rawDirty = false;
        clearImagePreview();
        clearReplyPreview();
        render();
      });
      elements.moduleNav.appendChild(button);
    });
  }

  function renderDynamicFields() {
    const activeModule = getActiveModule();
    elements.dynamicFields.innerHTML = "";
    if (!activeModule) {
      return;
    }

    const saved = moduleDefaults(activeModule.id);
    activeModule.fields.forEach((original) => {
      const field = {...original, default:saved[original.id] ?? original.default};
      const label = document.createElement("label");
      label.className = "field";

      const title = document.createElement("span");
      title.textContent = field.label;
      label.appendChild(title);

      let control;
      if (field.control_type === "checkbox") {
        control = document.createElement("input");
        control.type = "checkbox";
        control.checked = Boolean(field.default);
      } else if (field.control_type === "textarea") {
        control = document.createElement("textarea");
        control.rows = 5;
        control.maxLength = 32768;
        control.placeholder = field.placeholder || "";
        control.value = String(field.default || "");
      } else if (field.control_type === "select") {
        control = document.createElement("select");
        field.options.forEach((option) => {
          const optionNode = document.createElement("option");
          optionNode.value = option.value;
          optionNode.textContent = option.label;
          if (option.value === field.default) {
            optionNode.selected = true;
          }
          control.appendChild(optionNode);
        });
      } else {
        control = document.createElement("input");
        control.type = field.control_type === "number" ? "number" : (field.control_type === "password" ? "password" : "text");
        if (field.control_type === "password") control.autocomplete = "off";
        control.placeholder = field.placeholder || "";
        control.value = field.default === null || field.default === undefined ? "" : String(field.default);
      }

      control.dataset.fieldId = field.id;
      control.dataset.payloadKey = field.payload_key;
      control.addEventListener("input", onBaseFieldChanged);
      control.addEventListener("change", onBaseFieldChanged);
      label.appendChild(control);

      if (field.help_text) {
        const hint = document.createElement("small");
        hint.textContent = field.help_text;
        label.appendChild(hint);
      }

      elements.dynamicFields.appendChild(label);
    });
  }

  function updateTargetVisibility() {
    const activeModule = getActiveModule();
    const visible = Boolean(activeModule && activeModule.requires_target);
    elements.targetTypeField.classList.toggle("hidden", !visible);
    elements.targetValueField.classList.toggle("hidden", !visible);
  }

  function updateModuleHeader() {
    const activeModule = getActiveModule();
    if (!activeModule) {
      elements.moduleTitle.textContent = "Module Not Found";
      elements.moduleDescription.textContent = "";
      elements.activeEndpoint.textContent = "";
      return;
    }
    elements.moduleTitle.textContent = activeModule.title;
    elements.moduleDescription.textContent = activeModule.description;
    elements.activeEndpoint.textContent = getEffectiveEndpoint(activeModule);
  }

  function collectDynamicPayload(includeSensitive = true) {
    const payload = {};
    const controls = elements.dynamicFields.querySelectorAll("[data-field-id]");
    controls.forEach((control) => {
      const payloadKey = control.dataset.payloadKey;
      if (!payloadKey) {
        return;
      }
      if (!includeSensitive && control.type === "password") {
        return;
      }
      if (control.type === "checkbox") {
        payload[payloadKey] = Boolean(control.checked);
        return;
      }
      const rawValue = String(control.value || "").trim();
      if (!rawValue) {
        return;
      }
      payload[payloadKey] = rawValue;
    });
    return payload;
  }

  function normalizeTargetValue(value) {
    return String(value || "").replace(/＃/g, "#").trim();
  }

  function buildBasePayload(includeSensitive = true) {
    const activeModule = getActiveModule();
    const payload = collectDynamicPayload(includeSensitive);
    if (activeModule && activeModule.requires_target) {
      const targetKey = elements.targetTypeSelect.value || activeModule.default_target_key || "bnet_id";
      const targetValue = normalizeTargetValue(elements.targetValueInput.value);
      if (targetValue) {
        payload[targetKey] = targetValue;
      }
    }
    return payload;
  }

  function syncRawPayload(force) {
    if (state.rawDirty && !force) {
      return;
    }
    // Keep credentials only in their password controls. Omit them instead of inserting
    // a masked placeholder, which the editable JSON overlay could send as a credential.
    elements.payloadEditor.value = formatJson(buildBasePayload(false));
    state.rawDirty = false;
  }

  function onBaseFieldChanged() {
    updateModuleHeader();
    syncRawPayload(false);
  }

  function renderPatchNavigation(reader) {
    const nav = elements.patchNavigation;
    nav.replaceChildren();
    nav.classList.toggle("hidden", !reader);
    if (!reader) return;
    const navigate = (request) => {
      if (!request || elements.submitButton.disabled) return;
      const payload = Object.assign({section: "", hero: "", page: 1}, request);
      elements.dynamicFields.querySelectorAll("[data-payload-key]").forEach((control) => {
        if (Object.prototype.hasOwnProperty.call(payload, control.dataset.payloadKey)) {
          control.value = payload[control.dataset.payloadKey];
        }
      });
      elements.payloadEditor.value = formatJson(payload);
      state.rawDirty = true;
      sendRequest({preventDefault() {}});
    };
    const status = document.createElement("span");
    status.textContent = (reader.view === "overview" ? "总览" : "正文") + " · " + reader.page + " / " + reader.page_count;
    nav.appendChild(status);
    [["总览", reader.overview_request], ["完整正文", reader.detail_request],
      ["上一页", reader.previous_request], ["下一页", reader.next_request]].forEach(([title, request]) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = title;
      button.disabled = !request;
      button.addEventListener("click", () => navigate(request));
      nav.appendChild(button);
    });
    const select = document.createElement("select");
    const placeholder = document.createElement("option");
    placeholder.textContent = "跳转章节";
    placeholder.value = "";
    select.appendChild(placeholder);
    (reader.sections || []).forEach((section, index) => {
      const option = document.createElement("option");
      option.value = String(index);
      option.textContent = section.id + " · " + section.title;
      select.appendChild(option);
    });
    select.addEventListener("change", () => {
      if (select.value !== "") navigate(reader.sections[Number(select.value)].request);
    });
    nav.appendChild(select);
  }

  document.addEventListener("module-defaults", event => {
    if (event.detail === state.activeModuleId && !state.rawDirty) render();
  });

  function render() {
    const current = getActiveModule();
    if (current) {
      const defaults = moduleDefaults(current.id);
      elements.modeSelect.value = state.mode = defaults._response || "json";
      elements.targetTypeSelect.value = defaults._target || current.default_target_key || "bnet_id";
    }
    renderPatchNavigation(null);
    renderModuleNav();
    renderDynamicFields();
    updateTargetVisibility();
    updateModuleHeader();
    syncRawPayload(true);
  }

  async function sendRequest(event) {
    event.preventDefault();
    if (elements.submitButton.disabled) return;
    const activeModule = getActiveModule();
    if (!activeModule) {
      setStatus("No module available");
      return;
    }

    const basePayload = buildBasePayload();
    let overlayPayload = {};
    const rawText = String(elements.payloadEditor.value || "").trim();
    if (rawText) {
      try {
        overlayPayload = JSON.parse(rawText);
      } catch (error) {
        setStatus("Raw JSON parse failed");
        elements.jsonPreview.textContent = formatJson({
          ok: false,
          error: "invalid_local_json",
          message: String(error && error.message ? error.message : error),
        });
        clearImagePreview();
        clearReplyPreview();
        return;
      }
    }

    const payload = Object.assign({}, basePayload, overlayPayload);
    const endpoint = getEffectiveEndpoint(activeModule);

    setStatus("Request in progress...");
    setResponseMeta("Requesting " + endpoint);
    elements.submitButton.disabled = true;
    renderPatchNavigation(null);

    try {
      const response = await fetch(endpoint, {
        method: "POST",
        headers: {
          "Content-Type": "application/json; charset=utf-8",
        },
        body: JSON.stringify(payload),
      });
      const contentType = String(response.headers.get("Content-Type") || "").toLowerCase();
      setResponseMeta(response.status + " | " + contentType);

      if (contentType.startsWith("image/")) {
        const blob = await response.blob();
        showImagePreview(blob);
        clearReplyPreview();
        if (response.ok) {
          setStatus("Image request succeeded");
        } else {
          setStatus("Image response returned an error status");
        }
        return;
      }

      const textBody = await response.text();
      let parsedBody = null;
      try {
        parsedBody = textBody ? JSON.parse(textBody) : null;
      } catch (_error) {
        parsedBody = {
          raw_text: textBody,
        };
      }

      elements.jsonPreview.textContent = formatJson(sanitizePreviewData(parsedBody, ""));
      if (activeModule.id === "patch-notes" && response.ok) renderPatchNavigation(parsedBody.reader);

      if (parsedBody && Array.isArray(parsedBody.replies)) {
        renderReplyPreview(parsedBody.replies);
        if (state.mode === "image" && isReplyBundleModule(activeModule)) {
          showReplyImagePreview(extractFirstImageReply(parsedBody.replies));
        } else {
          clearImagePreview();
        }
      } else {
        clearReplyPreview();
        clearImagePreview();
      }

      if (response.ok) {
        if (isReplyBundleModule(activeModule)) {
          setStatus("Reply bundle loaded");
        } else {
          setStatus("JSON request succeeded");
        }
      } else {
        setStatus("Request failed, error JSON shown");
      }
    } catch (error) {
      clearImagePreview();
      clearReplyPreview();
      elements.jsonPreview.textContent = formatJson({
        ok: false,
        error: "network_error",
        message: String(error && error.message ? error.message : error),
      });
      setResponseMeta("Network error");
      setStatus("Request failed");
    } finally {
      elements.submitButton.disabled = false;
    }
  }

  elements.modeSelect.addEventListener("change", function () {
    state.mode = elements.modeSelect.value || "json";
    updateModuleHeader();
  });
  elements.targetTypeSelect.addEventListener("change", onBaseFieldChanged);
  elements.targetValueInput.addEventListener("input", onBaseFieldChanged);
  elements.payloadEditor.addEventListener("input", function () {
    state.rawDirty = true;
  });
  elements.resetJsonButton.addEventListener("click", function () {
    syncRawPayload(true);
    setStatus("JSON reset from form");
  });
  elements.requestForm.addEventListener("submit", sendRequest);

  render();
})();

// The profile view has its own form and request lifecycle. API editor overrides
// never enter this request, and a profile query never replaces the API result.
(function () {
  "use strict";
  const byId = id => document.getElementById(id);
  const settings = byId("settingsDialog");
  const settingsStatus = byId("settingsStatus");
  const runtimeForm = byId("runtimePane");
  const defaultForm = byId("defaultsPane");
  const moduleSelect = byId("defaultModule");
  const moduleSpecs = window.__OVERSTATS_UI_BOOTSTRAP__?.modules || [];
  let runtimeConfig;
  let paneVersion = 0;
  const paneButtons = settings.querySelectorAll("[data-pane]");
  const choice = (value, label) => ({value, label});
  const selectField = (id, label, value, options) => ({id, label, default:value, options, control_type:"select"});
  const defaultSpecs = moduleSpecs.map(m => {
    const fields = m.fields.filter(f => !["password", "textarea"].includes(f.control_type) &&
      !/token|password|base64|player|bnet|blizzard_id|match_id|^name$|question$/.test(f.id));
    if (m.requires_target) fields.unshift(selectField("_target", "目标类型", m.default_target_key,
      [choice("bnet_id","战网 ID"), choice("customer_token","customer_token")]));
    if (m.image_endpoint) fields.unshift(selectField("_response", "响应模式", "json",
      [choice("json","JSON"), choice("image","图片")]));
    return {id:m.id, title:m.title, fields};
  });
  defaultSpecs.unshift({id:"preview-summary", title:"总结 · 网页预览", fields:[
    selectField("scope","默认范围","today",Array.from(byId("summaryPeriod").querySelectorAll("button"),
      b => choice(b.dataset.scope,b.textContent)))
  ]});
  defaultSpecs.forEach(m => moduleSelect.add(new Option(m.title,m.id)));

  function addSetting(container, spec) {
    const row = node("label", "", spec.label);
    const type = spec.control_type;
    const control = node(type === "select" ? "select" : type === "textarea" ? "textarea" : "input");
    if (type === "select") {
      spec.options.forEach(o => control.add(new Option(o.label, o.value)));
    } else if (type !== "textarea") control.type = type || "text";
    if (type === "checkbox") control.checked = Boolean(spec.default);
    else control.value = spec.default ?? "";
    if (type === "number") {
      if (spec.id === "DASHEN_ACCOUNT_RATE_LIMIT_WINDOW_SECONDS") control.step = "any";
      control.min = spec.min ?? (["index","offset"].includes(spec.id) ? 0 : 1);
      if (spec.max != null) control.max = spec.max;
      control.required = !!spec.required;
    } else if (control.type === "text" || type === "textarea") control.maxLength = spec.max || 256;
    control.name = spec.id;
    control.autocomplete = "off";
    row.append(control);
    container.append(row);
  }
  function readSettings(container) {
    return Object.fromEntries(Array.from(container.querySelectorAll("[name]"), input => [
      input.name, input.type === "checkbox" ? input.checked : input.value
    ]));
  }
  function showDefaults() {
    const spec = defaultSpecs.find(m => m.id === moduleSelect.value);
    const container = byId("defaultFields");
    container.replaceChildren();
    settingsStatus.textContent = "";
    if (!spec) return;
    const saved = moduleDefaults(spec.id);
    for (const f of spec.fields) {
      addSetting(container, {...f, default:saved[f.id] ?? f.default,
        max:spec.id.startsWith("dashen-match") && f.id === "limit" ? 20 : undefined});
    }
    if (!spec.fields.length) container.textContent = "该模块没有可配置的默认参数";
    defaultForm.querySelector(".setting-actions").classList.toggle("hidden", !spec.fields.length);
    container.scrollTop = 0;
  }
  moduleSelect.onchange = showDefaults;
  function saveDefaults(reset) {
    const id = moduleSelect.value;
    const key = "overstats.defaults." + id;
    try {
      if (reset) localStorage.removeItem(key);
      else localStorage.setItem(key, JSON.stringify(readSettings(byId("defaultFields"))));
    } catch { settingsStatus.textContent = "浏览器无法保存设置"; return; }
    showDefaults();
    document.dispatchEvent(new CustomEvent("module-defaults", {detail:id}));
    if (id === "dashen-profile" && moduleId === id) applyProfileDefaults();
    if (id === "preview-summary" && isSummary()) changePeriod(moduleDefaults(id).scope || "today");
    settingsStatus.textContent = reset ? "已恢复默认值" : "默认值已保存到当前浏览器";
  }
  defaultForm.onsubmit = e => { e.preventDefault(); saveDefaults(false); };
  byId("resetDefaults").onclick = () => saveDefaults(true);

  async function showPane(name) {
    const version = ++paneVersion;
    const runtime = name === "runtime";
    byId("settingsTitle").textContent = runtime ? "运行设置" : "设置";
    settings.querySelector(".settings-tabs").classList.toggle("hidden", runtime);
    runtimeForm.classList.toggle("hidden", !runtime);
    settingsStatus.textContent = "";
    for (const button of paneButtons) {
      const active = button.dataset.pane === name;
      button.setAttribute("aria-pressed", String(active));
      byId(button.dataset.pane + "Pane").classList.toggle("hidden", !active);
    }
    if (name === "general") return refreshHistory();
    if (name === "defaults") {
      moduleSelect.value = isSummary() ? "preview-summary" : moduleId;
      return showDefaults();
    }
    const container = byId("runtimeFields");
    container.textContent = "正在读取配置…";
    runtimeForm.querySelector("button").disabled = true;
    try {
      const data = await localAction("settings_read");
      if (version !== paneVersion) return;
      runtimeConfig = data;
      container.replaceChildren();
      let group;
      for (const f of data.fields) {
        if (f.group !== group) container.append(node("h3", "", group = f.group));
        const type = f.key === "HERO_MODULE_MODE" ? "select" : f.key === "ANALYSIS_PERSONA_PROMPT" ? "textarea"
          : typeof f.value === "boolean" ? "checkbox" : typeof f.value === "number" ? "number" : "text";
        addSetting(container, {...f, id:f.key, default:f.value, control_type:type, required:true,
          options:[choice("0","大神"), choice("1","微信小程序")]});
      }
      container.scrollTop = 0;
      runtimeForm.querySelector("button").disabled = false;
    } catch (error) {
      if (version === paneVersion) container.textContent = error.message;
    }
  }
  paneButtons.forEach(button => button.onclick = () => showPane(button.dataset.pane));
  runtimeForm.onsubmit = async event => {
    event.preventDefault();
    const values = readSettings(runtimeForm);
    const changes = {};
    let restart = false;
    for (const f of runtimeConfig.fields) {
      const value = typeof f.value === "number" ? Number(values[f.key]) : values[f.key];
      if (value !== f.value) { changes[f.key] = value; restart ||= f.restart; }
    }
    if (!Object.keys(changes).length) { settingsStatus.textContent = "没有修改"; return; }
    const version = paneVersion;
    const submit = runtimeForm.querySelector("button");
    submit.disabled = true;
    try {
      const data = await localAction("settings_save", {revision:runtimeConfig.revision, changes});
      if (version !== paneVersion) return;
      runtimeConfig = data;
      settingsStatus.textContent = restart ? "已保存，启动设置将在重启后生效" : "已保存，下次请求生效";
    } catch (error) {
      if (version === paneVersion) settingsStatus.textContent = error.message;
    } finally {
      if (version === paneVersion) submit.disabled = false;
    }
  };

  const historySwitch = byId("cacheHistory");
  const historyKey = "overstats.history";
  let historyId = "";
  try {
    historyId = localStorage.getItem(historyKey + ".id") || "";
    historySwitch.checked = !!historyId && localStorage.getItem(historyKey) === "on";
  } catch { /* Private browsing can disable persistent preferences. */ }
  const clearHistory = byId("clearHistory");
  const historySize = byId("historySize");
  const historyMessage = byId("historyMessage");
  let storageVersion = 0;
  let clearing = false;
  function formatBytes(bytes) {
    const units = ["B", "KiB", "MiB", "GiB", "TiB"];
    let i = 0;
    while (bytes >= 1024 && i < units.length - 1) { bytes /= 1024; i++; }
    return bytes.toLocaleString("zh-CN", {maximumFractionDigits: 2}) + " " + units[i];
  }
  async function refreshHistory(clear = false) {
    if (clearing) return;
    clearing = clear;
    const version = ++storageVersion;
    clearHistory.disabled = true;
    historyMessage.textContent = "";
    historySize.textContent = clear ? "清除中…" : "读取中…";
    try {
      const info = clear ? await localAction("history_clear", {confirmed:true}) : await localAction("history_size");
      if (version !== storageVersion) return;
      historySize.textContent = formatBytes(info.bytes);
      clearHistory.disabled = !info.count;
      if (clear) historyMessage.textContent = info.failed ? "部分文件未能清除，请重试" : "历史对局缓存已清除";
    } catch (error) {
      if (version !== storageVersion) return;
      historySize.textContent = "—";
      historyMessage.textContent = error.message;
    } finally {
      if (version === storageVersion) clearing = false;
    }
  }
  clearHistory.onclick = () => {
    if (window.confirm("确定清除本机所有浏览器的历史对局缓存（" + historySize.textContent +
        "）？下次查询将重新获取对局数据。登录凭据和上次预览会保留。")) refreshHistory(true);
  };
  function openSettingsPane(name) {
    showPane(name);
    settings.showModal();
  }
  byId("openRuntime").onclick = () => openSettingsPane("runtime");
  byId("openSettings").onclick = () => openSettingsPane("general");
  byId("closeSettings").onclick = () => settings.close();
  historySwitch.onchange = () => {
    if (historySwitch.checked && !historyId) {
      historyId = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
    }
    try {
      localStorage.setItem(historyKey + ".id", historyId);
      localStorage.setItem(historyKey, historySwitch.checked ? "on" : "off");
    } catch { /* Use the preference for this tab only. */ }
  };
  const switcher = document.querySelector(".mode-switch");
  const buttons = [byId("apiMode"), byId("webMode")];
  const form = byId("profileForm");
  const fields = form.elements;
  const result = byId("webResult");
  const status = byId("webStatus");
  let pending;
  let dragStart;
  let apiScroll = 0;
  let webScroll = 0;
  const view = form.closest("[data-preview-module]");
  let moduleId = view.dataset.previewModule;
  const isSummary = () => moduleId === "dashen-summary-today";
  const isMatch = () => moduleId === "dashen-match";
  const isCloud = () => moduleId === "dashen-hero-treemap";
  const cloud = window.createHeroCloud?.(form, result, () => localHeaders);
  const isRank = () => moduleId === "dashen-rank-history";
  const ranks = Array.isArray(window.__OVERSTATS_UI_BOOTSTRAP__?.rankRange)
    ? window.createRankHistory?.(form, result, () => localHeaders) : null;
  document.addEventListener("module-defaults", event => {
    if (isCloud() && event.detail === moduleId) cloud.configure(true, moduleDefaults(moduleId));
    if (isRank() && event.detail === moduleId) ranks.configure(true, moduleDefaults(moduleId));
  });
  const periods = byId("summaryPeriod");
  const dateInput = byId("summaryDate");
  const endInput = byId("summaryEndDate");
  let scope = "today";

  function setPeriod(value, date, endDate) {
    scope = value;
    for (const button of periods.querySelectorAll("button")) {
      button.setAttribute("aria-pressed", String(button.dataset.scope === scope));
    }
    const now = new Date();
    dateInput.max = new Date(now - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
    if (date) {
      dateInput.value = date;
      endInput.value = endDate || "";
    } else if (!dateInput.value) {
      dateInput.value = dateInput.max;
    }
    endInput.max = dateInput.max;
    endInput.min = dateInput.value;
    dateInput.disabled = endInput.disabled = !isSummary() || scope !== "date";
    byId("summaryDates").classList.toggle("hidden", dateInput.disabled);
  }

  function changePeriod(value) {
    clearProfile();
    setPeriod(value);
    restorePreview();
  }
  periods.querySelectorAll("button").forEach(button => {
    button.onclick = () => {
      if (scope !== button.dataset.scope) changePeriod(button.dataset.scope);
    };
  });
  dateInput.onchange = () => {
    if (endInput.value && endInput.value < dateInput.value) endInput.value = "";
    changePeriod("date");
  };
  endInput.onchange = () => changePeriod("date");
  let lastPreview;
  let revision = 0;

  // Keep a single successful render per module. Never persist the request body.
  function previewStore(key, operation, value) {
    return new Promise((resolve, reject) => {
      const open = indexedDB.open("overstats-previews", 1);
      open.onupgradeneeded = () => open.result.createObjectStore("modules");
      open.onerror = () => reject(open.error);
      open.onblocked = () => reject(new Error("缓存被占用"));
      open.onsuccess = () => {
        const db = open.result;
        const tx = db.transaction("modules", operation === "get" ? "readonly" : "readwrite");
        const store = tx.objectStore("modules");
        const request = operation === "put" ? store.put(value, key) : store[operation](key);
        tx.oncomplete = () => resolve(request.result);
        tx.onabort = () => reject(tx.error);
        db.close();
      };
    });
  }

  function applyProfileDefaults() {
    const defaults = moduleDefaults("dashen-profile");
    fields.mode.value = defaults.profile_mode || "quick";
    fields.season.value = defaults.season || "";
    fields.previous.checked = defaults.include_previous_season ?? true;
  }

  async function openProfile() {
    const version = ++revision;
    const entry = await previewStore(moduleId, "get").catch(() => null);
    if (version !== revision) return;
    lastPreview = entry;
    if (isSummary()) setPeriod(moduleDefaults("preview-summary").scope || entry?.scope || "today", entry?.date, entry?.end_date);
    else applyProfileDefaults();
    const fallback = localOption.hidden ? "bnet_id" : "stored";
    fields.target.value = Array.from(fields.target.options).some(o => o.value === entry?.target && !o.hidden)
      ? entry.target : fallback;
    fields.target.onchange();
    if (!entry && !isStored() && !isSummary()) loadSheet();
  }

  function forgetPreview() {
    lastPreview = null;
    byId("clearPreview").classList.add("hidden");
    return previewStore(moduleId, "delete").catch(() => {
      status.textContent = "浏览器缓存清除失败";
    });
  }

  function restorePreview() {
    const entry = lastPreview;
    if (!entry || entry.target !== fields.target.value) return;
    if (isSummary() && entry.scope !== scope) return;
    if (isSummary() && scope === "date" && (entry.date !== dateInput.value ||
        (entry.end_date || entry.date) !== (endInput.value || dateInput.value))) return;
    if (isStored() && (!saved.value || entry.owner !== saved.selectedOptions[0].dataset.owner)) return;
    if (!isSummary() && !Object.keys(moduleDefaults("dashen-profile")).length) {
      fields.season.value = entry.season ?? "";
      fields.mode.value = entry.mode || "quick";
      fields.previous.checked = entry.previous ?? true;
    }
    if (entry.target === "bnet_id") fields.player.value = entry.player;
    loadSheet(null, entry);
  }

  function switchMode(web) {
    if (document.body.classList.contains("show-web") === web) return;
    if (web) apiScroll = window.scrollY;
    else webScroll = window.scrollY;
    document.body.classList.toggle("show-web", web);
    if (!web) history.replaceState(null, "", location.pathname + location.search);
    else if (!location.hash) {
      const current = document.querySelector(".web-only .module-button.is-active");
      history.replaceState(null, "", "#" + (current?.id || "profileNav").replace("Nav", ""));
    }
    buttons.forEach((button, i) => button.setAttribute("aria-pressed", String(i === Number(web))));
    dismiss();
    if (replayOpen) {
      window.replayPreview?.setActive(web);
    } else if (web && firstPreview) {
      firstPreview = false;
      openProfile();
    } else if (web && !pending && !result.childElementCount) restorePreview();
    window.scrollTo(0, web ? webScroll : apiScroll);
  }

  buttons.forEach((button, i) => button.onclick = () => switchMode(Boolean(i)));
  switcher.onkeydown = event => {
    if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
    event.preventDefault();
    const web = event.key === "ArrowRight";
    switchMode(web);
    buttons[Number(web)].focus();
  };
  switcher.onpointerdown = event => {
    if (event.button === 0) dragStart = event.clientX;
  };
  switcher.onpointermove = event => {
    if (dragStart == null || Math.abs(event.clientX - dragStart) < 6) return;
    switcher.setPointerCapture(event.pointerId);
    const box = switcher.getBoundingClientRect();
    const pos = Math.min(1, Math.max(0, (event.clientX - box.left) / box.width * 2 - .5));
    switcher.style.setProperty("--slide", pos * 100 + "%");
  };
  switcher.onpointerup = event => {
    if (switcher.hasPointerCapture(event.pointerId) && switcher.style.getPropertyValue("--slide")) {
      switchMode(parseFloat(switcher.style.getPropertyValue("--slide")) >= 50);
    }
    switcher.onpointercancel();
  };
  switcher.onpointercancel = switcher.onpointerleave = () => {
    dragStart = null;
    switcher.style.removeProperty("--slide");
  };

  const saved = fields.storedAccount;
  const dialog = byId("loginDialog");
  const qr = byId("loginCode");
  const roles = byId("loginRoles");
  const message = byId("loginMessage");
  const localHeaders = {"Content-Type":"application/json", "X-Overstats-View":"profile"};
  const isStored = () => fields.target.value === "stored";
  const localOption = fields.target.querySelector('[value="stored"]');
  let firstPreview = true;
  let replayOpen = false;
  localOption.hidden = !["127.0.0.1", "localhost"].includes(location.hostname);
  let login;
  let listVersion = 0;

  async function localAction(action, params = {}) {
    const response = await fetch("/ui/local-profile", {
      method: "POST", headers: localHeaders, cache: "no-store",
      body: JSON.stringify({action, ...params}),
    });
    if (!response.headers.get("Content-Type")?.includes("application/json")) {
      throw new Error("请用 python run.py --web 启动本地服务");
    }
    const data = await response.json();
    if (!data.ok) throw new Error(data.message);
    return data;
  }

  const deleteStored = byId("deleteStored");
  function updateStored() {
    const empty = isStored() && !saved.options.length;
    const manual = saved.selectedOptions[0]?.dataset.source === "manual";
    deleteStored.classList.toggle("hidden", !saved.options.length);
    deleteStored.disabled = manual;
    deleteStored.title = manual ? "手动配置的账号请在配置文件中移除" : "删除当前凭据";
    saved.classList.toggle("hidden", !saved.options.length);
    form.classList.toggle("empty-stored", empty);
    const submit = form.querySelector(".primary-button");
    submit.disabled = empty;
    submit.title = empty ? "请添加账号或切换目标类型" : "";
  }

  // Match cached sheets to the displayed identity in the fresh account list.
  const ownerOf = item => JSON.stringify([item.source, item.name]);
  function displayAccounts(accounts, selected) {
    saved.replaceChildren(...accounts.map(item => {
      const option = new Option(item.name, item.id);
      option.dataset.source = item.source;
      option.dataset.owner = ownerOf(item);
      return option;
    }));
    if (selected && accounts.some(item => item.id === selected)) saved.value = selected;
    updateStored();
    restorePreview();
  }

  deleteStored.onclick = async () => {
    const option = saved.selectedOptions[0];
    if (!option || deleteStored.disabled) return;
    const source = option.dataset.source;
    const warning = source === "terminal" ? "\n该凭据也用于 API 账号池，重启服务后从池中移除。" : "";
    if (!window.confirm("确定删除「" + option.text + "」的本地凭据？" + warning + "\n删除后需要重新扫码添加。")) return;
    const version = ++listVersion;
    deleteStored.disabled = saved.disabled = byId("addStored").disabled = true;
    try {
      const {accounts} = await localAction("delete", {account: option.value, source, confirmed: true});
      if (lastPreview?.owner === option.dataset.owner) await forgetPreview();
      if (version !== listVersion || !isStored()) return;
      clearProfile();
      displayAccounts(accounts);
      status.textContent = "凭据已删除";
    } catch (error) {
      if (isStored()) status.textContent = error.message;
    } finally {
      saved.disabled = byId("addStored").disabled = false;
      updateStored();
    }
  };

  async function listAccounts(selected) {
    const version = ++listVersion;
    try {
      const {accounts} = await localAction("list");
      if (version !== listVersion || !isStored()) return;
      const previous = accounts.find(item => ownerOf(item) === lastPreview?.owner);
      if (lastPreview?.owner && !previous) await forgetPreview();
      if (version === listVersion && isStored()) displayAccounts(accounts, selected || previous?.id);
    } catch (error) {
      if (version === listVersion && isStored()) status.textContent = error.message;
    }
  }

  function cancelSession(session) {
    if (session) localAction("cancel", {session}).catch(() => {});
  }

  async function loginStep(flow, action, index) {
    try {
      const data = await localAction(action, {session: flow.session, index});
      if (flow !== login) {
        if (data.session) cancelSession(data.session);
        return;
      }
      if (data.session) flow.session = data.session;
      message.textContent = data.message || "";
      qr.classList.toggle("hidden", !data.qr);
      if (data.qr && flow.qr !== data.qr) {
        flow.qr = data.qr;
        qr.src = "data:image/png;base64," + data.qr;
      }
      roles.replaceChildren();
      if (data.stage === "done") {
        dialog.close();
        clearProfile();
        status.textContent = data.message || "凭据已保存";
        await listAccounts(data.id);
      } else if (data.stage === "choose") {
        message.textContent = "选择绑定角色";
        data.roles.forEach((suffix, i) => {
          const button = node("button", "ghost-button", "角色尾号 " + suffix);
          button.onclick = () => {
            roles.replaceChildren();
            loginStep(flow, "choose", i);
          };
          roles.append(button);
        });
      } else if (data.stage !== "error") {
        flow.timer = setTimeout(() => loginStep(flow, "poll"), 1200);
      }
    } catch (error) {
      if (flow === login) message.textContent = error.message;
    }
  }

  byId("addStored").onclick = () => {
    message.textContent = "正在加载二维码…";
    dialog.showModal();
    login = {};
    loginStep(login, "start");
  };
  byId("cancelLogin").onclick = () => dialog.close();
  dialog.onclose = () => {
    clearTimeout(login?.timer);
    cancelSession(login?.session);
    login = null;
    roles.replaceChildren();
    qr.classList.add("hidden");
    qr.removeAttribute("src");
  };
  window.addEventListener("pagehide", () => {
    if (login?.session) fetch("/ui/local-profile", {method:"POST", headers:localHeaders,
      keepalive:true, body:JSON.stringify({action:"cancel", session:login.session})}).catch(() => {});
  });
  const matchPanel = byId("matchPanel");
  const matchList = byId("matchList");
  const matchDetail = byId("matchDetail");
  const matchTabs = byId("matchTabs");
  const matchTools = byId("matchTools");
  const matchContent = byId("matchContent");
  let returnTo = null;

  function displayModule(id) {
    for (const button of document.querySelectorAll(".web-only .module-button")) {
      const selected = button.id === id;
      button.classList.toggle("is-active", selected);
      if (selected) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    }
    if (id !== "replayNav") view.querySelector("h2").textContent = byId(id).textContent;
    history.replaceState(null, "", "#" + id.replace("Nav", ""));
  }

  function resetMatch() {
    returnTo = null;
    view.classList.remove("in-match");
    matchPanel.classList.add("hidden");
    matchDetail.classList.add("hidden");
    matchList.classList.remove("hidden");
    matchList.replaceChildren();
    matchTools.replaceChildren();
    matchContent.replaceChildren();
    matchTabs.onclick = null;
  }

  async function fetchMatch(identity, options, render) {
    pending?.abort();
    const request = pending = new AbortController();
    const finish = showProgress(request, false);
    status.textContent = "";
    try {
      const local = Boolean(identity.account);
      const response = await fetch(local ? "/ui/local-profile" : "/ui/match", {
        method:"POST", signal:request.signal, cache:"no-store",
        headers:{...(local ? localHeaders : {"Content-Type":"application/json"}), Accept:"application/x-ndjson"},
        body:JSON.stringify({...identity, ...options, ...(local ? {action:"match"} : {})}),
      });
      const data = await readPreview(response, request.signal);
      if (request.signal.aborted) return;
      if (!response.ok || !data.ok) throw new Error(data.message || "无法获取对局");
      render(data);
    } catch (error) {
      if (!request.signal.aborted) status.textContent = error.message;
    } finally {
      finish();
      if (pending === request) pending = null;
    }
  }

  const matchFilters = byId("matchFilters");
  const criteria = byId("matchCriteria");
  const matchControls = {};
  const peerType = byId("matchPeerType");
  const peerValue = byId("matchPeerValue");
  function resetPeer() {
    const secret = peerType.value === "sameplay_token";
    peerValue.value = "";
    peerValue.type = secret ? "password" : "text";
    peerValue.placeholder = secret ? "选填，customer_token" : "选填，玩家#12345";
  }
  peerType.onchange = resetPeer;
  const matchSpec = moduleSpecs.find(m => m.id === "dashen-match");
  const suggestions = window.__OVERSTATS_UI_BOOTSTRAP__?.matchOptions || {};
  for (const key of ["hero", "role", "map", "map_mode", "mode", "result", "sort", "limit"]) {
    const spec = matchSpec?.fields.find(f => f.id === key);
    const label = node("label", "", key === "result" ? "对局结果" : key === "limit" ? "每页场数" : spec?.label || key);
    const options = key === "result" ? ["", "胜利", "失败", "平局"].map(v => choice(v, v || "全部")) : spec?.options;
    const control = matchControls[key] = node(options?.length ? "select" : "input");
    control.id = "match-" + key;
    label.append(control);
    if (options?.length) {
      options.forEach(o => control.add(new Option(o.label, o.value)));
      if (key === "sort") control.title = spec.help_text;
    } else if (key === "limit") {
      Object.assign(control, {type:"number", min:"1", max:"20", placeholder:"1–20"});
    } else {
      Object.assign(control, {placeholder:"全部", maxLength:256, autocomplete:"off"});
      const list = node("datalist");
      list.id = control.id + "-choices";
      for (const value of suggestions[key] || []) list.append(new Option(value, value));
      control.setAttribute("list", list.id);
      label.append(list);
    }
    criteria.append(label);
  }

  // Older running servers may serve updated HTML before registering new asset routes.
  // Keep the native filters usable even when the optional gallery is unavailable.
  let refreshPickers;
  try {
    refreshPickers = window.setupMatchPickers?.(matchControls, window.__OVERSTATS_UI_BOOTSTRAP__?.matchGallery);
  } catch (error) {
    console.warn("对局图标筛选加载失败，使用基础筛选", error);
  }

  function syncFight() {
    const stadium = matchControls.mode.value.startsWith("角斗");
    byId("matchFight").disabled = stadium;
    if (stadium) byId("matchFight").checked = true;
  }
  function resetFilters(defaults = {}) {
    peerType.value = "sameplay";
    resetPeer();
    for (const [key, input] of Object.entries(matchControls)) {
      input.value = defaults[key] || (key === "limit" ? "20" : "");
    }
    byId("matchFight").checked = defaults.include_fight ?? true;
    byId("matchPrevious").checked = defaults.include_previous_season ?? true;
    syncFight();
    refreshPickers?.();
  }
  matchControls.mode.onchange = syncFight;
  byId("resetMatchFilters").onclick = () => { resetFilters(); clearProfile(); };
  matchFilters.oninput = () => clearProfile();
  document.addEventListener("module-defaults", event => {
    if (event.detail === "dashen-match") {
      resetFilters(moduleDefaults("dashen-match"));
      if (isMatch() && !returnTo) clearProfile();
    }
  });
  resetFilters(moduleDefaults("dashen-match"));

  function recentMatches(identity) {
    clearProfile();
    matchPanel.classList.remove("hidden");
    const filters = {};
    for (const [key, input] of Object.entries(matchControls)) {
      if (key !== "limit" && input.value.trim()) filters[key] = input.value.trim();
    }
    const shared = Boolean(peerValue.value.trim());
    if (shared) filters[peerType.value] = peerValue.value.trim();
    const options = {filters, limit:Number(matchControls.limit.value || 20),
      include_fight:byId("matchFight").checked, include_previous_season:byId("matchPrevious").checked};
    const pages = new Map();
    let current = 0;
    let loading = false;

    function pager(page, more) {
      const bar = node("div","battle-pager");
      for (const step of [-1,1]) {
        const button = node("button","ghost-button",step < 0 ? "上一页" : "下一页");
        button.type = "button";
        button.disabled = step < 0 ? page === 1 : !more;
        button.onclick = () => load(page + step);
        if (step > 0) bar.append(node("span","", "第 " + page + " 页"));
        bar.append(button);
      }
      return bar;
    }
    function display(data) {
      const {rows, page, more, baselines} = data;
      if (!rows.length) {
        status.textContent = page === 1 ? (shared ? "没有符合筛选条件的同玩对局" : "没有符合筛选条件的对局") : "已到最后一页";
        return;
      }
      pages.set(page, data);
      const wins = rows.filter(row => row.result === "胜利").length;
      const heading = node("div", "match-heading");
      heading.append(node("h3", "", shared ? "同玩对局" : "近期对局"), node("span", "", rows.length + " 场 · " + wins + " 胜"), pager(page, more));
      matchList.replaceChildren(heading);
      rows.forEach((row,i) => {
        const button = battleCard(row, (page-1)*options.limit + i+1, baselines);
        button.onclick = () => openMatch(identity, row.id, button);
        matchList.append(button);
      });
      if (rows.length > 4) matchList.append(pager(page, more));
      if (current) heading.scrollIntoView({block:"start"});
      current = page;
    }
    async function load(page) {
      if (loading) return;
      status.textContent = "";
      if (pages.has(page)) return display(pages.get(page));
      loading = true;
      try {
        await fetchMatch(identity, {...options,page}, display);
      } finally {
        loading = false;
      }
    }
    load(1);
  }

  function battleCard(row, index, baselines) {
    const gallery = window.__OVERSTATS_UI_BOOTSTRAP__?.matchGallery;
    const card = node("button","battle-card");
    card.type = "button";
    card.dataset.result = row.result;
    const map = gallery?.map.find(m => m.name === row.map && m.image);
    const hero = gallery?.hero.find(h => h.name === row.hero);
    function icon(url, cls) {
      const img = new Image();
      img.className = cls;
      img.alt = "";
      img.decoding = "async";
      img.onerror = () => img.remove();
      img.src = url;
      return img;
    }
    if (map) card.append(icon(map.image.replace("/thumb/", "/banner/"), "battle-bg"));
    const info = node("span","battle-info");
    const label = node("b","",index + ". " + row.map);
    const modeIcon = gallery?.icons[row.mapMode || map?.group];
    if (modeIcon) label.append(icon("/ui/glyph/" + modeIcon,"battle-icon"));
    const subtitle = node("span","battle-meta");
    if (["tank","dps","healer"].includes(row.role)) subtitle.append(icon("/ui/glyph/" + row.role,"battle-icon"));
    subtitle.append(row.hero || "未记录", node("b","",row.mode));
    info.append(label,subtitle);
    card.append(hero?.image ? icon(hero.image,"battle-portrait") : node("span","battle-portrait","?"),info);
    for (const columns of [[["K","kill"],["D","death"],["A","assist"]],[["伤害","heroDamage"],["治疗","cure"],["抵挡","resistDamage"]]]) {
      const group = node("span","battle-stats");
      for (const [title,key] of columns) {
        const value = row.stats?.[key], base = baselines?.[key];
        const cell = node("span","battle-stat");
        const best = row.best?.includes(key);
        cell.append(node("small","",title),node("b",best ? "battle-best" : "",value == null ? "—" : Math.round(value).toLocaleString("zh-CN")));
        if (base && value != null) {
          const bar = node("span","battle-bar");
          bar.style.setProperty("--fill",100*value/base.max+"%");
          bar.style.setProperty("--avg",100*base.avg/base.max+"%");
          if (value > base.avg) bar.style.setProperty("--tone",key === "death" ? "#ec6c62" : "#60d887");
          cell.title = (best ? "全场最高 · " : "") + "本页均值 " + base.avg.toFixed(1);
          cell.append(bar);
        } else if (best) cell.title = "全场最高";
        group.append(cell);
      }
      card.append(group);
    }
    const meta = node("span","battle-end");
    const date = row.time ? new Date(Number(row.time)).toLocaleString("zh-CN", {
      month:"2-digit", day:"2-digit", hour:"2-digit", minute:"2-digit"
    }) : "—";
    meta.append(node("time","",date),node("span","",row.rank),node("strong","",row.result));
    card.append(meta);
    return card;
  }

  function heroBadge(name) {
    const hero = node("span", "match-hero", name || "—");
    if (name) {
      const icon = new Image(30, 30);
      icon.alt = "";
      icon.loading = "lazy";
      icon.onerror = () => icon.remove();
      icon.src = "/ui/heroes/" + encodeURIComponent(name);
      hero.prepend(icon);
    }
    return hero;
  }

  function appendMatches(list, rows, select, decorate) {
    for (const row of rows) {
        const button = node("button", "match-row");
        button.type = "button";
        const date = row.time ? new Date(Number(row.time)).toLocaleString("zh-CN", {
          month:"2-digit", day:"2-digit", hour:"2-digit", minute:"2-digit",
        }) : "—";
        const hero = heroBadge(row.hero);
        button.dataset.result = row.result;
        button.append(node("strong", "", row.result), node("b", "", row.map),
          hero, node("span", "", row.mode),
          node("time", "", date), node("span", "", "›"));
        decorate?.(button, row);
        button.onclick = () => select(row, button);
        list.append(button);
    }
  }

  const explorer = byId("summaryExplorer");
  // Older browsers lack native backdrop dismissal. Ignore drags starting inside.
  for (const modal of document.querySelectorAll('dialog[closedby="any"]')) {
    if ("closedBy" in modal) continue;
    let startedOutside = false;
    function outside(event) {
      const r = modal.getBoundingClientRect();
      return event.target === modal && (event.clientX < r.left || event.clientX >= r.right ||
        event.clientY < r.top || event.clientY >= r.bottom);
    }
    modal.addEventListener("pointerdown", event => {
      startedOutside = event.button === 0 && outside(event);
    });
    modal.addEventListener("click", event => {
      if (startedOutside && outside(event)) modal.close();
      startedOutside = false;
    });
  }
  const art = byId("mapArt");
  byId("explorerClose").onclick = () => explorer.close();
  explorer.onclose = () => {
    art.removeAttribute("src");
    byId("explorerRows").replaceChildren();
  };

  function compareMatches(list, region, select) {
    const toolbar = node("div", "metric-toolbar");
    const picker = node("select", "metric-picker");
    picker.setAttribute("aria-label", "排序指标");
    for (const metric of region.metrics) picker.add(new Option(metric.label, metric.label));
    picker.value = region.selectedMetric || region.metrics[0].label;
    const order = node("button", "ghost-button");
    order.type = "button";
    const summary = node("div", "metric-summary");
    summary.setAttribute("aria-live", "polite");
    const ranking = node("div", "metric-ranking");
    toolbar.append(node("strong", "", "按单场数据排序"), picker, order);
    list.append(toolbar, summary, ranking);
    let descending = true;
    function refresh() {
      const metric = region.metrics[picker.selectedIndex];
      const value = row => row.stats[metric.label];
      const format = n => {
        if (!Number.isFinite(n)) return "—";
        if (!metric.time) return n.toLocaleString("zh-CN", {maximumFractionDigits: 2});
        const seconds = Math.round(n);
        const pad = v => String(v).padStart(2, "0");
        const hours = Math.floor(seconds / 3600);
        return (hours ? hours + ":" : "") + pad(Math.floor(seconds / 60) % 60) + ":" + pad(seconds % 60);
      };
      const rows = [...region.matches].sort((a, b) => {
        const x = value(a), y = value(b);
        if (!Number.isFinite(x)) return Number.isFinite(y) ? 1 : 0;
        if (!Number.isFinite(y)) return -1;
        return descending ? y - x : x - y;
      });
      const valid = rows.map(value).filter(Number.isFinite);
      const maximum = Math.max(0, ...valid);
      const mean = valid.reduce((total, n) => total + n, 0) / valid.length;
      order.textContent = descending ? "↓ 降序" : "↑ 升序";
      order.title = descending ? "切换为从低到高" : "切换为从高到低";
      summary.textContent = valid.length
        ? "共 " + rows.length + " 场 · 场均 " + format(mean) + " · 最高 " + format(maximum) +
          (valid.length < rows.length ? " · " + (rows.length - valid.length) + " 场暂无数据" : "")
        : "这 " + rows.length + " 场对局均未返回该项数据";
      ranking.replaceChildren();
      appendMatches(ranking, rows, select, (button, row) => {
        const n = value(row);
        const meter = node("span", "metric-line");
        const track = node("span", "metric-track");
        const fill = node("span", "metric-fill");
        fill.style.width = (maximum && Number.isFinite(n) ? 100 * n / maximum : 0) + "%";
        track.append(fill);
        if (!Number.isFinite(n)) track.classList.add("missing");
        meter.append(track, node("b", "", format(n)));
        button.append(meter);
      });
      explorer.scrollTop = 0;
    }
    order.onclick = () => { descending = !descending; refresh(); };
    picker.onchange = refresh;
    refresh();
  }

  function showGlobe(container, globe) {
    const canvas = node("canvas", "route-globe");
    const size = 512, radius = size / 2, rad = Math.PI / 180;
    canvas.width = canvas.height = size;
    canvas.tabIndex = 0;
    canvas.setAttribute("aria-label", "地图足迹地球，拖动或用方向键旋转");
    const ctx = canvas.getContext("2d");
    const controls = node("div", "route-actions");
    const toggle = node("button", "ghost-button");
    const places = node("div", "route-places");
    controls.append(toggle, node("span", "", "拖动地球或选择地图定位"));
    container.append(canvas, controls, places);

    // Paint coastlines and the summary's routes once in longitude/latitude space.
    const map = document.createElement("canvas");
    const width = map.width = 2048, height = map.height = width / 2;
    const pen = map.getContext("2d");
    pen.fillStyle = "#102b48";
    pen.fillRect(0, 0, width, height);
    pen.scale(width / 360, height / 180);
    pen.translate(180, 90);
    pen.lineWidth = .25;
    pen.fillStyle = "#367b95";
    pen.strokeStyle = "#72c6d1";
    for (const ring of globe.land) {
      pen.beginPath();
      for (const [lon, lat] of ring) pen.lineTo(lon, -lat);
      pen.closePath();
      pen.fill();
      pen.stroke();
    }
    pen.strokeStyle = "#c8f4ff30";
    pen.beginPath();
    for (let x = -180; x < 180; x += 20) { pen.moveTo(x,-90); pen.lineTo(x,90); }
    for (let y = -80; y <= 80; y += 20) { pen.moveTo(-180,y); pen.lineTo(180,y); }
    pen.stroke();
    pen.strokeStyle = "#ffbf67";
    pen.lineWidth = .65;
    for (const [[a,x],[b,y]] of globe.legs) {
      const dx = ((y - x + 540) % 360) - 180;
      const lift = Math.min(24, Math.hypot(dx,b-a) * .3);
      for (const shift of [-360,0,360]) {
        pen.beginPath();
        pen.moveTo(x + shift,-a);
        pen.quadraticCurveTo(x + shift + dx/2, -(a+b)/2 - lift, x + shift + dx,-b);
        pen.stroke();
      }
    }
    const texture = new Uint32Array(pen.getImageData(0,0,width,height).data.buffer);
    const frame = ctx.createImageData(size,size);
    const pixels = new Uint32Array(frame.data.buffer);
    const lookup = new Int32Array(pixels.length);
    let selected = globe.points.find(p => p.last) || globe.points[0];
    let [latitude, longitude] = selected.location;
    let tilt, spin = !matchMedia("(prefers-reduced-motion: reduce)").matches;
    let drag, previous = 0, animation;
    const shade = ctx.createRadialGradient(188,158,72,radius,radius,radius);
    shade.addColorStop(0,"#ffffff12");
    shade.addColorStop(.8,"#04152b29");
    shade.addColorStop(.97,"#02183180");
    shade.addColorStop(1,"#90e6ff99");

    function paint() {
      const sin = Math.sin(latitude * rad), cos = Math.cos(latitude * rad);
      // Inverse orthographic projection. Horizontal rotation only shifts texture columns.
      if (tilt !== latitude) {
        tilt = latitude;
        for (let i=0; i<lookup.length; i++) {
          const x = (i % size + .5) / radius - 1;
          const y = 1 - (Math.floor(i / size) + .5) / radius;
          const zz = 1 - x*x - y*y;
          if (zz < 0) { lookup[i] = -1; continue; }
          const z = Math.sqrt(zz);
          const u = Math.atan2(x, z*cos - y*sin) / rad + 180;
          const v = 90 - Math.asin(y*cos + z*sin) / rad;
          lookup[i] = Math.floor(v * height / 180) * width + Math.floor(u * width / 360);
        }
      }
      const offset = Math.round(longitude / 360 * width);
      for (let i=0; i<lookup.length; i++) {
        const uv = lookup[i];
        if (uv >= 0) pixels[i] = texture[(uv & -width) + ((uv + offset) & (width - 1))];
      }
      ctx.putImageData(frame,0,0);
      ctx.fillStyle = shade;
      ctx.beginPath();
      ctx.arc(radius,radius,radius,0,2*Math.PI);
      ctx.fill();
      const labels = [];
      ctx.font = "bold 16px sans-serif";
      ctx.textBaseline = "middle";
      for (const point of globe.points) {
        const [lat,lon] = point.location;
        const angle = (lon-longitude)*rad, h = Math.cos(lat*rad), v = Math.sin(lat*rad);
        const depth = h*Math.cos(angle);
        if (v*sin + depth*cos < .04) continue;
        const x = radius*(1+h*Math.sin(angle)), y = radius*(1-v*cos+depth*sin);
        ctx.beginPath();
        ctx.arc(x,y,point === selected ? 7 : 4.5,0,2*Math.PI);
        ctx.fillStyle = point === selected ? "#ff962f" : "#ffd67d";
        ctx.fill();
        ctx.strokeStyle = "white";
        ctx.lineWidth = 2;
        ctx.stroke();
        labels.push({point,x,y});
      }
      const occupied = [];
      labels.sort((a,b) => Number(b.point === selected) - Number(a.point === selected));
      for (const {point,x,y} of labels) {
        const w = ctx.measureText(point.name).width;
        const left = x > radius ? x-w-11 : x+11;
        if (occupied.some(r => Math.abs(y-r.y)<23 && left<r.end && left+w>r.start)) continue;
        occupied.push({start:left-4,end:left+w+4,y});
        ctx.lineWidth = 4;
        ctx.strokeStyle = "#102b48";
        ctx.strokeText(point.name,left,y);
        ctx.fillStyle = "white";
        ctx.fillText(point.name,left,y);
      }
    }
    function tick(now) {
      if (!canvas.isConnected || !explorer.open || !spin) return;
      if (now-previous >= 32) {
        longitude += Math.min(60,now-previous)*.009;
        previous = now;
        paint();
      }
      animation = requestAnimationFrame(tick);
    }
    function rotate(on) {
      spin = on;
      cancelAnimationFrame(animation);
      toggle.textContent = spin ? "暂停旋转" : "自动旋转";
      if (spin) animation = requestAnimationFrame(tick);
    }
    toggle.onclick = () => rotate(!spin);
    function move(dx,dy) {
      rotate(false);
      longitude -= dx;
      latitude = Math.max(-85,Math.min(85,latitude+dy));
      paint();
    }
    canvas.onpointerdown = e => {
      if (!e.isPrimary || e.button !== 0) return;
      canvas.setPointerCapture(e.pointerId);
      rotate(false);
      drag = e;
    };
    canvas.onpointermove = e => {
      if (!drag || drag.pointerId !== e.pointerId) return;
      const scale = 150 / canvas.clientWidth;
      move((e.clientX-drag.clientX)*scale,(e.clientY-drag.clientY)*scale);
      drag = e;
    };
    canvas.onlostpointercapture = () => { drag = null; };
    canvas.onkeydown = e => {
      const d = {ArrowLeft:[-8,0], ArrowRight:[8,0], ArrowUp:[0,-8], ArrowDown:[0,8]}[e.key];
      if (d) { e.preventDefault(); move(...d); }
    };
    for (const point of globe.points) {
      const button = node("button","ghost-button",point.name + " · " + point.count + "场");
      button.setAttribute("aria-pressed", String(point === selected));
      button.onclick = () => {
        selected = point;
        [latitude,longitude] = point.location;
        for (const el of places.children) el.setAttribute("aria-pressed",String(el === button));
        move(0,0);
      };
      places.append(button);
    }
    paint();
    rotate(spin);
    explorer.addEventListener("close", () => cancelAnimationFrame(animation), {once:true});
  }

  function playerChart(list, {selected, peers}) {
    const toolbar = node("div", "duel-tools");
    const mode = node("button", "", "全场排行");
    const versus = node("button", "", "双人对比");
    const picker = node("button", "duel-picker");
    picker.type = "button";
    const options = node("div", "duel-options");
    options.id = "duelOptions";
    picker.setAttribute("aria-controls", options.id);
    const grid = node("div", "duel-grid");
    options.append(grid);
    function expand(open) {
      picker.setAttribute("aria-expanded", String(open));
      options.inert = !open;
      options.classList.toggle("open", open);
    }
    picker.onclick = () => expand(options.inert);
    toolbar.onkeydown = options.onkeydown = event => {
      if (event.key === "Escape" && !options.inert) {
        event.preventDefault();
        expand(false);
        picker.focus();
      }
    };
    const chart = node("div", "duel-chart");
    chart.setAttribute("aria-live", "polite");
    toolbar.append(mode, versus, picker);
    list.append(toolbar, options, chart);
    let metric = selected.ranks.find(m => m.key === "heroDamage") || selected.ranks[0];
    let opponent = peers.find(p => p.team !== selected.team && p.fields["职责"] === selected.fields["职责"])
      || peers.find(p => p !== selected);
    const stat = (p, key) => p.ranks.find(m => m.key === key);
    const label = p => p.team + " · " + p.playerName + " · " + p.fields["英雄"];
    function playerBadge(player) {
      const badge = heroBadge(player.fields["英雄"]);
      badge.classList.add("duel-player");
      badge.dataset.team = player.team;
      badge.title = label(player);
      badge.lastChild.replaceWith(node("span", "", player.playerName));
      return badge;
    }
    function track(value, max, color) {
      const bar = node("span", "duel-track");
      const fill = node("i", "");
      fill.style.width = (max ? 100 * value / max : 0) + "%";
      fill.style.background = color;
      bar.append(fill);
      return bar;
    }
    function duelValue(item, other) {
      const value = node("b", "", item?.value ?? "—");
      if (!item || !other || item.rank >= other.rank) return value;
      value.className = "duel-winner";
      value.setAttribute("aria-label", item.value + "，本项胜出");
      return value;
    }
    function outlineWinner(bar) {
      bar.classList.add("duel-leading");
      const ring = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      ring.setAttribute("aria-hidden", "true");
      const line = document.createElementNS(ring.namespaceURI, "rect");
      line.setAttribute("width", "100%");
      line.setAttribute("height", "100%");
      line.setAttribute("rx", "8");
      line.setAttribute("pathLength", "100");
      ring.append(line);
      bar.append(ring);
    }
    function render(pair) {
      mode.setAttribute("aria-pressed", String(!pair));
      versus.setAttribute("aria-pressed", String(pair));
      expand(false);
      const current = pair ? opponent : metric;
      const caption = pair ? label : m => m.label;
      picker.replaceChildren(pair ? playerBadge(current) : caption(current));
      picker.setAttribute("aria-label", (pair ? "对比玩家 " : "排行指标 ") + caption(current));
      grid.replaceChildren();
      grid.classList.toggle("players", pair);
      for (const item of pair ? peers.filter(p => p !== selected) : selected.ranks) {
        const choice = node("button", "", caption(item));
        choice.type = "button";
        if (pair) {
          choice.replaceChildren(playerBadge(item));
          choice.setAttribute("aria-label", label(item));
        }
        choice.setAttribute("aria-pressed", String(item === current));
        choice.onclick = () => {
          if (pair) opponent = item;
          else metric = item;
          render(pair);
          picker.focus({preventScroll:true});
          explorer.scrollTop = 0;
        };
        grid.append(choice);
      }
      chart.replaceChildren();
      if (pair) {
        const head = node("div", "duel-head");
        head.append(playerBadge(selected), node("span", "", "VS"), playerBadge(opponent));
        chart.append(head);
        for (const a of selected.ranks) {
          const b = stat(opponent, a.key);
          const max = Math.max(a.raw, b?.raw || 0);
          const row = node("div", "duel-pair");
          row.append(duelValue(a, b), track(a.raw, max, "#1674db"),
            node("span", "", a.label), track(b?.raw || 0, max, "#da5269"), duelValue(b, a));
          if (row.firstElementChild.classList.contains("duel-winner")) outlineWinner(row.children[1]);
          if (row.lastElementChild.classList.contains("duel-winner")) outlineWinner(row.children[3]);
          chart.append(row);
        }
        return;
      }
      const rows = peers.map(p => ({p, m:stat(p, metric.key)})).filter(r => r.m)
        .sort((a,b) => a.m.rank - b.m.rank);
      const max = Math.max(...rows.map(r => r.m.raw));
      const legend = node("div", "duel-legend");
      legend.append(node("b", "", metric.label + " · " + (metric.tied ? "并列" : "") + "第 " + metric.rank + " 名"),
        node("span", "", "● 我方"), node("span", "", "● 对方"));
      chart.append(legend);
      for (const {p,m} of rows) {
        const row = node("button", "duel-row");
        row.type = "button";
        row.title = label(p);
        const hero = playerBadge(p);
        row.append(node("strong", "", m.rank), hero, track(m.raw, max, p.team === "我方" ? "#1674db" : "#da5269"),
          node("b", "", m.value));
        if (p === selected) {
          row.setAttribute("aria-current", "true");
          row.disabled = true;
        } else {
          row.title += " · 点击对比";
          row.onclick = () => { opponent = p; render(true); picker.focus(); };
        }
        chart.append(row);
      }
    }
    mode.onclick = () => render(false);
    versus.onclick = () => render(true);
    render(false);
  }

  function explore(region, identity, source) {
    dismiss();
    const rows = region.matches || [];
    const list = byId("explorerRows");
    list.replaceChildren();
    byId("explorerTitle").textContent = region.title;
    byId("mapViewer").classList.toggle("hidden", !region.mapId);
    explorer.showModal();
    explorer.scrollTop = 0;
    if (region.peers) return playerChart(list, region);
    if (region.globe) return showGlobe(list, region.globe);
    if (region.mapId) {
      const message = byId("mapMessage");
      message.textContent = "正在读取地图…";
      art.hidden = true;
      art.alt = region.title;
      art.onload = () => {
        art.hidden = false;
        message.textContent = "";
      };
      art.onerror = () => { message.textContent = "未找到这张地图的本地图片"; };
      art.src = "/ui/maps/" + encodeURIComponent(region.mapId);
    }
    if (rows.length) {
      const select = row => {
        explorer.close();
        openMatch(identity, row.id, source);
      };
      if (region.metrics?.length) return compareMatches(list, region, select);
      if (region.title === "总体数据") {
        const retry = node("button", "primary-button", "重新查询总结");
        retry.type = "button";
        retry.onclick = () => {
          explorer.close();
          form.requestSubmit();
        };
        list.append(node("p", "", "这份总结缺少单场统计，暂时无法排序。若重新查询后仍未更新，请重启网页服务并刷新页面。"), retry);
      }
      list.append(node("h4", "", "相关对局 · " + rows.length + " 场"));
      appendMatches(list, rows, select);
    }
  }

  function closeMatch() {
    if (!returnTo) return;
    dismiss();
    pending?.abort();
    const {button, scroll, top, left} = returnTo;
    returnTo = null;
    matchTabs.onclick = null;
    status.textContent = "";
    matchDetail.classList.add("hidden");
    matchList.classList.remove("hidden");
    matchPanel.classList.toggle("hidden", !isMatch());
    matchTools.replaceChildren();
    matchContent.replaceChildren();
    view.classList.remove("in-match");
    displayModule(isMatch() ? "matchNav" : isSummary() ? "todayNav" : "profileNav");
    result.scrollTo(left, top);
    window.scrollTo(0, scroll);
    button.focus({preventScroll:true});
  }
  byId("matchBack").onclick = closeMatch;

  function statLabel(label, src) {
    const text = node("span", "stat-label", label);
    if (src?.startsWith("data:image/png;base64,")) {
      const icon = new Image(18, 18);
      icon.alt = "";
      icon.src = src;
      text.prepend(icon);
    }
    return text;
  }

  function interactiveBoard(model) {
    const stat = (key, label) => statLabel(label, model.icons?.[model.columnIcons?.[key]]);
    const board = node("div", "live-board");
    const columns = {kill:"消灭", assist:"助攻", death:"阵亡", heroDamage:"伤害", cure:"治疗", resistDamage:"抵挡"};
    const extra = {finalHit:"最后一击", soloKills:"单独消灭", damageTaken:"承受伤害",
      healingTaken:"受到治疗", targetCompetingTime:"目标争夺时间（秒）"};
    const format = value => value == null ? "—" : value.toLocaleString("zh-CN");
    const score = model.score.every(v => v != null) ? model.score.join(" : ") + "　" : "";
    board.append(node("div", "live-meta", score + model.duration + "　·　点击列名排序，点击玩家展开详情"));
    model.teams.forEach((team, side) => {
      if (!team.length) return;
      const section = node("section", "live-team");
      section.dataset.side = side;
      const heading = node("div", "live-line live-head");
      heading.append(node("strong", "", (side ? "对方" : "我方") + " · " + team.length + " 人"));
      const body = node("div", "");
      const entries = team.map(player => {
        const row = node("div", "live-entry");
        const toggle = node("button", "live-line");
        toggle.type = "button";
        const name = node("span", "live-name");
        const badge = heroBadge(player.hero);
        badge.append(node("small", "", player.role));
        name.append(node("b", "", player.name + (player.focus ? " · 本人" : "")), badge);
        toggle.append(name);
        const detail = node("div", "live-extra");
        detail.hidden = true;
        const stats = player.stats;
        for (const key of Object.keys(columns)) {
          const value = stats[key];
          const best = key !== "death" && value > 0 && team.every(p => (p.stats[key] ?? 0) <= value);
          const cell = node("span", best ? "live-best" : "", format(value));
          if (best) cell.title = "队内最高";
          toggle.append(cell);
        }
        for (const [key, label] of Object.entries(extra)) {
          if (stats[key] != null) detail.append(stat(key, label + " " + format(stats[key])));
        }
        for (const key of ["heroDamage", "cure", "resistDamage"]) {
          if (team.some(p => p.stats[key] == null)) continue;
          const total = team.reduce((sum, p) => sum + p.stats[key], 0);
          if (total) detail.append(stat(key, columns[key] + "占比 " + (100 * stats[key] / total).toFixed(1) + "%"));
        }
        if (!detail.childElementCount) detail.textContent = "本场未提供额外统计";
        toggle.setAttribute("aria-expanded", "false");
        toggle.onclick = () => {
          detail.hidden = !detail.hidden;
          toggle.setAttribute("aria-expanded", String(!detail.hidden));
        };
        row.append(toggle, detail);
        body.append(row);
        return {row, stats};
      });
      let sortKey, direction;
      for (const [key, label] of Object.entries(columns)) {
        const button = node("button", "");
        button.append(stat(key, label));
        button.type = "button";
        button.onclick = () => {
          direction = sortKey === key ? -direction : -1;
          sortKey = key;
          for (const el of heading.querySelectorAll("button")) el.removeAttribute("data-order");
          button.dataset.order = direction === 1 ? "↑" : "↓";
          const sorted = [...entries].sort((a, b) => {
            const x = a.stats[key], y = b.stats[key];
            return x == null || y == null ? Number(x == null) - Number(y == null) : direction * (x - y);
          });
          body.replaceChildren(...sorted.map(item => item.row));
        };
        heading.append(button);
      }
      section.append(heading, body);
      board.append(section);
    });
    return board;
  }

  function interactiveHeroes(heroes, icons) {
    const panel = node("div", "live-personal");
    const choices = node("div", "live-choices");
    const search = node("input", "");
    search.type = "search";
    search.placeholder = "筛选统计指标";
    search.setAttribute("aria-label", search.placeholder);
    const grid = node("div", "live-metrics");
    let current;
    function filter() {
      grid.replaceChildren();
      for (const metric of current.metrics) {
        if (!metric.label.includes(search.value.trim())) continue;
        const tile = node("div", "");
        tile.append(statLabel(metric.label, icons?.[metric.icon]), node("b", "", metric.value_text));
        if (metric.avg_ratio != null) {
          const delta = (metric.avg_ratio - 1) * 100;
          const diff = node("small", "", "参考均值 " + metric.avg_text + " · " + (delta > 0 ? "+" : "") + delta.toFixed(1) + "%");
          if (Math.abs(delta) >= 0.05) diff.className = (metric.lowerIsBetter ? delta < 0 : delta > 0) ? "above" : "below";
          tile.append(diff);
        }
        grid.append(tile);
      }
      if (!grid.childElementCount) grid.append(node("p", "", current.metrics.length ? "没有匹配的指标" : "暂无可识别指标，请查看原图"));
    }
    search.oninput = filter;
    for (const hero of heroes) {
      const button = node("button", "");
      button.type = "button";
      button.append(heroBadge(hero.name));
      if (hero.seconds) button.append(node("small", "", Math.floor(hero.seconds / 60) + "分" + hero.seconds % 60 + "秒"));
      button.onclick = () => {
        current = hero;
        for (const el of choices.children) el.setAttribute("aria-pressed", String(el === button));
        filter();
      };
      choices.append(button);
    }
    choices.firstElementChild.click();
    panel.append(choices, search, grid);
    return panel;
  }

  function openMatch(identity, id, button) {
    dismiss();
    if (!identity) {
      status.textContent = "请先查询玩家，再打开对局";
      fields.player.focus();
      return;
    }
    returnTo = {button, scroll:window.scrollY, top:result.scrollTop, left:result.scrollLeft};
    byId("matchBack").textContent = "← 返回" + (isMatch() ? "对局列表" : isSummary() ? "总结" : "玩家资料");
    displayModule("matchNav");
    view.classList.add("in-match");
    matchPanel.classList.remove("hidden");
    matchList.classList.add("hidden");
    matchDetail.classList.remove("hidden");
    matchTabs.classList.add("hidden");
    byId("matchTitle").textContent = "单场对局";
    byId("matchMap").classList.add("hidden");
    matchContent.replaceChildren();
    window.scrollTo(0, 0);
    byId("matchBack").focus({preventScroll:true});
    fetchMatch(identity, {match_id:id}, data => {
      byId("matchTitle").textContent = data.map;
      byId("matchMap").classList.toggle("hidden", !data.mapId);
      byId("matchMap").onclick = () => explore({mapId:data.mapId, title:data.map});
      matchTabs.classList.remove("hidden");
      const review = node("div", "match-review");
      const generate = node("button", "primary-button", "生成锐评");
      const scores = data.scores;
      if (scores) {
        const grades = node("div", "review-grades");
        for (const [label, score] of [["抗压", scores.anti_pressure], ["团队协作", scores.teamwork],
                                      ["进攻", scores.aggressiveness], ["对局质量", scores.match_quality]]) {
          const tile = node("div", "");
          const meter = node("span", "");
          meter.style.width = Math.min(100, Math.max(0, score)) + "%";
          tile.className = score >= 70 ? "high" : score >= 40 ? "mid" : "low";
          tile.append(node("span", "", label), node("strong", "", String(score)), meter);
          grades.append(tile);
        }
        review.append(node("h4", "", "对局评分（本地统计）"), grades);
      }
      if (data.ai_ready === false) {
        review.append(node("p", "", "AI 锐评尚未启用。请在服务端配置 ANALYSIS_BASE_URL 和 ANALYSIS_API_KEY 后重启服务。"));
      } else {
        review.append(node("p", "", "生成时会将双方战绩和个人英雄统计发送给已配置的 AI 服务，玩家昵称会替换为代号。"), generate);
      }
      generate.onclick = async () => {
        generate.disabled = true;
        await fetchMatch(identity, {match_id:id, review:true}, response => {
          review.replaceChildren();
          for (const [title, text] of response.sections) {
            review.append(node("h4", "", title), node("p", "", text));
          }
          if (response.review) {
            data.review = response.review;
            if (matchContent.contains(review)) show("review");
          }
        });
        generate.disabled = false;
      };
      const model = data.interactive;
      const views = {
        board: model?.teams.some(team => team.length) && interactiveBoard(model),
        personal: model?.heroes.length && interactiveHeroes(model.heroes, model.icons),
        review,
      };
      function show(tab) {
        dismiss();
        matchTools.replaceChildren();
        for (const el of matchTabs.children) el.setAttribute("aria-pressed", String(el.dataset.tab === tab));
        if (tab === "review" && !data.review) {
          matchContent.replaceChildren(data.fight ? node("p", "", "角斗领域暂不支持 AI 锐评") : review);
        } else if (!data[tab]) {
          matchContent.replaceChildren(node("p", "", "本场未返回个人英雄数据"));
        } else {
          const canvas = node("div", "report-scroll");
          const sheet = node("div", "report-sheet");
          sheet.dataset.tab = tab;
          const image = new Image();
          image.alt = tab === "board" ? "双方单场战绩" : tab === "review" ? "AI 锐评战报" : "个人英雄数据";
          image.onload = () => {
            const regions = data.regions?.[tab] || [];
            const players = regions.filter(r => r.ranks?.length);
            for (const region of regions) {
              const peers = region.ranks?.length ? players.filter(p => p.round === region.round) : null;
              addRegion(sheet, image, peers ? {...region, peers, selected: region} : region, identity);
            }
          };
          image.src = data[tab];
          sheet.append(image);
          canvas.append(sheet);
          const zoom = node("button", "ghost-button", "放大");
          zoom.type = "button";
          zoom.onclick = () => {
            dismiss();
            const expanded = sheet.classList.toggle("expanded");
            zoom.textContent = expanded ? "适应宽度" : "放大";
            if (!expanded) canvas.scrollLeft = 0;
          };
          image.onclick = () => zoom.click();
          const outline = node("button", "ghost-button", "交互区域");
          outline.type = "button";
          outline.setAttribute("aria-pressed", "false");
          outline.onclick = () => outline.setAttribute("aria-pressed", String(sheet.classList.toggle("outline-regions")));
          if (tab !== "review") matchTools.append(outline);
          matchTools.append(zoom);
          if (views[tab]) {
            const label = tab === "board" ? "数据对比" : tab === "review" ? "文字版" : "指标列表";
            const toggle = node("button", "ghost-button", label);
            toggle.type = "button";
            toggle.onclick = () => {
              dismiss();
              const compare = !canvas.hidden;
              canvas.hidden = zoom.hidden = outline.hidden = compare;
              toggle.textContent = compare ? "返回战报" : label;
              if (compare) matchContent.append(views[tab]);
              else views[tab].remove();
            };
            matchTools.prepend(toggle);
          }
          matchContent.replaceChildren(canvas);
        }
      }
      matchTabs.onclick = event => {
        if (event.target.dataset.tab) show(event.target.dataset.tab);
      };
      show("board");
    });
  }

  function setReplayOpen(open) {
    replayOpen = open;
    view.classList.toggle("hidden", open);
    byId("replayPanel").classList.toggle("hidden", !open);
    window.replayPreview?.setActive(open && document.body.classList.contains("show-web"));
  }

  function selectReplay() {
    if (returnTo) closeMatch();
    setReplayOpen(true);
    displayModule("replayNav");
  }
  byId("replayNav").onclick = selectReplay;

  function selectModule(daily, match = false, rank = false, heroes = false) {
    if (returnTo) closeMatch();
    if (heroes && !cloud) { status.textContent = "英雄云图加载失败，请刷新页面"; return; }
    if (rank && !ranks) {
      status.textContent = "段位历史加载失败，请刷新页面。若仍失败，请重启本地网页服务。";
      return;
    }
    const nav = heroes ? "heroesNav" : rank ? "rankNav" : match ? "matchNav" : daily ? "todayNav" : "profileNav";
    if (replayOpen) {
      setReplayOpen(false);
      displayModule(nav);
      if (firstPreview) {
        firstPreview = false;
        if (nav === "profileNav") openProfile();
      }
    }
    if (isSummary() === daily && isMatch() === match && isRank() === rank && isCloud() === heroes) return;
    ++listVersion;
    clearProfile();
    lastPreview = null;
    moduleId = view.dataset.previewModule = heroes ? "dashen-hero-treemap" : rank ? "dashen-rank-history" : match ? "dashen-match" : daily ? "dashen-summary-today" : "dashen-profile";
    ranks?.configure(rank, moduleDefaults(moduleId));
    if (!match && peerType.value === "sameplay_token") resetPeer();
    matchFilters.disabled = !match;
    matchFilters.classList.toggle("hidden", !match);
    displayModule(nav);
    periods.classList.toggle("hidden", !daily);
    setPeriod("today");
    const custom = daily || match || rank;
    byId("sampleButton").classList.toggle("hidden", custom || heroes);
    for (const input of [fields.season, fields.mode, fields.previous]) {
      input.disabled = custom;
      (input.closest("label") || input).classList.toggle("hidden", custom);
    }
    cloud?.configure(heroes, moduleDefaults(moduleId));
    if (heroes && cloud.mini) {
      if (fields.target.value !== "bnet_id") {
        fields.target.value = "bnet_id";
        fields.target.onchange();
      }
    } else if (match || rank || heroes) {
      if (!localOption.hidden && !fields.player.value && !isStored()) {
        fields.target.value = "stored";
        fields.target.onchange();
      } else if (isStored() && !saved.value) listAccounts();
    } else openProfile();
  }
  byId("heroesNav").onclick = () => selectModule(false, false, false, true);
  byId("rankNav").onclick = () => selectModule(false, false, true);
  byId("matchNav").onclick = () => selectModule(false, true);
  byId("profileNav").onclick = () => selectModule(false);
  byId("todayNav").onclick = () => selectModule(true);
  function clearProfile() {
    resetMatch();
    ++revision;
    pending?.abort();
    dismiss();
    controls.classList.add("hidden");
    result.replaceChildren();
    status.textContent = "";
  }
  saved.onchange = () => { clearProfile(); updateStored(); restorePreview(); };
  fields.target.onchange = () => {
    clearProfile();
    fields.player.disabled = isStored();
    fields.player.classList.toggle("hidden", isStored());
    byId("savedControls").classList.toggle("hidden", !isStored());
    saved.replaceChildren();
    updateStored();
    if (isStored()) listAccounts();
    fields.player.value = "";
    const secret = fields.target.value === "customer_token";
    fields.player.type = secret ? "password" : "text";
    fields.player.placeholder = secret ? "customer_token" : "Player#12345";
    if (!isStored()) restorePreview();
  };

  function node(tag, className, text) {
    const el = document.createElement(tag);
    el.className = className;
    if (text != null) el.textContent = text;
    return el;
  }

  const tip = byId("sheetTip");
  const controls = byId("sheetControls");
  let pinned = null;
  let active = null;
  let zoom = 1;

  function dismiss() {
    pinned?.setAttribute("aria-pressed", "false");
    pinned = active = null;
    tip.classList.add("hidden");
  }

  function positionTip() {
    if (!active) return;
    const rect = active.getBoundingClientRect();
    const viewport = (active.closest(".report-scroll") || result).getBoundingClientRect();
    const top = document.querySelector(".sidebar").getBoundingClientRect();
    const edge = top.width >= innerWidth - 20 ? top.bottom + 6 : 8;
    const visible = rect.right > viewport.left && rect.left < viewport.right &&
      rect.bottom > Math.max(viewport.top, edge) && rect.top < Math.min(viewport.bottom, innerHeight);
    tip.classList.toggle("hidden", !visible);
    if (!visible) return;
    const x = rect.left + (rect.width - tip.offsetWidth) / 2;
    const y = rect.bottom + tip.offsetHeight + 14 < innerHeight
      ? rect.bottom + 8 : rect.top - tip.offsetHeight - 8;
    tip.style.left = Math.max(8, Math.min(x, innerWidth - tip.offsetWidth - 8)) + "px";
    const topY = y < edge ? rect.top - tip.offsetHeight / 2 : y;
    tip.style.top = Math.max(edge, Math.min(topY, innerHeight - tip.offsetHeight - 8)) + "px";
  }

  function regionAction(region) {
    if (region.peers) return "查看图表对比";
    if (region.globe) return "旋转地球";
    if (region.metrics) return "按" + (region.selectedMetric || "指标") + "排序";
    if (region.mapId) return "查看地图";
    if (region.matches?.length) return "查看 " + region.matches.length + " 场对局";
    return region.fields["对局编号"] ? "查看对局" : "";
  }

  function reveal(button, region) {
    if (pinned && pinned !== button) return;
    active = button;
    const action = regionAction(region);
    tip.classList.toggle("perk-tip", !!region.perk);
    tip.replaceChildren(node("strong", "", region.title + (action ? " · 点击" + action : "")));
    for (const [key, value] of Object.entries(region.fields)) {
      const text = key === "开始时间" ? new Date(value * 1000).toLocaleString("zh-CN") : value;
      tip.append(node("span", "", key), node("b", "", text));
    }
    positionTip();
  }

  function addHeroPanel(sheet, image, region) {
    const {boards, ink, accent} = region.heroPanel;
    // Older cached previews also contain name-only placeholders.
    const rows = region.heroPanel.rows.filter(hero => hero.games > 0 || hero.seconds > 0);
    const panel = node("section", "profile-roster");
    panel.setAttribute("aria-label", region.title);
    placeRegion(panel, image, region.box);
    panel.style.setProperty("--roster-ink", ink.join(","));
    panel.style.setProperty("--roster-accent", accent.join(","));
    const tabs = node("div", "roster-tabs");
    const list = node("div", "roster-scroll");
    const gallery = new Map((window.__OVERSTATS_UI_BOOTSTRAP__?.matchGallery?.hero || [])
      .map(hero => [hero.name, hero.image]));
    const highest = Math.max(1, ...rows.map(hero => hero.seconds || 0));
    const offsets = [0, 0];
    let selected = 0;

    function portrait(name) {
      const icon = new Image();
      icon.alt = "";
      icon.loading = "lazy";
      icon.draggable = false;
      icon.className = "roster-portrait";
      icon.onerror = () => icon.replaceWith(node("span", "roster-portrait", name.slice(0, 1)));
      icon.src = gallery.get(name) || "/ui/heroes/" + encodeURIComponent(name);
      return icon;
    }

    function timeLabel(seconds) {
      const minutes = Math.floor(seconds / 60);
      if (!minutes) return seconds ? seconds + "秒" : "0分";
      return minutes < 60 ? minutes + "分" : Math.floor(minutes / 60) + "时" + minutes % 60 + "分";
    }

    function heroRow(hero) {
      const button = node("button", "roster-row");
      const ranks = boards.filter(item => item.name === hero.name);
      const fields = {};
      button.append(portrait(hero.name), node("b", "roster-name", hero.name));
      button.style.setProperty("--hero-color", hero.color.join(","));
      button.style.setProperty("--usage", 100 * hero.seconds / highest + "%");
      fields["英雄等级"] = hero.level || "—";
      fields["使用时长"] = timeLabel(hero.seconds);
      if (hero.games) {
        fields["场均使用时长"] = timeLabel(Math.round(hero.seconds / hero.games));
        fields["胜场"] = hero.wins + " / " + hero.games;
        fields["胜率"] = hero.rate + "%";
      }
      const tier = node("span", "roster-tier");
      if (hero.tier && hero.division) {
        const icon = new Image();
        icon.alt = "段位";
        icon.src = "/ui/ranks/" + hero.tier + ".png";
        icon.onerror = () => icon.remove();
        tier.append(icon, String(hero.division));
      }
      button.append(node("span", "", hero.level ? hero.level + "级" : "—"),
        node("span", "", hero.games + "场"), node("span", "", hero.games ? hero.rate + "%" : "—"),
        tier, node("b", "roster-time", fields["使用时长"]));
      if (ranks.length) {
        fields["地区排名"] = ranks.map(r => r.queue + " " + r.province + " #" + r.rank).join(" · ");
        button.querySelector(".roster-name").append(node("small", "", "#" + ranks[0].rank));
      }
      bindRegion(button, {title:hero.name, fields});
      return button;
    }

    function rankRow(entry) {
      const button = node("button", "roster-row roster-rank");
      button.append(portrait(entry.name), node("b", "roster-name", entry.name),
        node("span", "", entry.queue), node("span", "", entry.province || "—"),
        node("b", "roster-place", "#" + entry.rank));
      bindRegion(button, {title:entry.name, fields:{"队列":entry.queue, "地区":entry.province || "—", "排名":entry.rank}});
      return button;
    }

    function show(index) {
      dismiss();
      offsets[selected] = list.scrollTop;
      selected = index;
      Array.from(tabs.children).forEach((btn, i) => btn.setAttribute("aria-pressed", String(i === index)));
      const items = index ? boards : rows;
      list.replaceChildren(...items.map(index ? rankRow : heroRow));
      if (!items.length) list.append(node("p", "roster-empty", index ? "本赛季暂无地区排名" : "暂无英雄数据"));
      list.scrollTop = offsets[index];
    }

    ["已出场 " + rows.length, "地区榜 " + boards.length].forEach((label, i) => {
      const tab = node("button", "", label);
      tab.type = "button";
      tab.onclick = () => show(i);
      tabs.append(tab);
    });
    list.onscroll = () => { if (active && list.contains(active)) dismiss(); };
    panel.append(tabs, list);
    sheet.append(panel);
    show(0);
  }

  function placeRegion(element, image, [x, y, w, h]) {
    Object.assign(element.style, {
      left: x / image.naturalWidth * 100 + "%", width: w / image.naturalWidth * 100 + "%",
      top: y / image.naturalHeight * 100 + "%", height: h / image.naturalHeight * 100 + "%",
    });
  }

  function addRegion(sheet, image, region, identity) {
    if (region.heroPanel) return addHeroPanel(sheet, image, region);
    const button = node("button", "sheet-region");
    if (region.playerName) button.classList.add("player-region");
    if (region.perk && sheet.dataset.tab === "board") button.classList.add("board-perk");
    placeRegion(button, image, region.box);
    bindRegion(button, region, identity);
    sheet.append(button);
  }

  function bindRegion(button, region, identity) {
    button.type = "button";
    const matchId = region.fields["对局编号"];
    const action = regionAction(region);
    if (action || !button.textContent) button.setAttribute("aria-label", region.title + (action ? "，" + action : ""));
    if (region.peers || region.globe || region.mapId || region.matches?.length) button.setAttribute("aria-haspopup", "dialog");
    button.setAttribute("aria-pressed", "false");
    button.setAttribute("aria-describedby", "sheetTip");
    button.onpointerenter = event => {
      if (event.pointerType !== "touch") reveal(button, region);
    };
    button.onfocus = () => {
      if (button.matches(":focus-visible")) {
        dismiss();
        reveal(button, region);
      }
    };
    button.onblur = button.onpointerleave = () => {
      if (!pinned && active === button) dismiss();
    };
    button.onclick = () => {
      if (region.peers || region.globe || region.mapId || region.matches?.length) return explore(region, identity, button);
      if (matchId) return openMatch(identity, String(matchId), button);
      const toggle = pinned === button;
      dismiss();
      if (toggle) return;
      pinned = button;
      button.setAttribute("aria-pressed", "true");
      reveal(button, region);
    };
  }

  function scale(next) {
    zoom = Math.max(1, Math.min(5, next));
    result.firstElementChild.style.width = zoom * 100 + "%";
    byId("zoomOut").disabled = zoom <= 1;
    byId("zoomIn").disabled = zoom >= 5;
    byId("fitSheet").textContent = zoom === 1 ? "适应宽度" : Math.round(zoom * 100) + "%";
    positionTip();
  }

  byId("zoomIn").onclick = () => scale(zoom + .5);
  byId("zoomOut").onclick = () => scale(zoom - .5);
  byId("fitSheet").onclick = () => scale(1);
  byId("highlight").onclick = event => {
    event.currentTarget.setAttribute("aria-pressed", String(result.classList.toggle("outline-regions")));
  };
  window.addEventListener("scroll", positionTip, true);
  window.addEventListener("resize", positionTip);
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") dismiss();
  });
  document.addEventListener("pointerdown", event => {
    if (!event.target.closest(".sheet-region, .sheet-controls, .roster-row")) dismiss();
  });

  function showProgress(request, cached) {
    const progress = byId("queryProgress");
    const stage = byId("queryStage");
    const track = progress.querySelector(".query-track");
    track.removeAttribute("aria-valuenow");
    track.style.removeProperty("--stage-width");
    const started = performance.now();
    const tick = () => {
      const seconds = Math.floor((performance.now() - started) / 1000);
      byId("queryElapsed").textContent = Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
    };
    const timer = setInterval(tick, 1000);
    tick();
    stage.textContent = cached ? "正在读取缓存…" : "正在发送请求…";
    progress.classList.remove("hidden");
    result.setAttribute("aria-busy", "true");
    function finish() {
      clearInterval(timer);
      if (pending !== request) return;
      progress.classList.add("hidden");
      result.removeAttribute("aria-busy");
    }
    request.signal.addEventListener("abort", finish, {once:true});
    return finish;
  }

  async function readPreview(response, signal) {
    const type = response.headers.get("Content-Type") || "";
    if (type.includes("application/json")) return response.json();
    if (!type.includes("application/x-ndjson")) throw new Error("请连接完整的 Overstats 服务后查询");
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    try {
      while (!signal.aborted) {
        const {value, done} = await reader.read();
        if (done || signal.aborted) break;
        buffer += value;
        let end;
        while ((end = buffer.indexOf("\n")) !== -1) {
          const item = JSON.parse(buffer.slice(0, end));
          buffer = buffer.slice(end + 1);
          if (!item.stage) return item;
          const track = document.querySelector("#queryProgress .query-track");
          if (item.step) {
            track.setAttribute("aria-valuenow", item.step);
            track.style.setProperty("--stage-width", (item.step * 10) + "%");
          }
          byId("queryStage").textContent = item.stage === "receiving" ? "正在接收结果…" : item.stage + "…";
        }
      }
      throw new Error("查询连接已中断");
    } finally {
      reader.releaseLock();
    }
  }

  async function loadSheet(payload, cached = null) {
    ++revision;
    pending?.abort();
    const request = pending = new AbortController();
    dismiss();
    status.textContent = "";
    const finishProgress = showProgress(request, cached);
    try {
      let data = cached;
      if (!data) {
        const local = Boolean(payload?.action);
        const response = await fetch(local ? "/ui/local-profile" : isSummary() ? "/ui/today" : payload ? "/ui/profile" : "/ui/profile/sample", {
          signal: request.signal,
          ...(payload ? {method:"POST", headers:{...(local ? localHeaders : {"Content-Type":"application/json"}), Accept:"application/x-ndjson",
            ...(historySwitch.checked ? {"X-Preview-History":historyId} : {})},
            body:JSON.stringify(payload)} : {}),
        });
        data = await readPreview(response, request.signal);
        if (!response.ok || !data.ok || !data.image) throw new Error(data.message || "未获取到玩家资料");
      }
      const image = new Image();
      if (request.signal.aborted) return;
      const track = document.querySelector("#queryProgress .query-track");
      track.setAttribute("aria-valuenow", "10");
      track.style.setProperty("--stage-width", "100%");
      byId("queryStage").textContent = "正在显示预览…";
      image.alt = view.querySelector("h2").textContent;
      image.src = "data:image/png;base64," + data.image;
      await image.decode();
      if (request.signal.aborted) return;
      const sheet = node("div", "profile-sheet");
      sheet.append(image);
      const source = payload || (cached?.target === "stored" ? {account:saved.value}
        : cached?.player ? {bnet_id:cached.player} : null);
      const identity = source?.account ? {account:source.account}
        : source?.bnet_id ? {bnet_id:source.bnet_id}
        : source?.customer_token ? {customer_token:source.customer_token} : null;
      for (const region of data.regions) {
        addRegion(sheet, image, region, identity);
        for (const metric of region.metrics || []) {
          addRegion(sheet, image, {...region, box:metric.box, selectedMetric:metric.label}, identity);
        }
      }
      result.replaceChildren(sheet);
      result.scrollTo(0, 0);
      if (payload) {
        lastPreview = {
          image: data.image, regions: data.regions, time: Date.now(),
          target: fields.target.value, player: payload.bnet_id,
          owner: payload.account ? saved.selectedOptions[0].dataset.owner : undefined,
          scope: payload.scope, date: payload.date, end_date: payload.end_date,
          season: payload.season, mode: payload.mode, previous: payload.include_previous_season,
        };
        previewStore(moduleId, "put", lastPreview).catch(() => {
          if (result.contains(sheet)) status.textContent = "浏览器存储不可用，仅在当前页面保留结果";
        });
      }
      byId("clearPreview").classList.toggle("hidden", !lastPreview);
      byId("sheetLabel").textContent = cached ? "上次查询 " + new Date(cached.time).toLocaleString("zh-CN")
        : payload ? "" : "示例数据";
      controls.classList.remove("hidden");
      const hasMetrics = data.regions.some(region => region.metrics?.length);
      status.textContent = isSummary() && !hasMetrics
        ? (cached ? "请重新查询总结，启用总体数据排序和进度条。"
          : "服务未返回单场统计，请重启网页服务并刷新页面后重新查询。") : "";
      if (moduleId === "dashen-profile" && !data.regions.some(region => region.heroPanel)) {
        status.textContent = cached ? "请重新查询玩家资料，查看出场英雄和地区榜。" : "请重启网页服务后重新查询，查看出场英雄和地区榜。";
      }
      scale(result.clientWidth ? Math.min(5, Math.max(1, 1100 / result.clientWidth)) : 1);
    } catch (error) {
      if (!request.signal.aborted) status.textContent = error.message;
    } finally {
      finishProgress();
      if (settings.open && pending === request) refreshHistory();
      if (pending === request) pending = null;
    }
  }

  async function loadInteractiveStats(identity, renderer, title) {
    clearProfile();
    const request = pending = new AbortController();
    const finish = showProgress(request, false);
    byId("queryStage").textContent = "正在查询" + title + "…";
    try {
      await renderer.load(identity, request.signal, async response => {
        const data = await readPreview(response, request.signal);
        if (!request.signal.aborted && data.ok) {
          const track = byId("queryProgress").querySelector(".query-track");
          track.setAttribute("aria-valuenow", "10");
          track.style.setProperty("--stage-width", "100%");
          byId("queryStage").textContent = "正在绘制" + title + "…";
        }
        return data;
      });
    } catch (error) {
      if (!request.signal.aborted) status.textContent = error.message;
    } finally {
      finish();
      if (pending === request) pending = null;
    }
  }

  byId("sampleButton").onclick = () => loadSheet();
  byId("clearPreview").onclick = () => {
    clearProfile();
    forgetPreview();
  };
  form.onsubmit = event => {
    event.preventDefault();
    const target = fields.player.value.trim();
    if (isStored() && !saved.value) return;
    if (!isStored() && !target) return fields.player.focus();
    const key = fields.target.value;
    const identity = isStored() ? {action:isSummary() ? "today" : "profile", account:saved.value}
      : {[key]: key === "bnet_id" ? target.replace(/＃/g, "#") : target};
    if (isCloud()) return loadInteractiveStats(identity, cloud, "英雄云图");
    if (isRank()) return loadInteractiveStats(identity, ranks, "段位历史");
    if (isMatch()) return recentMatches(isStored() ? {account:saved.value} : identity);
    if (isSummary()) return loadSheet({...identity, scope, ...(scope === "date" ? {date:dateInput.value, end_date:endInput.value || undefined} : {})});
    const payload = {...identity,
      include_previous_season: fields.previous.checked, mode: fields.mode.value};
    if (fields.season.value) payload.season = Number(fields.season.value);
    loadSheet(payload);
  };
  function applyPreviewRoute() {
    const route = location.hash;
    if (!route) return switchMode(false);
    if (route === "#replay") {
      selectReplay();
      return switchMode(true);
    }
    if (!["#profile", "#today", "#match", "#rank", "#heroes"].includes(route)) return;
    switchMode(true);
    selectModule(route === "#today", route === "#match", route === "#rank", route === "#heroes");
  }
  window.addEventListener("hashchange", applyPreviewRoute);
  applyPreviewRoute();
})();

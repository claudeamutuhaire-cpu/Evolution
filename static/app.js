const $ = (selector) => document.querySelector(selector);
const conversation = $("#conversation");
const input = $("#message");
const HISTORY_KEY = "hunt-ai-v3-go-history";
const AUTO_SPEAK_KEY = "hunt-ai-auto-speak";
const AUTO_SEND_KEY = "hunt-ai-auto-send-voice";
const WELCOME_KEY = "hunt-ai-startup-welcome";
const NOTIFICATIONS_KEY = "hunt-ai-reminder-notifications";
const DISMISSED_REMINDERS_KEY = "hunt-ai-dismissed-reminders";
const NOTIFIED_REMINDERS_KEY = "hunt-ai-notified-reminders";
let history = [];
let lastAssistantReply = "";
let toastTimer;
let voiceCapabilities = { tts: false, speech_to_text: false };
let speechBusy = false;
let listening = false;
let welcomedThisPage = false;
const dismissedReminders = new Set();
const notifiedReminders = new Set();
const shownNotifications = new Map();

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  let data;
  try { data = await response.json(); } catch { data = {}; }
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
  return data;
}

function toast(message) {
  const node = $("#toast");
  node.textContent = message;
  node.classList.add("visible");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.remove("visible"), 3200);
}

function addMessage(role, text, meta = "", persist = true) {
  const article = document.createElement("article");
  article.className = `message ${role}`;
  article.textContent = text;
  if (meta) {
    const label = document.createElement("span");
    label.className = "message-meta";
    label.textContent = meta;
    article.append(label);
  }
  conversation.append(article);
  if (persist) {
    history.push({ role, text, meta });
    history = history.slice(-80);
    try { localStorage.setItem(HISTORY_KEY, JSON.stringify(history)); }
    catch { toast("This browser could not persist conversation history."); }
  }
  article.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function restoreHistory() {
  try {
    const stored = JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
    if (!Array.isArray(stored)) throw new Error("Invalid saved history.");
    history = stored.filter((item) =>
      item && (item.role === "user" || item.role === "assistant")
      && typeof item.text === "string" && item.text.length <= 20000
      && (item.meta === undefined || typeof item.meta === "string")
    ).slice(-80);
    history.forEach((item) => addMessage(item.role, item.text, item.meta || "", false));
    lastAssistantReply = [...history].reverse().find((item) => item.role === "assistant")?.text || "";
    if (history.length) $("#welcome").hidden = true;
  } catch {
    history = [];
    toast("Saved conversation history was invalid; it was not loaded.");
  }
}

async function resolvePendingTool(result) {
  const pending = result.pending_tool;
  const details = JSON.stringify(pending.arguments, null, 2);
  const approved = confirm(
    `${pending.provider} requested the local tool "${pending.name}".\n\n`
    + `Arguments:\n${details}\n\n`
    + "This runs locally, then shares the tool result with that provider. Continue?",
  );
  if (!approved) {
    await api("/api/tools/cancel", {
      method: "POST",
      body: JSON.stringify({ id: pending.id }),
    });
    return {
      reply: "I did not run the requested tool.",
      mode: "tool",
      provider: pending.provider,
    };
  }
  return api("/api/tools/confirm", {
    method: "POST",
    body: JSON.stringify({ id: pending.id }),
  });
}

async function sendMessage(text = input.value) {
  const message = text.trim();
  if (!message) return;
  $("#welcome").hidden = true;
  addMessage("user", message);
  input.value = "";
  $("#send").disabled = true;
  try {
    let result = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({ message, use_online: $("#online-toggle").checked }),
    });
    if (result.pending_tool) result = await resolvePendingTool(result);
    lastAssistantReply = result.reply;
    const names = { rules: "Local rules", local_model: "Local model", provider: "Online provider" };
    const toolFeedback = result.tool_result
      ? `\n\nTool result: ${JSON.stringify(result.tool_result)}`
      : "";
    addMessage("assistant", `${result.reply}${toolFeedback}`, `${names[result.mode] || result.mode} · ${result.provider || "unknown"} · ${result.intent || "tool"}`);
    if ($("#auto-speak").checked) {
      if (voiceCapabilities.tts) await speakText(result.reply);
      else toast("Auto-speak is on, but Termux:API speech output is unavailable.");
    }
  } catch (error) {
    addMessage("assistant", error.message, "Request error");
  } finally {
    $("#send").disabled = false;
    input.focus();
  }
}

async function loadStatus() {
  try {
    const status = await api("/api/status");
    const chip = $("#connection");
    chip.classList.toggle("online", status.online_enabled);
    chip.innerHTML = `<i></i>${status.online_enabled ? "Online enabled" : "Offline ready"}`;
    $("#online-toggle").checked = status.online_enabled;
    const activeProviders = status.providers_configured || [];
    $("#brain-status").textContent = status.local_model_enabled
      ? "Local model"
      : activeProviders.length
        ? `Online ready · ${activeProviders.join(", ")}`
        : "Offline brain";
    $("#mode-note").textContent = status.local_model_enabled
      ? "Local model configured"
      : activeProviders.length
        ? "Free-reviewed providers · opt-in only"
        : "No model configured";
    const providers = status.providers || [];
    $("#provider-status").textContent = providers.length
      ? providers.map((provider) => {
        const state = provider.credentials_rejected
          ? "credentials rejected · restart after correcting the key"
          : provider.free_eligible
            ? (provider.key_configured ? "ready" : "key missing")
            : provider.free_review;
        return `${provider.name} (${provider.model || "model unset"}): ${state}`;
      }).join(" · ")
      : "No cloud providers configured.";
    const env = status.environment;
    const apis = Object.entries(status.tools.termux_api)
      .filter(([, available]) => available)
      .map(([command]) => command.replace("termux-", ""));
    $("#diagnostics").textContent = `${env.environment} · Python ${env.python} · ${env.architecture} · RAM ${env.mem_total || "unknown"} · APIs: ${apis.join(", ") || "none detected"} · Phone hardware ${env.phone_hardware_tested ? "tested" : "not tested"}`;
    $("#workspace-path").textContent = status.tools.workspace;
    voiceCapabilities = status.voice || voiceCapabilities;
    const select = $("#task-select");
    select.replaceChildren(...Object.entries(status.tools.allowed_tasks).map(([key, title]) => {
      const option = document.createElement("option");
      option.value = key;
      option.textContent = title;
      return option;
    }));
    await loadFiles();
    await loadMemories();
    await loadPreferences();
    await loadTasks();
    maybeWelcome();
  } catch (error) {
    toast(error.message);
  }
}

async function loadFiles() {
  try {
    const result = await api("/api/workspace/files");
    const select = $("#file-list");
    select.replaceChildren(new Option("Choose a workspace file", ""));
    result.files.forEach((name) => select.add(new Option(name, name)));
  } catch (error) { toast(error.message); }
}

async function loadPreferences() {
  const { preferences } = await api("/api/preferences");
  $("#pref-assistant-name").value = preferences.assistant_name || "";
  $("#pref-address").value = preferences.preferred_address || "";
  $("#pref-style").value = preferences.response_style || "";
  $("#pref-languages").value = preferences.languages || "";
}

async function loadTasks() {
  try {
    const result = await api("/api/tasks");
    const list = $("#task-list");
    list.replaceChildren();
    const tasks = result.tasks || [];
    tasks.forEach((task) => {
      const item = document.createElement("li");
      const text = document.createElement("span");
      const due = task.due_at ? ` · ${new Date(task.due_at).toLocaleString()}` : "";
      text.textContent = `${task.completed ? "Completed: " : ""}${task.text}${due}`;
      const actions = document.createElement("span");
      actions.className = "memory-actions";
      if (!task.completed) {
        if (task.due_at && new Date(task.due_at).getTime() <= Date.now()) {
          const dismiss = document.createElement("button");
          dismiss.type = "button";
          dismiss.textContent = "Dismiss";
          dismiss.addEventListener("click", () => {
            dismissedReminders.add(task.id);
            shownNotifications.get(task.id)?.close();
            shownNotifications.delete(task.id);
            storeUiSetting(DISMISSED_REMINDERS_KEY, JSON.stringify([...dismissedReminders]));
            item.remove();
          });
          actions.append(dismiss);
        }
        const complete = document.createElement("button");
        complete.type = "button";
        complete.textContent = "Complete";
        complete.addEventListener("click", async () => {
          try {
            await api(`/api/tasks/${encodeURIComponent(task.id)}`, {
              method: "PATCH", body: JSON.stringify({ completed: true }),
            });
            await loadTasks();
          } catch (error) { toast(error.message); }
        });
        actions.append(complete);
      }
      item.append(text, actions);
      list.append(item);
    });
    if (!tasks.length) list.innerHTML = '<li class="muted">No saved tasks.</li>';
    $("#reminder-state").textContent = $("#notifications-enabled").checked
      ? "Notifications enabled"
      : "Reminders off";
    checkReminders(tasks);
    maybeWelcome(tasks);
  } catch (error) { toast(error.message); }
}

function maybeWelcome(tasks = []) {
  if (welcomedThisPage || !$("#welcome-enabled").checked) return;
  welcomedThisPage = true;
  const due = tasks.filter((task) => !task.completed && task.due_at
    && new Date(task.due_at).getTime() <= Date.now());
  const text = due.length
    ? `Welcome back. You saved ${due.length} reminder${due.length === 1 ? "" : "s"} that may be due:\n${due.map((task) => `- ${task.text}`).join("\n")}`
    : "Welcome back. Your saved tasks are available below.";
  addMessage("assistant", text, "Private startup welcome");
  if ($("#auto-speak").checked && voiceCapabilities.tts) speakText(text);
}

function checkReminders(tasks) {
  if (!$("#notifications-enabled").checked || !("Notification" in window)
      || Notification.permission !== "granted") return;
  tasks.filter((task) => !task.completed && task.due_at
    && !dismissedReminders.has(task.id)
    && new Date(task.due_at).getTime() <= Date.now()
    && !notifiedReminders.has(task.id))
    .forEach((task) => {
      try {
        const notification = new Notification("HUNT-AI reminder", { body: task.text, tag: task.id });
        shownNotifications.set(task.id, notification);
        notifiedReminders.add(task.id);
        storeUiSetting(NOTIFIED_REMINDERS_KEY, JSON.stringify([...notifiedReminders]));
      } catch (error) { toast(`Reminder notification failed: ${error.message}`); }
    });
}

async function speakText(text) {
  if (speechBusy) {
    toast("Speech is already in progress.");
    return;
  }
  speechBusy = true;
  $("#voice-speak").disabled = true;
  $("#voice-state").textContent = "Speaking…";
  try {
    await api("/api/voice/speak", { method: "POST", body: JSON.stringify({ text }) });
    $("#voice-state").textContent = "Speech finished.";
  } catch (error) {
    $("#voice-state").textContent = `Speech error: ${error.message}`;
    toast(error.message);
  } finally {
    speechBusy = false;
    $("#voice-speak").disabled = false;
  }
}

async function loadMemories() {
  try {
    const result = await api("/api/memory");
    const list = $("#memory-list");
    list.replaceChildren();
    result.facts.forEach((fact) => {
      const item = document.createElement("li");
      const text = document.createElement("span");
      text.textContent = fact.text;
      const actions = document.createElement("span");
      actions.className = "memory-actions";
      const edit = document.createElement("button");
      edit.type = "button";
      edit.textContent = "Correct";
      edit.addEventListener("click", async () => {
        const replacement = prompt("Correct this memory:", fact.text);
        if (replacement === null || !replacement.trim()) return;
        if (!confirm("Save the corrected memory locally?")) return;
        try {
          await api(`/api/memory/${encodeURIComponent(fact.id)}`, {
            method: "PATCH",
            body: JSON.stringify({ text: replacement, confirm: true }),
          });
          await loadMemories();
          toast("Memory corrected.");
        } catch (error) { toast(error.message); }
      });
      const forget = document.createElement("button");
      forget.type = "button";
      forget.textContent = "Forget";
      forget.addEventListener("click", async () => {
        if (!confirm("Forget this saved memory?")) return;
        try {
          await api(`/api/memory/${encodeURIComponent(fact.id)}`, {
            method: "DELETE", body: JSON.stringify({ confirm: true }),
          });
          await loadMemories();
        } catch (error) { toast(error.message); }
      });
      actions.append(edit, forget);
      item.append(text, actions);
      list.append(item);
    });
    if (!result.facts.length) list.innerHTML = '<li class="muted">No saved facts. You choose what HUNT remembers.</li>';
    const summaries = $("#summary-list");
    summaries.replaceChildren();
    result.summaries.forEach((summary) => {
      const item = document.createElement("li");
      const text = document.createElement("span");
      text.textContent = summary.text;
      const forget = document.createElement("button");
      forget.type = "button";
      forget.textContent = "Forget";
      forget.addEventListener("click", async () => {
        if (!confirm("Forget this saved conversation summary?")) return;
        try {
          await api(`/api/memory/${encodeURIComponent(summary.id)}`, {
            method: "DELETE", body: JSON.stringify({ confirm: true }),
          });
          await loadMemories();
        } catch (error) { toast(error.message); }
      });
      item.append(text, forget);
      summaries.append(item);
    });
  } catch (error) { toast(error.message); }
}

$("#send").addEventListener("click", () => sendMessage());
input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    sendMessage();
  }
});
document.querySelectorAll(".suggestion").forEach((button) => {
  button.addEventListener("click", () => sendMessage(button.dataset.prompt));
});
$("#settings-open").addEventListener("click", () => $("#settings-dialog").showModal());
$("#history-clear").addEventListener("click", () => {
  if (!confirm("Clear this browser's saved conversation history? Local memories will remain.")) return;
  history = [];
  conversation.replaceChildren();
  $("#welcome").hidden = false;
  localStorage.removeItem(HISTORY_KEY);
});
$("#online-toggle").addEventListener("change", async (event) => {
  try {
    await api("/api/settings/online", {
      method: "POST", body: JSON.stringify({ enabled: event.target.checked }),
    });
    toast(event.target.checked ? "Online requests enabled for this session." : "Offline mode enabled.");
    await loadStatus();
  } catch (error) {
    event.target.checked = !event.target.checked;
    toast(error.message);
  }
});
$("#memory-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("/api/memory", {
      method: "POST", body: JSON.stringify({ text: $("#memory-input").value }),
    });
    $("#memory-input").value = "";
    await loadMemories();
    toast("Saved locally.");
  } catch (error) { toast(error.message); }
});
$("#memory-refresh").addEventListener("click", loadMemories);
$("#preferences-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("/api/preferences", {
      method: "PUT",
      body: JSON.stringify({
        assistant_name: $("#pref-assistant-name").value,
        preferred_address: $("#pref-address").value,
        response_style: $("#pref-style").value,
        languages: $("#pref-languages").value,
      }),
    });
    toast("Assistant preferences saved locally.");
  } catch (error) { toast(error.message); }
});
$("#summarize-conversation").addEventListener("click", async () => {
  const messages = [...conversation.querySelectorAll(".message")].map((node) => {
    const role = node.classList.contains("user") ? "User" : "HUNT-AI";
    return `${role}: ${node.firstChild?.textContent || ""}`;
  }).filter((line) => !line.endsWith(": "));
  if (!messages.length) return toast("There is no conversation to summarize.");
  if (!confirm("Save an extractive summary of this conversation to local memory?")) return;
  try {
    await api("/api/memory/summarize", {
      method: "POST",
      body: JSON.stringify({ conversation: messages.join("\n") }),
    });
    await loadMemories();
    toast("Conversation summary saved locally.");
  } catch (error) { toast(error.message); }
});
$("#research-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const query = $("#research-query").value.trim();
  if (!query) return;
  if (!confirm(`Search the web for "${query}"? Only this query is sent to the search service.`)) return;
  try {
    const result = await api("/api/research", {
      method: "POST",
      body: JSON.stringify({ query }),
    });
    const details = result.sources.map((source, index) => {
      const state = source.status === "read" ? "READ" : source.status === "snippet_only" ? "SNIPPET ONLY" : "UNAVAILABLE";
      return `[${index + 1}] ${state} · ${source.title}\n${source.url}${source.note ? `\n${source.note}` : ""}`;
    }).join("\n\n");
    addMessage(
      "assistant",
      `${result.summary}\n\n${details || "No sources returned."}\n\n${result.caveat}`,
      `Research · ${result.sources_read}/${result.sources_returned} pages read`,
    );
  } catch (error) { toast(error.message); }
});
$("#file-load").addEventListener("click", async () => {
  const path = $("#file-list").value;
  if (!path) return;
  try {
    const file = await api(`/api/workspace/file?path=${encodeURIComponent(path)}`);
    $("#file-path").value = file.path;
    $("#file-content").value = file.content;
  } catch (error) { toast(error.message); }
});
$("#file-save").addEventListener("click", async () => {
  const path = $("#file-path").value.trim();
  if (!path) return toast("Enter a relative workspace path.");
  if (!confirm(`Save ${path} in the confined workspace? This may overwrite a file.`)) return;
  try {
    await api("/api/workspace/file", {
      method: "POST",
      body: JSON.stringify({ path, content: $("#file-content").value, confirm: true }),
    });
    await loadFiles();
    toast("File saved.");
  } catch (error) { toast(error.message); }
});
$("#file-delete").addEventListener("click", async () => {
  const path = $("#file-path").value.trim();
  if (!path || !confirm(`Permanently delete ${path} from the workspace?`)) return;
  try {
    await api("/api/workspace/file", {
      method: "DELETE", body: JSON.stringify({ path, confirm: true }),
    });
    $("#file-path").value = "";
    $("#file-content").value = "";
    await loadFiles();
    toast("File deleted.");
  } catch (error) { toast(error.message); }
});
$("#task-run").addEventListener("click", async () => {
  const task = $("#task-select").value;
  const label = $("#task-select").selectedOptions[0]?.textContent || task;
  if (!confirm(`${label} will execute local project code. Run it?`)) return;
  const output = $("#tool-output");
  output.hidden = false;
  output.textContent = "Running…";
  try {
    const result = await api("/api/tools/run", {
      method: "POST", body: JSON.stringify({ task, confirm: true }),
    });
    output.textContent = `Exit ${result.returncode}\n${result.output || "(no output)"}`;
  } catch (error) { output.textContent = error.message; }
});
$("#voice-listen").addEventListener("click", async () => {
  if (listening) return;
  listening = true;
  const button = $("#voice-listen");
  button.disabled = true;
  button.classList.add("listening");
  button.setAttribute("aria-label", "Listening for speech");
  $("#voice-state").textContent = "Listening…";
  try {
    const result = await api("/api/voice/listen", { method: "POST", body: "{}" });
    input.value = result.text;
    input.focus();
    $("#voice-state").textContent = result.text ? "Speech recognized." : "No speech was recognized.";
    if (result.text && $("#auto-send-voice").checked) await sendMessage(result.text);
  } catch (error) {
    $("#voice-state").textContent = `Listening error: ${error.message}`;
    toast(error.message);
  } finally {
    listening = false;
    button.disabled = false;
    button.classList.remove("listening");
    button.setAttribute("aria-label", "Speak a message");
  }
});
$("#voice-speak").addEventListener("click", async () => {
  if (!lastAssistantReply) return toast("There is no reply to speak yet.");
  await speakText(lastAssistantReply);
});
$("#battery-check").addEventListener("click", async () => {
  try {
    const result = await api("/api/android/battery");
    $("#battery-result").textContent = JSON.stringify(result.status);
  } catch (error) { $("#battery-result").textContent = error.message; }
});
$("#clipboard-read").addEventListener("click", async () => {
  if (!confirm("Read the current clipboard contents into this page?")) return;
  try {
    const result = await api("/api/android/clipboard", {
      method: "POST", body: JSON.stringify({ confirm: true }),
    });
    addMessage("assistant", result.text || "(clipboard is empty)", "Clipboard · locally read");
  } catch (error) { toast(error.message); }
});

restoreHistory();
try {
  $("#auto-speak").checked = localStorage.getItem(AUTO_SPEAK_KEY) !== "false";
  $("#auto-send-voice").checked = localStorage.getItem(AUTO_SEND_KEY) === "true";
  $("#welcome-enabled").checked = localStorage.getItem(WELCOME_KEY) === "true";
  $("#notifications-enabled").checked = localStorage.getItem(NOTIFICATIONS_KEY) === "true";
  for (const [key, target] of [
    [DISMISSED_REMINDERS_KEY, dismissedReminders],
    [NOTIFIED_REMINDERS_KEY, notifiedReminders],
  ]) {
    const saved = JSON.parse(localStorage.getItem(key) || "[]");
    if (Array.isArray(saved) && saved.every((item) => typeof item === "string")) {
      saved.forEach((item) => target.add(item));
    }
  }
} catch { toast("Browser settings could not be loaded; defaults are in use."); }
function storeUiSetting(key, value) {
  try { localStorage.setItem(key, String(value)); }
  catch { toast("This browser could not save the setting."); }
}
$("#auto-speak").addEventListener("change", (event) => {
  storeUiSetting(AUTO_SPEAK_KEY, event.target.checked);
});
$("#auto-send-voice").addEventListener("change", (event) => {
  storeUiSetting(AUTO_SEND_KEY, event.target.checked);
});
$("#welcome-enabled").addEventListener("change", (event) => {
  storeUiSetting(WELCOME_KEY, event.target.checked);
  if (event.target.checked) {
    welcomedThisPage = false;
    maybeWelcome();
  }
});
$("#notifications-enabled").addEventListener("change", async (event) => {
  if (event.target.checked) {
    if (!("Notification" in window)) {
      event.target.checked = false;
      return toast("This browser does not support reminder notifications.");
    }
    try {
      const permission = await Notification.requestPermission();
      if (permission !== "granted") {
        event.target.checked = false;
        return toast("Notification permission was not granted.");
      }
    } catch (error) {
      event.target.checked = false;
      return toast(`Could not request notification permission: ${error.message}`);
    }
  }
  storeUiSetting(NOTIFICATIONS_KEY, event.target.checked);
  await loadTasks();
});
$("#task-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = $("#task-text").value.trim();
  const dueValue = $("#task-due").value;
  try {
    await api("/api/tasks", {
      method: "POST",
      body: JSON.stringify({
        text,
        due_at: dueValue ? new Date(dueValue).toISOString() : null,
      }),
    });
    $("#task-text").value = "";
    $("#task-due").value = "";
    await loadTasks();
    toast("Task saved exactly as entered.");
  } catch (error) { toast(error.message); }
});
setInterval(() => loadTasks(), 60_000);
loadStatus();


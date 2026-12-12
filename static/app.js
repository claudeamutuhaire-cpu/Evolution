const $ = (selector) => document.querySelector(selector);
const conversation = $("#conversation");
const input = $("#message");
const HISTORY_KEY = "hunt-ai-v3-go-history";
let history = [];
let lastAssistantReply = "";
let toastTimer;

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
    if (history.length) $("#welcome").hidden = true;
  } catch {
    history = [];
    toast("Saved conversation history was invalid; it was not loaded.");
  }
}

async function sendMessage(text = input.value) {
  const message = text.trim();
  if (!message) return;
  $("#welcome").hidden = true;
  addMessage("user", message);
  input.value = "";
  $("#send").disabled = true;
  try {
    const result = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({ message, use_online: $("#online-toggle").checked }),
    });
    lastAssistantReply = result.reply;
    const names = { rules: "Local rules", local_model: "Local model", provider: "Online provider" };
    addMessage("assistant", result.reply, `${names[result.mode] || result.mode} · ${result.intent}`);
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
    $("#mode-note").textContent = status.local_model_enabled
      ? "Local model configured"
      : status.providers_configured.length
        ? "Provider configured · opt-in only"
        : "No model configured";
    const env = status.environment;
    const apis = Object.entries(status.tools.termux_api)
      .filter(([, available]) => available)
      .map(([command]) => command.replace("termux-", ""));
    $("#diagnostics").textContent = `${env.environment} · Python ${env.python} · ${env.architecture} · RAM ${env.mem_total || "unknown"} · APIs: ${apis.join(", ") || "none detected"} · Phone hardware ${env.phone_hardware_tested ? "tested" : "not tested"}`;
    $("#workspace-path").textContent = status.tools.workspace;
    const select = $("#task-select");
    select.replaceChildren(...Object.entries(status.tools.allowed_tasks).map(([key, title]) => {
      const option = document.createElement("option");
      option.value = key;
      option.textContent = title;
      return option;
    }));
    await loadFiles();
    await loadMemories();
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
  try {
    const result = await api("/api/voice/listen", { method: "POST", body: "{}" });
    input.value = result.text;
    input.focus();
  } catch (error) { toast(error.message); }
});
$("#voice-speak").addEventListener("click", async () => {
  if (!lastAssistantReply) return toast("There is no reply to speak yet.");
  try {
    await api("/api/voice/speak", { method: "POST", body: JSON.stringify({ text: lastAssistantReply }) });
    toast("Speaking.");
  } catch (error) { toast(error.message); }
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
loadStatus();


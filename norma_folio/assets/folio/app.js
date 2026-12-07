"use strict";

const token = location.hash.slice(1);
const status = document.getElementById("status");
const blocks = document.getElementById("blocks");
const diagnostics = document.getElementById("diagnostics");
const save = document.getElementById("save");
const blockView = document.getElementById("block-view");
const sourceView = document.getElementById("source-view");
const blockSection = document.getElementById("block-section");
const sourceSection = document.getElementById("source-section");
const sourceText = document.getElementById("source-text");
const sourceApply = document.getElementById("source-apply");
const sourceHelp = document.getElementById("source-help");
let version = "";
let dirty = new Set();
let busy = false;
let sessionBlocked = false;
let loaded = false;
let sourceEnding = "";
let sourceOriginal = "";

function updateSaveState() {
  save.disabled = busy || sessionBlocked || dirty.size > 0;
  blockView.disabled = !loaded || busy || dirty.size > 0;
  sourceView.disabled = !loaded || busy || dirty.size > 0;
}

async function request(path, payload) {
  const options = {headers: {"Authorization": `Bearer ${token}`}};
  if (payload !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(payload);
  }
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 409) sessionBlocked = true;
    throw new Error(result.error || `Request failed (${response.status})`);
  }
  return result;
}

function render(state) {
  version = state.version;
  sessionBlocked = false;
  dirty = new Set();
  loaded = true;
  const rawSource = state.blocks.map(block => block.raw).join("");
  const endings = rawSource.match(/\r\n|\r|\n/g) || [];
  sourceEnding = endings[0] || "";
  const sourceEditable = endings.every(value => value === sourceEnding) && sourceEnding !== "\r";
  sourceText.value = rawSource;
  sourceOriginal = sourceText.value;
  sourceText.readOnly = !sourceEditable;
  sourceApply.disabled = !sourceEditable;
  sourceHelp.textContent = sourceEditable
    ? "Line endings are preserved. Structural diagnostics do not verify the document."
    : "Mixed or unsupported line endings are read-only; use a source editor to preserve them.";
  diagnostics.replaceChildren();
  for (const diagnostic of state.diagnostics) {
    const item = document.createElement("li");
    item.textContent = `${diagnostic.severity} ${diagnostic.code}, line ${diagnostic.line}: ${diagnostic.message}`;
    diagnostics.append(item);
  }
  if (!state.diagnostics.length) {
    const item = document.createElement("li");
    item.textContent = "No local structural diagnostics. Imports and classification were not assessed.";
    diagnostics.append(item);
  }
  blocks.replaceChildren();
  state.blocks.forEach((block, index) => {
    const card = document.createElement("article");
    card.className = "card";
    const heading = document.createElement("h3");
    heading.textContent = `${block.kind}${block.anchor ? ` [${block.anchor}]` : ""}`;
    card.append(heading);
    if (block.kind === "Raw" || block.kind === "Heading" || block.kind === "Frontmatter") {
      const content = document.createElement("pre");
      content.textContent = block.raw;
      card.append(content);
    } else {
      const textarea = document.createElement("textarea");
      textarea.setAttribute("aria-label", `Edit ${block.kind} block ${index + 1}`);
      textarea.value = block.raw;
      const endings = block.raw.match(/\r\n|\r|\n/g) || [];
      const ending = endings[0] || "";
      const consistent = endings.every(value => value === ending);
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = "Apply block";
      button.disabled = !consistent || ending === "\r";
      if (button.disabled) {
        const note = document.createElement("p");
        note.className = "help";
        note.textContent = "Mixed or unsupported line endings must be edited in a source editor.";
        card.append(note);
      }
      const originalValue = textarea.value;
      textarea.addEventListener("input", () => {
        if (busy) return;
        if (textarea.value === originalValue) dirty.delete(index);
        else dirty.add(index);
        updateSaveState();
        if (dirty.size) status.textContent = "Apply or revert all edited blocks before saving.";
      });
      button.addEventListener("click", async () => {
        if (busy) return;
        if ([...dirty].some(other => other !== index)) {
          status.textContent = "Apply or revert other edited blocks before applying this block.";
          return;
        }
        try {
          const replacement = ending === "\r\n" ? textarea.value.replace(/\n/g, "\r\n") : textarea.value;
          setBusy(true);
          const next = await request("/api/edit", {version, index, replacement});
          render(next);
          status.textContent = "Block applied in memory; save a new copy to keep it.";
        } catch (error) {
          status.textContent = error.message;
        } finally {
          setBusy(false);
        }
      });
      card.append(textarea, button);
    }
    blocks.append(card);
  });
  updateSaveState();
}

function setBusy(value) {
  busy = value;
  for (const control of document.querySelectorAll("textarea, .card button, #source-apply")) {
    if (value) {
      control.dataset.previouslyDisabled = String(control.disabled);
      control.disabled = true;
    } else if (control.dataset.previouslyDisabled !== undefined) {
      control.disabled = control.dataset.previouslyDisabled === "true";
      delete control.dataset.previouslyDisabled;
    }
  }
  updateSaveState();
}

function showSource(value) {
  if (busy || dirty.size) return;
  sourceSection.hidden = !value;
  blockSection.hidden = value;
  sourceView.setAttribute("aria-pressed", String(value));
  blockView.setAttribute("aria-pressed", String(!value));
}

blockView.addEventListener("click", () => showSource(false));
sourceView.addEventListener("click", () => showSource(true));
sourceText.addEventListener("input", () => {
  if (busy) return;
  if (sourceText.value === sourceOriginal) dirty.delete("source");
  else dirty.add("source");
  updateSaveState();
  if (dirty.size) status.textContent = "Apply or revert the source before switching views or saving.";
});
sourceApply.addEventListener("click", async () => {
  if (busy || sourceText.readOnly) return;
  try {
    const source = sourceEnding === "\r\n"
      ? sourceText.value.replace(/\n/g, "\r\n") : sourceText.value;
    setBusy(true);
    const next = await request("/api/source", {version, source});
    render(next);
    status.textContent = "Source applied in memory; save a new copy to keep it.";
  } catch (error) {
    status.textContent = error.message;
  } finally {
    setBusy(false);
  }
});

save.addEventListener("click", async () => {
  if (busy) return;
  if (dirty.size) {
    status.textContent = "Apply or revert all edited blocks before saving.";
    return;
  }
  try {
    setBusy(true);
    await request("/api/save", {version});
    sessionBlocked = true;
    status.textContent = "New copy saved. The original file was not overwritten.";
  } catch (error) {
    status.textContent = error.message;
  } finally {
    setBusy(false);
  }
});

if (!token) {
  status.textContent = "Missing session token. Open the complete URL printed by the server.";
} else {
  request("/api/state").then(render).then(() => {
    status.textContent = "Document loaded. Changes are not saved automatically.";
  }).catch(error => {
    status.textContent = error.message;
  });
}

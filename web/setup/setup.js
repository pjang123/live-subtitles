// Setup page. Every setting is saved as soon as it changes (PUT /api/settings).
import { connect } from "/static/common/socket.js";

const $ = (id) => document.getElementById(id);
let settings = null;
let languages = {};
let sizesMb = {};
let status = {};
let speaking = false;

const FONTS = ["Segoe UI", "Arial", "Verdana", "Tahoma", "Trebuchet MS", "Georgia",
  "Impact", "Comic Sans MS", "Consolas", "Calibri", "Bahnschrift"]; // prettier-ignore

const percent = (v) => `${Math.round(v * 100)}%`;
const seconds = (v) => `${v} s`;
const ms = (v) => `${v} ms`;

// One entry per setting: path "section.field", how to edit it, and an optional hint.
const FIELDS = {
  "asr-fields": [
    { path: "asr.language", label: "Language", type: "select", options: languageOptions,
      hint: "English uses English-only models, the most accurate for English. Other languages use the multilingual models (downloaded the first time you pick one)." },
    { path: "asr.size", label: "Model", type: "select", options: sizeOptions,
      hint: "Bigger is more accurate but slower and uses more CPU." },
    { path: "asr.threads", label: "CPU threads", type: "number", min: 0, max: 64,
      hint: "How many CPU threads Whisper may use. Fewer leave more for your game; more make captions appear sooner. 0 = all." },
    { path: "asr.live_words", label: "Live words", type: "checkbox", text: "Show words while I'm still talking" },
    { path: "asr.live_every_s", label: "Update live words", type: "range", min: 0.3, max: 3, step: 0.1,
      format: (v) => `every ${v} s` },
  ],
  "style-fields": [
    { path: "style.font", label: "Font", type: "text", list: FONTS,
      hint: "Any font installed on this PC." },
    { path: "style.size_px", label: "Size", type: "range", min: 16, max: 120, step: 1, format: (v) => `${v} px` },
    { path: "style.weight", label: "Weight", type: "select",
      options: () => [[400, "Normal"], [600, "Semi-bold"], [700, "Bold"], [900, "Black"]] },
    { path: "style.color", label: "Text colour", type: "color" },
    { path: "style.outline_color", label: "Outline colour", type: "color" },
    { path: "style.outline_px", label: "Outline", type: "range", min: 0, max: 8, step: 0.5,
      format: (v) => (v ? `${v} px` : "none") },
    { path: "style.shadow", label: "Shadow", type: "checkbox", text: "Soft shadow under the text" },
    { path: "style.background", label: "Background", type: "color" },
    { path: "style.background_opacity", label: "Background opacity", type: "range", min: 0, max: 1, step: 0.05,
      format: (v) => (v ? percent(v) : "off") },
    { path: "style.max_lines", label: "Lines shown", type: "range", min: 1, max: 6, step: 1, format: String },
    { path: "style.align", label: "Alignment", type: "select",
      options: () => [["left", "Left"], ["center", "Centre"], ["right", "Right"]] },
    { path: "style.uppercase", label: "Capitals", type: "checkbox", text: "ALL CAPS" },
    { path: "style.live_opacity", label: "Live words", type: "range", min: 0.2, max: 1, step: 0.05, format: percent,
      hint: "Opacity of words that may still change while you talk." },
  ],
  "captions-fields": [
    { path: "captions.keep_sentences", label: "Earlier sentences", type: "range", min: 0, max: 5, step: 1,
      format: (v) => (v ? `keep ${v}` : "only the latest"),
      hint: "How many finished sentences stay up with the new one (as long as they fit in the lines shown)." },
    { path: "captions.hide_after_s", label: "Hide after", type: "range", min: 0, max: 30, step: 0.5,
      format: (v) => (v ? `${v} s quiet` : "never") },
    { path: "captions.new_line_per_sentence", label: "Layout", type: "checkbox",
      text: "Start each sentence on a new line" },
  ],
  "obs-fields": [
    { path: "obs.enabled", label: "Connect", type: "checkbox", text: "Connect to OBS" },
    { path: "obs.host", label: "Host", type: "text" },
    { path: "obs.port", label: "Port", type: "number", min: 1, max: 65535 },
    { path: "obs.password", label: "Password", type: "password" },
    { path: "obs.stream_captions", label: "Stream captions", type: "checkbox",
      text: "Send finished sentences as closed captions" },
  ],
  "speech-fields": [
    { path: "speech.threshold", label: "Sensitivity", type: "range", min: 0.1, max: 0.95, step: 0.05,
      format: percent, hint: "How sure the speech detector must be that it hears speech. Raise it if background noise makes captions." },
    { path: "speech.end_pause_ms", label: "Sentence ends after", type: "range", min: 100, max: 2000, step: 50,
      format: (v) => `${v} ms quiet` },
    { path: "speech.pad_ms", label: "Padding", type: "range", min: 0, max: 800, step: 50, format: ms,
      hint: "Audio kept before and after speech, so first and last words aren't clipped." },
    { path: "speech.min_speech_ms", label: "Ignore sounds under", type: "range", min: 0, max: 1000, step: 50, format: ms },
    { path: "speech.split_after_s", label: "Split long talk after", type: "range", min: 2, max: 20, step: 0.5,
      format: seconds, hint: "After this long, any short pause ends the sentence." },
    { path: "speech.max_sentence_s", label: "Longest sentence", type: "range", min: 4, max: 29, step: 0.5, format: seconds },
  ],
};

function languageOptions() {
  const others = Object.entries(languages)
    .filter(([code]) => code !== "en")
    .sort((a, b) => a[1].localeCompare(b[1]));
  return [["en", "English"], ["auto", "Detect automatically (multilingual)"], ...others];
}

function sizeOptions() {
  return [
    ["tiny", `Tiny: fastest, least accurate (${sizesMb.tiny} MB)`],
    ["base", `Base: good balance (${sizesMb.base} MB)`],
    ["small", `Small: most accurate, about 3x slower (${sizesMb.small} MB)`],
  ];
}

function getValue(path) {
  const [section, field] = path.split(".");
  return settings[section][field];
}

// --- saving ------------------------------------------------------------------

const timers = {};
function saveLater(patch, key, delay) {
  clearTimeout(timers[key]);
  timers[key] = setTimeout(() => save(patch), delay);
}

async function save(patch) {
  const response = await fetch("/api/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    toast(`Not saved: ${body.detail || response.statusText}`);
    await loadSettings(); // show what's really in effect
    return;
  }
  settings = body.settings;
  if (body.changed?.length) toast("Saved");
}

function patchFor(path, value) {
  const [section, field] = path.split(".");
  return { [section]: { [field]: value } };
}

let toastTimer;
function toast(text) {
  const el = $("toast");
  el.textContent = text;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.hidden = true), 1800);
}

// --- building the form ---------------------------------------------------------

function build(spec) {
  const id = `f-${spec.path.replace(".", "-")}`;
  const label = document.createElement("label");
  label.htmlFor = id;
  label.textContent = spec.label;
  const control = document.createElement("div");
  control.className = "control";
  const value = getValue(spec.path);
  let input;

  if (spec.type === "select") {
    input = document.createElement("select");
    for (const [v, text] of spec.options()) {
      const option = document.createElement("option");
      option.value = String(v);
      option.textContent = text;
      input.append(option);
    }
    input.value = String(value);
    input.addEventListener("change", () => {
      const v = typeof value === "number" ? Number(input.value) : input.value;
      save(patchFor(spec.path, v));
    });
  } else if (spec.type === "checkbox") {
    input = document.createElement("input");
    input.type = "checkbox";
    input.checked = value;
    const text = document.createElement("span");
    text.textContent = spec.text;
    input.addEventListener("change", () => save(patchFor(spec.path, input.checked)));
    control.append(input, text);
  } else if (spec.type === "range") {
    input = document.createElement("input");
    input.type = "range";
    Object.assign(input, { min: spec.min, max: spec.max, step: spec.step, value });
    const shown = document.createElement("span");
    shown.className = "value";
    shown.textContent = spec.format(value);
    input.addEventListener("input", () => {
      const v = Number(input.value);
      shown.textContent = spec.format(v);
      saveLater(patchFor(spec.path, v), spec.path, 200);
    });
    control.append(input, shown);
  } else if (spec.type === "color") {
    input = document.createElement("input");
    input.type = "color";
    input.value = value;
    input.addEventListener("input", () =>
      saveLater(patchFor(spec.path, input.value), spec.path, 200),
    );
  } else if (spec.type === "number") {
    input = document.createElement("input");
    input.type = "number";
    Object.assign(input, { min: spec.min, max: spec.max, step: 1, value });
    input.addEventListener("change", () => save(patchFor(spec.path, Number(input.value))));
  } else if (spec.type === "password") {
    input = document.createElement("input");
    input.type = "password";
    input.autocomplete = "off";
    input.placeholder = settings.obs.has_password ? "saved (type to change)" : "none";
    input.addEventListener("change", () => {
      save(patchFor(spec.path, input.value));
      input.value = "";
      input.placeholder = "saved (type to change)";
    });
  } else {
    input = document.createElement("input");
    input.type = "text";
    input.value = value;
    if (spec.list) {
      const list = document.createElement("datalist");
      list.id = `${id}-list`;
      for (const item of spec.list) {
        const option = document.createElement("option");
        option.value = item;
        list.append(option);
      }
      input.setAttribute("list", list.id);
      control.append(list);
    }
    input.addEventListener("change", () => save(patchFor(spec.path, input.value.trim())));
  }
  input.id = id;
  if (!control.contains(input)) control.prepend(input);
  const parts = [label, control];
  if (spec.hint) {
    const hint = document.createElement("div");
    hint.className = "hint";
    hint.textContent = spec.hint;
    parts.push(hint);
  }
  return parts;
}

function renderFields() {
  for (const [container, specs] of Object.entries(FIELDS)) {
    $(container).replaceChildren(...specs.flatMap(build));
  }
}

// --- microphone ------------------------------------------------------------------

async function renderMics() {
  const label = document.createElement("label");
  label.htmlFor = "f-mic";
  label.textContent = "Input";
  const select = document.createElement("select");
  select.id = "f-mic";
  const def = document.createElement("option");
  def.value = "";
  def.textContent = "System default";
  select.append(def);
  try {
    const response = await fetch("/api/devices");
    const body = await response.json();
    if (!response.ok) throw new Error(body.detail);
    for (const d of body.devices) {
      const option = document.createElement("option");
      option.value = JSON.stringify([d.index, d.name, d.hostapi]);
      option.textContent = `${d.name} (${d.hostapi})`;
      if (settings.audio.device_name === d.name && settings.audio.device_hostapi === d.hostapi) {
        option.selected = true;
      }
      select.append(option);
    }
  } catch (err) {
    def.textContent = `Couldn't list microphones: ${err.message}`;
  }
  select.addEventListener("change", () => {
    const [device, name, hostapi] = select.value ? JSON.parse(select.value) : [null, null, null];
    save({ audio: { device, device_name: name, device_hostapi: hostapi } });
  });
  const control = document.createElement("div");
  control.className = "control";
  const refresh = document.createElement("button");
  refresh.type = "button";
  refresh.className = "small";
  refresh.textContent = "Refresh";
  refresh.addEventListener("click", renderMics);
  control.append(select, refresh);
  $("mic-fields").replaceChildren(label, control);
}

// --- status ------------------------------------------------------------------------

function renderStatus() {
  const chip = $("status-chip");
  chip.className = "chip";
  let text;
  if (status.model_state === "error") {
    chip.classList.add("bad");
    text = "Speech-to-text failed";
  } else if (status.model_state === "loading" || status.model_state === "downloading") {
    chip.classList.add("warn");
    text = status.model_state === "downloading" ? "Downloading model..." : "Loading...";
  } else if (status.model_state === "off") {
    text = "No audio (--no-audio)";
  } else if (status.listening) {
    chip.classList.add("ok");
    if (speaking) chip.classList.add("speaking");
    text = speaking ? "Hearing you" : "Listening";
  } else {
    chip.classList.add(status.mic_error ? "bad" : "warn");
    text = status.mic_error ? "Microphone problem" : "Paused";
  }
  chip.textContent = text;
  $("listen-toggle").textContent = status.listening ? "Stop listening" : "Start listening";
  $("listen-toggle").disabled = status.model_state === "off";

  const timing = status.last_ms ? ` Last sentence took ${status.last_ms} ms.` : "";
  const behind = status.backlog > 1 ? ` ${status.backlog} sentences waiting: try a smaller model.` : "";
  $("model-line").textContent = `${status.model_message || ""}${timing}${behind}`;

  let mic = "";
  if (status.mic_error) mic = status.mic_error;
  else if (status.mic_missing) mic = `"${status.mic_missing}" isn't connected; using ${status.mic || "the default"}.`;
  else if (status.mic) mic = `Using ${status.mic}.`;
  $("mic-line").textContent = mic;
}

// --- start -------------------------------------------------------------------------

async function loadSettings() {
  const response = await fetch("/api/settings");
  const body = await response.json();
  settings = body.settings;
  languages = body.languages;
  sizesMb = body.sizes_mb;
  $("overlay-url").textContent = body.overlay_url;
  renderFields();
}

$("listen-toggle").addEventListener("click", async () => {
  const response = await fetch("/api/listening", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ on: !status.listening }),
  });
  if (!response.ok) toast("Couldn't change listening");
});

$("test-send").addEventListener("click", () =>
  fetch("/api/captions/test", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text: $("test-text").value }),
  }),
);

$("clear").addEventListener("click", () => fetch("/api/captions/clear", { method: "POST" }));

$("copy-url").addEventListener("click", async () => {
  await navigator.clipboard.writeText($("overlay-url").textContent);
  toast("Copied");
});

await loadSettings();
renderMics();
connect("/ws?setup=1", {
  onMessage(message) {
    if (message.type === "status") {
      status = message;
      renderStatus();
    } else if (message.type === "speaking") {
      speaking = message.on;
      renderStatus();
    } else if (message.type === "obs") {
      $("obs-line").textContent = message.message;
    }
  },
});

// Draws the captions the server sends. Stateless: every "captions" message is the
// whole list of lines to show, so a reconnect (OBS reloading the source) just redraws.
import { connect } from "/static/common/socket.js";

const box = document.getElementById("box");
const textEl = document.getElementById("text");
const root = document.documentElement.style;
const preview = new URLSearchParams(location.search).has("preview");
const SAMPLE = [
  { text: "This is how your subtitles will look.", final: true },
  { text: "Words still being spoken look like this", final: false },
];

let lines = [];
let newLinePerSentence = false;

function hexToRgb(hex, alpha) {
  const n = parseInt(hex.slice(1), 16);
  return `rgb(${(n >> 16) & 255} ${(n >> 8) & 255} ${n & 255} / ${alpha})`;
}

function applyStyle(style) {
  root.setProperty("--font", JSON.stringify(style.font));
  root.setProperty("--size", `${style.size_px}px`);
  root.setProperty("--weight", String(style.weight));
  root.setProperty("--color", style.color);
  root.setProperty("--outline-color", style.outline_color);
  // The stroke is centred on the glyph edge and painted under the fill, so twice
  // the width shows as the chosen outline.
  root.setProperty("--outline", `${style.outline_px * 2}px`);
  root.setProperty("--shadow", style.shadow ? "0 0.05em 0.15em rgb(0 0 0 / 0.65)" : "none");
  root.setProperty("--background", hexToRgb(style.background, style.background_opacity));
  root.setProperty("--lines", String(style.max_lines));
  root.setProperty("--align", style.align);
  root.setProperty("--transform", style.uppercase ? "uppercase" : "none");
  root.setProperty("--live-opacity", String(style.live_opacity));
  box.classList.toggle("full", style.background_opacity > 0 && style.align !== "center");
}

function span(line) {
  const el = document.createElement("span");
  el.textContent = line.text;
  if (!line.final) el.className = "live";
  return el;
}

function render() {
  const shown = lines.length ? lines : preview ? SAMPLE : [];
  const blocks = [];
  if (newLinePerSentence) {
    for (const line of shown) {
      const div = document.createElement("div");
      div.className = "flow";
      div.append(span(line));
      blocks.push(div);
    }
  } else if (shown.length) {
    const div = document.createElement("div");
    div.className = "flow";
    shown.forEach((line, i) => {
      if (i) div.append(" ");
      div.append(span(line));
    });
    blocks.push(div);
  }
  // When the captions clear, the old text stays in place while the box fades out.
  if (blocks.length) textEl.replaceChildren(...blocks);
  box.hidden = blocks.length === 0;
  markClipped();
}

// Text that overflows upwards (the column is bottom-aligned) doesn't count in
// scrollHeight, so add up the blocks' heights instead.
function markClipped() {
  let height = 0;
  for (const child of textEl.children) height += child.offsetHeight;
  textEl.classList.toggle("clipped", height > textEl.clientHeight + 1);
}

// Fonts load and the source gets resized after the first draw: check again.
new ResizeObserver(markClipped).observe(textEl);

// Inside another app's page (Emotion Overlay shows the subtitles under its image),
// tell it whether we're connected, so it can hide us and retry while we're not.
// Only this flag is sent, never caption text.
const embedded = window.parent !== window && !preview;
function tellParent(connected) {
  if (embedded) window.parent.postMessage({ app: "live-subtitles", connected }, "*");
}

connect("/ws", {
  onOpen() {
    tellParent(true);
  },
  onClose() {
    // The app was closed or restarted: don't leave the last sentence standing.
    lines = [];
    render();
    tellParent(false);
  },
  onMessage(message) {
    if (message.type === "style") {
      applyStyle(message.style);
      newLinePerSentence = message.new_line_per_sentence;
      render();
    } else if (message.type === "captions") {
      lines = message.lines;
      render();
    }
  },
});
render();

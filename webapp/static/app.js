"use strict";

const tg = window.Telegram?.WebApp;
const $ = (id) => document.getElementById(id);
const SVG = "http://www.w3.org/2000/svg";
const BARS = 44;
const SPEEDS = [1, 1.5, 2];

const state = {
  lang: "uz", filter: "all", q: "", speaker: null,
  items: [], total: 0, counts: {}, speakers: [], bot: "", speech: false, request: 0, loading: false,
};

const t = (key, vars = {}) =>
  String(I18N[state.lang][key]).replace(/\{(\w+)\}/g, (_, name) => vars[name]);

/* ---------- DOM ---------- */
function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (key in node && key !== "list") node[key] = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

function icon(name) {
  const svg = document.createElementNS(SVG, "svg");
  const use = document.createElementNS(SVG, "use");
  use.setAttribute("href", `#i-${name}`);
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
}

const iconButton = (name, label, onclick, cls = "icon-btn") =>
  h("button", { type: "button", class: cls, onclick, "aria-label": label, title: label }, icon(name));

const haptic = (kind = "light") => {
  if (kind === "ok") tg?.HapticFeedback?.notificationOccurred("success");
  else tg?.HapticFeedback?.impactOccurred(kind);
};

/* ---------- API ---------- */
async function call(path, { method = "GET", body, blob = false } = {}) {
  const response = await fetch(path, {
    method,
    headers: {
      Authorization: `tma ${tg.initData}`,
      ...(body && { "Content-Type": "application/json" }),
    },
    body: body && JSON.stringify(body),
  });
  if (!response.ok) {
    const error = new Error("request failed");
    error.status = response.status;
    throw error;
  }
  return blob ? response.blob() : response.json();
}

const FAILS = { 401: "expired", 413: "tooBig", 429: "reportLimit", 503: "speechOff" };
const failText = (error) => t(FAILS[error?.status] || "fail");

/* ---------- formatting ---------- */
const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

function day(iso) {
  const d = new Date(iso);
  const year = d.getFullYear() === new Date().getFullYear() ? "" : ` ${d.getFullYear()}`;
  return `${d.getDate()} ${I18N[state.lang].months[d.getMonth()]}${year}`;
}

const speakerName = (s) => (!s ? t("noSpeaker") : s.kind === "self" ? t("you") : s.name);

/* ---------- avatars ---------- */
const photos = new Map();

function avatar(speaker, cls = "") {
  const name = speaker?.name || "?";
  const initials = [...name.replace(/[^\p{L}\p{N} ]/gu, "").trim().split(/\s+/)]
    .slice(0, 2).map((w) => [...w][0] || "").join("").toUpperCase() || "?";
  const hue = [...name].reduce((a, c) => (a * 31 + c.codePointAt(0)) % 360, 7);
  const node = h("span", { class: `avatar ${cls}`, "aria-hidden": "true" }, initials);
  node.style.setProperty("--hue", hue);
  if (speaker?.has_photo) {
    if (!photos.has(speaker.id)) {
      photos.set(speaker.id, call(`/api/speakers/${speaker.id}/photo`, { blob: true })
        .then((b) => URL.createObjectURL(b)).catch(() => null));
    }
    photos.get(speaker.id).then((url) => url && node.replaceChildren(h("img", { src: url, alt: "" })));
  }
  return node;
}

/* ---------- player ---------- */
const audio = new Audio();
const clips = new Map(); // id -> {url, peaks}
const player = { voice: null, loading: null, speed: 0 };

async function peaksOf(blob) {
  try {
    const context = new (window.AudioContext || window.webkitAudioContext)();
    const buffer = await context.decodeAudioData(await blob.arrayBuffer());
    context.close();
    const data = buffer.getChannelData(0);
    const size = Math.floor(data.length / BARS) || 1;
    const peaks = Array.from({ length: BARS }, (_, i) => {
      let max = 0;
      for (let j = i * size; j < (i + 1) * size; j += 16) max = Math.max(max, Math.abs(data[j] || 0));
      return max;
    });
    const top = Math.max(...peaks) || 1;
    return peaks.map((p) => p / top);
  } catch {
    return null; // some webviews cannot decode Opus here; the flat track still seeks
  }
}

async function clip(voice) {
  if (!clips.has(voice.id)) {
    const blob = await call(voice.src || `/api/voices/${voice.id}/audio`, { blob: true });
    clips.set(voice.id, { url: URL.createObjectURL(blob), peaks: await peaksOf(blob) });
    if (clips.size > 30) {
      const [oldest, value] = clips.entries().next().value;
      URL.revokeObjectURL(value.url);
      clips.delete(oldest);
    }
  }
  return clips.get(voice.id);
}

/* One particular version of a voice, whichever is chosen. */
const variant = (voice, which) => ({ ...voice, id: `${voice.id}~${which}`, base: voice,
  src: `/api/voices/${voice.id}/audio?variant=${which}` });

/* The files behind these ids changed; fetch them again. */
function forget(id) {
  if (player.voice && (player.voice.id === id || player.voice.base?.id === id)) stop();
  for (const key of [id, `${id}~ai`, `${id}~original`]) {
    if (clips.has(key)) URL.revokeObjectURL(clips.get(key).url);
    clips.delete(key);
  }
}

const playable = (voice) => !voice.needs_file || voice.use_ai;

async function toggle(voice) {
  haptic();
  if (player.voice?.id === voice.id && !player.loading) {
    if (audio.paused) audio.play().catch(() => toast(t("tapAgain")));
    else audio.pause();
    return;
  }
  audio.pause();
  player.voice = voice;
  player.loading = voice.id;
  paintPlayer();
  try {
    const ready = await clip(voice);
    if (player.voice?.id !== voice.id) return;
    player.loading = null;
    audio.src = ready.url;
    audio.playbackRate = SPEEDS[player.speed];
    await audio.play().catch(() => toast(t("tapAgain")));
  } catch (error) {
    if (player.voice?.id !== voice.id) return;
    player.voice = player.loading = null;
    toast(failText(error));
  }
  paintPlayer();
}

function stop() {
  audio.pause();
  player.voice = player.loading = null;
  paintPlayer();
}

const total = () => (Number.isFinite(audio.duration) && audio.duration) || player.voice?.duration || 0;

function playButton(voice, cls = "play") {
  const button = h("button", { type: "button", class: cls, "data-play": voice.id,
    onclick: (e) => { e.stopPropagation(); toggle(voice); } });
  paintButton(button);
  return button;
}

function paintButton(button) {
  const id = button.dataset.play;
  const playing = player.voice?.id === id && !audio.paused;
  button.classList.toggle("busy", player.loading === id);
  button.classList.toggle("on", player.voice?.id === id);
  button.setAttribute("aria-label", t(playing ? "pause" : "play"));
  button.replaceChildren(icon(playing ? "pause" : "play"));
}

function wave(voice) {
  const bars = h("span", { class: "bars", "aria-hidden": "true" },
    Array.from({ length: BARS }, () => h("i")));
  const range = h("input", { type: "range", min: 0, max: 1000, value: 0, "aria-label": t("seek"),
    oninput: (e) => {
      if (player.voice?.id === voice.id && total()) audio.currentTime = (e.target.value / 1000) * total();
    },
    onclick: (e) => e.stopPropagation() });
  const node = h("span", { class: "wave", "data-wave": voice.id }, bars, range);
  paintWave(node);
  return node;
}

function paintWave(node) {
  const id = node.dataset.wave;
  const active = player.voice?.id === id;
  const progress = active && total() ? audio.currentTime / total() : 0;
  const peaks = clips.get(id)?.peaks;
  node.classList.toggle("flat", !peaks);
  [...node.firstChild.children].forEach((bar, i) => {
    bar.style.setProperty("--h", peaks ? Math.max(0.12, peaks[i]) : 0.16);
    bar.classList.toggle("done", i / BARS < progress);
  });
  node.lastChild.value = Math.round(progress * 1000);
}

function paintPlayer() {
  document.querySelectorAll("[data-play]").forEach(paintButton);
  document.querySelectorAll("[data-wave]").forEach(paintWave);
  document.querySelectorAll("[data-row]").forEach((row) =>
    row.classList.toggle("active", row.dataset.row === player.voice?.id));
  paintTime();
  const mini = $("mini");
  const voice = player.voice;
  mini.hidden = !voice || !$("sheet").hidden || !$("queue").hidden;
  document.body.classList.toggle("has-mini", !mini.hidden);
  if (mini.hidden || mini.dataset.id === voice.id) return;
  mini.dataset.id = voice.id;
  mini.replaceChildren(
    playButton(voice),
    h("div", { class: "mini-main" },
      h("button", { type: "button", class: "mini-title", onclick: () => openSheet(voice.base || voice) },
        voice.description || speakerName(voice.speaker)),
      wave(voice)),
    speedButton(),
    iconButton("x", t("close"), () => { delete mini.dataset.id; stop(); }),
  );
  paintTime();
}

function speedButton() {
  return h("button", { type: "button", class: "speed", "aria-label": t("speed"), onclick: () => {
    player.speed = (player.speed + 1) % SPEEDS.length;
    audio.playbackRate = SPEEDS[player.speed];
    document.querySelectorAll(".speed").forEach((b) => { b.textContent = `${SPEEDS[player.speed]}×`; });
  } }, `${SPEEDS[player.speed]}×`);
}

function paintTime() {
  document.querySelectorAll("[data-time]").forEach((node) => {
    const active = player.voice?.id === node.dataset.time;
    node.textContent = clock(active && audio.currentTime ? audio.currentTime : Number(node.dataset.total));
  });
}

const timeTag = (voice) => h("span", { class: "time", "data-time": voice.id, "data-total": voice.duration },
  clock(voice.duration));

for (const name of ["play", "pause"]) audio.addEventListener(name, paintPlayer);
audio.addEventListener("timeupdate", () => {
  document.querySelectorAll("[data-wave]").forEach(paintWave);
  paintTime();
});
audio.addEventListener("ended", () => { audio.currentTime = 0; paintPlayer(); });

/* ---------- toast ---------- */
let toastTimer;
function toast(text, action) {
  const node = $("toast");
  node.replaceChildren(h("span", {}, text), action
    ? h("button", { type: "button", onclick: () => { node.hidden = true; action.run(); } }, action.label)
    : "");
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, action ? 6000 : 2600);
}

/* ---------- chrome ---------- */
function paintChrome() {
  document.documentElement.lang = state.lang;
  $("title").textContent = t("title");
  $("subtitle").textContent = t("count", { n: state.counts.all ?? 0 });
  $("q").placeholder = t("search");
  $("q").setAttribute("aria-label", t("search"));
  $("q-clear").setAttribute("aria-label", t("clear"));
  $("langs").replaceChildren(...Object.keys(I18N).map((code) => h("button", {
    type: "button", "aria-pressed": String(code === state.lang), onclick: () => setLanguage(code),
  }, code.toUpperCase())));

  const tabs = ["all", "untitled", "archived", ...(state.counts.lost ? ["lost"] : [])];
  $("tabs").replaceChildren(...tabs.map((name) => h("button", {
    type: "button", role: "tab", "aria-selected": String(state.filter === name),
    onclick: () => { haptic(); state.filter = name; paintChrome(); reload(); },
  }, t(name), name !== "all" && state.counts[name] ? h("b", {}, String(state.counts[name])) : null)));

  const people = state.speakers.length > 1 ? [null, ...state.speakers] : [];
  $("people").replaceChildren(...people.map((s) => h("button", {
    type: "button", class: "person", "aria-pressed": String((s?.id ?? null) === state.speaker),
    onclick: () => pickSpeaker(s?.id ?? null),
  },
    s ? avatar(s, "lg") : h("span", { class: "avatar lg every" }, String(state.counts.all ?? 0)),
    h("span", {}, s ? (s.kind === "self" ? t("you") : s.name.split(" ")[0]) : t("everyone")))));

  const waiting = state.counts.untitled;
  $("banner").replaceChildren(waiting && state.filter !== "archived" && state.filter !== "lost" && !state.q
    ? h("button", { type: "button", class: "banner", onclick: openQueue },
        icon("pen"),
        h("span", {}, h("strong", {}, t("queueTitle", { n: waiting })), h("small", {}, t("queueText"))),
        h("em", {}, t("queueStart")))
    : "");
}

function pickSpeaker(id) {
  haptic();
  state.speaker = id;
  paintChrome();
  reload();
}

async function setLanguage(code) {
  if (code === state.lang) return;
  state.lang = code;
  delete $("mini").dataset.id;
  paintChrome();
  paintList();
  paintPlayer();
  call("/api/me", { method: "PATCH", body: { language: code } }).catch(() => {});
}

async function refreshMe() {
  const me = await call("/api/me");
  Object.assign(state, { counts: me.counts, speakers: me.speakers, bot: me.bot, speech: me.speech });
  return me;
}

/* ---------- list ---------- */
function row(voice) {
  const lost = !playable(voice);
  return h("li", { class: `row${lost ? " lost" : ""}`, "data-row": voice.id },
    lost ? h("span", { class: "play ghost" }, icon("restore")) : playButton(voice),
    h("button", { type: "button", class: "body", onclick: () => openSheet(voice) },
      h("span", { class: `text${voice.description ? "" : " empty"}` }, voice.description || t("noText")),
      h("span", { class: "meta" },
        voice.speaker ? avatar(voice.speaker, "sm") : null,
        h("span", { class: "who" }, speakerName(voice.speaker)),
        voice.duration ? timeTag(voice) : null,
        h("span", {}, day(voice.date)),
        voice.use_ai ? h("span", {}, t("aiShort")) : null)),
    icon(voice.description ? "right" : "pen"));
}

function emptyState(title, text, action) {
  return h("div", { class: "empty-state" },
    h("span", { class: "quiet", "aria-hidden": "true" },
      [3, 6, 10, 15, 9, 5, 3].map((v) => { const i = h("i"); i.style.setProperty("--h", v); return i; })),
    h("h2", {}, title), h("p", {}, text),
    action ? h("button", { type: "button", class: "btn", onclick: action.run }, action.label) : null);
}

function paintList() {
  $("list").replaceChildren(...state.items.map(row));
  let note = "";
  if (!state.items.length && !state.loading) {
    const key = state.q || state.speaker ? "Search"
      : { all: "All", untitled: "Untitled", archived: "Archive", lost: "All" }[state.filter];
    note = emptyState(t(`empty${key}`), t(`empty${key}Text`));
  }
  $("state").replaceChildren(note);
}

function skeleton() {
  $("list").replaceChildren(...Array.from({ length: 6 }, () => h("li", { class: "row skeleton" },
    h("span", { class: "play" }), h("span", { class: "body" }, h("i"), h("i")))));
  $("state").replaceChildren();
}

const listUrl = (filter, offset, q = state.q, speaker = state.speaker) =>
  `/api/voices?${new URLSearchParams({ filter, offset, q, ...(speaker && { speaker }) })}`;

async function load(offset) {
  const request = ++state.request;
  state.loading = true;
  try {
    const page = await call(listUrl(state.filter, offset));
    if (request !== state.request) return;
    state.items = offset ? state.items.concat(page.items) : page.items;
    state.total = page.total;
    state.loading = false;
    paintList();
    paintPlayer();
  } catch (error) {
    if (request !== state.request) return;
    state.loading = false;
    if (!offset) $("list").replaceChildren();
    $("state").replaceChildren(emptyState(t("loadFail"), failText(error),
      { label: t("retry"), run: () => load(offset) }));
  }
}

function reload() {
  skeleton();
  load(0);
}

async function sync() {
  await refreshMe().catch(() => {});
  paintChrome();
  await load(0);
}

/* ---------- original or AI voice ---------- */
function reportBox(voice, kind) {
  const box = h("div", { class: "report" });
  box.append(h("button", { type: "button", class: "link", onclick: () => {
    const comment = h("textarea", { rows: 2, maxLength: 1000, placeholder: t("reportHint"), "aria-label": t("reportHint") });
    const send = h("button", { type: "button", class: "btn", onclick: () => run(send, async () => {
      await call(`/api/voices/${voice.id}/report`, { method: "POST", body: { kind, comment: comment.value } });
      haptic("ok");
      box.replaceChildren(h("p", { class: "note" }, t("reportSent")));
    }) }, t("reportSend"));
    box.replaceChildren(comment, h("p", { class: "note" }, t("reportShare")), send);
    comment.focus();
  } }, t(kind === "stt" ? "reportStt" : "reportTts")));
  return box;
}

function aiSection(voice) {
  if (!state.speech && !voice.ai) return [];
  const refresh = async () => {
    forget(voice.id);
    await sync();
    openSheet(voice);
  };
  const make = (button, code) => run(button, async () => {
    toast(t("aiMaking"));
    await change(voice, code ? { voice: code } : {}, "POST", "/ai");
    haptic("ok");
    toast(t("aiMade"));
    await refresh();
  });
  const button = (label, onclick, cls = "btn", disabled = false) =>
    h("button", { type: "button", class: cls, disabled, onclick: (e) => onclick(e.currentTarget) }, label);

  if (!voice.ai) {
    return [h("h3", {}, t("aiTitle")),
      h("p", { class: "note" }, t(voice.description ? "aiHint" : "aiNeedsText")),
      button(t("aiMake"), make, "btn", !voice.description)];
  }
  const option = (useAi, label, source, detail) => h("li", {},
    source ? playButton(source) : h("span", { class: "play ghost" }, icon("restore")),
    h("button", { type: "button", class: "version", "aria-pressed": String(voice.use_ai === useAi),
      onclick: (e) => {
        if (voice.use_ai !== useAi) run(e.currentTarget, async () => {
          await change(voice, { use_ai: useAi });
          haptic("ok");
          await refresh();
        });
      } },
      h("span", {}, h("strong", {}, label), h("small", {}, detail)),
      h("i", { "aria-hidden": "true" })));
  const swap = voice.ai.voice === "m1" ? "f1" : "m1";
  return [h("h3", {}, t("aiChoose")),
    h("ul", { class: "versions" },
      option(false, t("original"), voice.needs_file ? null : variant(voice, "original"),
        t(voice.needs_file ? "lostTitle" : "originalHint")),
      option(true, t("aiVoice"), variant(voice, "ai"), t(voice.ai.voice === "m1" ? "male" : "female"))),
    voice.ai.stale ? h("p", { class: "note warn" }, t("aiStale")) : null,
    state.speech ? h("div", { class: "profile-actions" },
      voice.ai.stale ? button(t("aiAgain"), (b) => make(b, voice.ai.voice), "link", !voice.description) : null,
      button(t(swap === "m1" ? "aiMale" : "aiFemale"), (b) => make(b, swap), "link", !voice.description)) : null,
    reportBox(voice, "tts")];
}

/* ---------- sheet ---------- */
async function change(voice, body, method = "PATCH", suffix = "") {
  const updated = await call(`/api/voices/${voice.id}${suffix}`, { method, body });
  Object.assign(voice, updated);
  return updated;
}

function openSheet(voice) {
  const sheet = $("sheet");
  const lost = !playable(voice);

  const text = h("textarea", { id: "text", rows: 3, maxLength: 1000, value: voice.description,
    placeholder: t("textHint"), oninput: () => { save.disabled = text.value.trim() === voice.description; } });
  const save = h("button", { type: "button", class: "btn primary", disabled: true, onclick: () => run(save, async () => {
    await change(voice, { description: text.value });
    haptic("ok");
    toast(t("saved"));
    sync();
  }, () => { save.disabled = text.value.trim() === voice.description; }) }, t("save"));

  const speaker = voice.speaker;
  const nameInput = h("input", { type: "text", maxLength: 120, list: "names", placeholder: t("speakerHint"),
    "aria-label": t("speaker") });
  const setName = h("button", { type: "button", class: "btn", onclick: () => {
    if (nameInput.value.trim()) run(setName, async () => {
      await change(voice, { speaker_name: nameInput.value });
      await sync();
      openSheet(voice);
    });
  } }, t("speakerSet"));
  const kindNote = { hidden: "hidden", chat: "fromChat", manual: "manual" }[speaker?.kind];

  const share = () => tg.switchInlineQuery(`#${voice.id}`, ["users", "groups", "channels"]);
  const publicBox = h("input", { type: "checkbox", role: "switch", checked: voice.is_public, onchange: () =>
    run(publicBox, () => change(voice, { is_public: publicBox.checked }),
      null, () => { publicBox.checked = voice.is_public; }) });

  const remove = (button) => run(button, async () => {
    await change(voice, undefined, "DELETE");
    if (player.voice?.id === voice.id) stop();
    closeSheet();
    toast(t("removed"), { label: t("undo"), run: async () => {
      await change(voice, undefined, "POST", "/restore").catch((e) => toast(failText(e)));
      sync();
    } });
    sync();
  });
  const shelve = (button) => run(button, async () => {
    const archiving = !voice.is_archived;
    await change(voice, { is_archived: archiving });
    closeSheet();
    toast(t(archiving ? "archivedDone" : "saved"), archiving && { label: t("undo"), run: async () => {
      await change(voice, { is_archived: false }).catch((e) => toast(failText(e)));
      sync();
    } });
    sync();
  });
  const action = (name, label, handler, cls = "") =>
    h("button", { type: "button", class: `action ${cls}`, onclick: (e) => handler(e.currentTarget) },
      icon(name), h("span", {}, label));

  sheet.replaceChildren(
    h("header", {},
      h("h2", { id: "sheet-title" }, speakerName(speaker)),
      h("span", { class: "date" }, day(voice.date)),
      iconButton("x", t("close"), closeSheet)),
    h("div", { class: "scroll" },
      voice.needs_file ? h("div", { class: "notice" }, h("strong", {}, t("lostTitle")), h("p", {}, t("lostText"))) : null,
      lost ? null : h("div", { class: "stage" }, playButton(voice, "play big"), wave(voice),
        h("div", { class: "stage-meta" }, timeTag(voice), speedButton())),
      h("label", { class: "field-label", htmlFor: "text" }, t("textLabel")),
      text, save,
      voice.auto_text ? reportBox(voice, "stt") : null,
      ...aiSection(voice),
      h("h3", {}, t("speaker")),
      speaker ? h("div", { class: "profile" },
        avatar(speaker, "xl"),
        h("div", {},
          h("strong", {}, speaker.name, speaker.premium ? h("mark", {}, t("premium")) : null),
          speaker.username ? h("span", {}, `@${speaker.username}`) : null,
          kindNote ? h("span", {}, t(kindNote)) : null,
          speaker.bio ? h("p", {}, speaker.bio) : null,
          h("div", { class: "profile-actions" },
            speaker.username ? h("button", { type: "button", class: "link",
              onclick: () => tg.openTelegramLink(`https://t.me/${encodeURIComponent(speaker.username)}`) }, t("openProfile")) : null,
            h("button", { type: "button", class: "link", onclick: () => {
              state.filter = "all"; closeSheet(); pickSpeaker(speaker.id);
            } }, t("allFrom"))))) : null,
      h("div", { class: "assign" }, nameInput, setName),
      h("datalist", { id: "names" }, state.speakers.map((s) => h("option", { value: s.name }))),
      lost ? null : h("label", { class: "switch" },
        h("span", {}, h("strong", {}, t("public")), h("small", {}, t("publicHint"))), publicBox),
      h("div", { class: "actions" },
        lost ? null : action("send", t("send"), (button) => run(button, async () => {
          await call(`/api/voices/${voice.id}/send`, { method: "POST" });
          haptic("ok");
          toast(t("sent"));
        })),
        !lost && !voice.is_archived && tg.isVersionAtLeast?.("6.7") ? action("share", t("share"), share) : null,
        lost ? null : action("archive", t(voice.is_archived ? "unarchive" : "archive"), shelve),
        action("trash", t("remove"), remove, "danger"))));

  sheet.hidden = false;
  $("scrim").hidden = false;
  document.body.classList.add("locked");
  tg.BackButton?.show();
  paintPlayer();
}

async function run(control, work, after, undo) {
  control.disabled = true;
  try {
    await work();
    control.disabled = false;
    after?.();
  } catch (error) {
    control.disabled = false;
    undo?.();
    toast(failText(error));
  }
}

function closeSheet() {
  $("sheet").hidden = true;
  $("scrim").hidden = true;
  document.body.classList.remove("locked");
  tg.BackButton?.hide();
  delete $("mini").dataset.id;
  paintPlayer();
}

/* ---------- queue: label untitled audio one after another ---------- */
const queue = { items: [], index: 0, done: 0, skipped: 0 };

async function openQueue() {
  try {
    const page = await call(listUrl("untitled", 0, "", state.speaker));
    Object.assign(queue, { items: page.items, index: 0, done: 0, skipped: 0 });
  } catch (error) {
    toast(failText(error));
    return;
  }
  $("queue").hidden = false;
  document.body.classList.add("locked");
  tg.BackButton?.show();
  step();
}

async function step() {
  const node = $("queue");
  if (queue.index >= queue.items.length) {
    // Saved ones left the untitled list, so only the skipped ones need paging over.
    const more = await call(listUrl("untitled", queue.skipped, "", state.speaker)).catch(() => null);
    if (more?.items.length) Object.assign(queue, { items: more.items, index: 0 });
    else {
      stop();
      node.replaceChildren(emptyState(t("queueDone"), t("queueDoneText", { n: queue.done }),
        { label: t("back"), run: closeQueue }));
      return;
    }
  }
  const voice = queue.items[queue.index];
  const left = queue.items.length - queue.index;
  const text = h("textarea", { rows: 3, maxLength: 1000, placeholder: t("textHint"), "aria-label": t("textLabel"),
    enterKeyHint: "done",
    oninput: () => { next.disabled = !text.value.trim(); },
    onkeydown: (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); next.click(); }
    } });
  const next = h("button", { type: "button", class: "btn primary", disabled: true, onclick: () => run(next, async () => {
    await change(voice, { description: text.value });
    haptic("ok");
    queue.done += 1;
    queue.index += 1;
    state.counts.untitled = Math.max(0, state.counts.untitled - 1);
    step();
  }) }, t("saveNext"));

  node.replaceChildren(
    h("header", {},
      h("strong", {}, t("queueTitle", { n: Math.max(state.counts.untitled - queue.skipped, left) })),
      iconButton("x", t("close"), closeQueue)),
    h("div", { class: "card" },
      avatar(voice.speaker, "xl"),
      h("h2", {}, speakerName(voice.speaker)),
      h("span", { class: "date" }, day(voice.date)),
      h("div", { class: "stage" }, playButton(voice, "play big"), wave(voice),
        h("div", { class: "stage-meta" }, timeTag(voice), speedButton()))),
    text,
    h("div", { class: "queue-actions" },
      h("button", { type: "button", class: "btn", onclick: () => { queue.index += 1; queue.skipped += 1; step(); } }, t("skip")),
      next));
  stop();
  toggle(voice);
  text.focus({ preventScroll: true });
}

function closeQueue() {
  $("queue").hidden = true;
  document.body.classList.remove("locked");
  tg.BackButton?.hide();
  stop();
  skeleton();
  sync();
}

/* ---------- start ---------- */
function theme() {
  document.documentElement.dataset.theme = tg.colorScheme || "light";
  const bg = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim();
  if (tg.isVersionAtLeast?.("6.1")) {
    tg.setHeaderColor(bg);
    tg.setBackgroundColor(bg);
  }
}

async function start() {
  if (!tg?.initData) {
    const code = (navigator.language || "uz").slice(0, 2);
    state.lang = I18N[code] ? code : "en";
    $("app").replaceChildren(emptyState("Find That Voice", t("outside")));
    return;
  }
  tg.ready();
  tg.expand();
  if (tg.isVersionAtLeast?.("7.7")) tg.disableVerticalSwipes();
  theme();
  tg.onEvent("themeChanged", theme);
  tg.BackButton?.onClick(() => (!$("queue").hidden ? closeQueue() : closeSheet()));

  let timer;
  $("q").addEventListener("input", () => {
    $("q-clear").hidden = !$("q").value;
    clearTimeout(timer);
    timer = setTimeout(() => { state.q = $("q").value.trim(); paintChrome(); reload(); }, 250);
  });
  $("q").addEventListener("keydown", (e) => { if (e.key === "Enter") $("q").blur(); });
  $("q-clear").addEventListener("click", () => { $("q").value = ""; $("q").dispatchEvent(new Event("input")); });
  $("scrim").addEventListener("click", closeSheet);
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (!$("queue").hidden) closeQueue();
    else if (!$("sheet").hidden) closeSheet();
  });
  new IntersectionObserver((entries) => {
    if (entries[0].isIntersecting && !state.loading && state.items.length < state.total) load(state.items.length);
  }, { rootMargin: "400px" }).observe($("more"));

  skeleton();
  try {
    const me = await refreshMe();
    state.lang = I18N[me.language] ? me.language : "uz";
    paintChrome();
    await load(0);
  } catch (error) {
    $("list").replaceChildren();
    $("state").replaceChildren(emptyState(t("loadFail"), failText(error), { label: t("retry"), run: () => location.reload() }));
  }
}

start();

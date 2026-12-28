// The events of a mod: Gallery, List and By file show the same events.
// Texts from the mod and the game only ever become text nodes or attribute values:
// this page never builds HTML from a string. It never says that an event is good or broken.
const TEXT = {
  unknown: "Unknown",
  status: {
    check: "! To check",
    unfired: "– Not fired",
    ok: "· No error written",
    left: "– Not reached",
  },
  mark: { check: "!", unfired: "–", ok: "·", left: "–" },
  checkHelp:
    "This may be a bug, or only come from firing the event on its own, without the characters " +
    "or places it expects.",
  hidden: "Hidden event: it opened no window.",
  noWindow: "No window was seen.",
  noImages: "This run kept no images.",
  notWritten: "The image of this window was not written.",
  left: "The run stopped before this event.",
  missingImage: "This image is no longer in the captures folder.",
  noTitle: "No fixed title",
};
const VIEWS = { gallery: "Gallery", list: "List", files: "By file" };

const RUN = JSON.parse(byId("report-data").textContent);
const stateOf = (event) =>
  event.to_check ? "check" : { fired: "ok", not_fired: "unfired", not_reached: "left" }[event.state];
const EVENTS = RUN.events.map((event) => ({ ...event, kind: stateOf(event) }));
const STATE = { view: "gallery", filter: "all", query: "", current: null };
let ORDER = []; // the events as the view shows them: the viewer follows the same order

const isProblem = (e) => e.kind === "check" || e.kind === "unfired";
const stayedOpen = (e) => e.windows.some((w) => !w.closed);
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const count = (test) => EVENTS.filter(test).length;
const nameOf = (e) => (e.hidden ? "Hidden event" : e.title || TEXT.noTitle);
const place = (e) => `${e.file}, line ${e.line}`;
const label = (e) =>
  [e.id, nameOf(e), TEXT.status[e.kind].slice(2), e.windows.length > 1 && plural(e.windows.length, "window"),
    stayedOpen(e) && "not closed"].filter(Boolean).join(", ");
const images = (e) => e.windows.filter((w) => w.image);
const whyNoImage = (e) => {
  if (images(e).length) return null;
  if (e.kind === "left") return TEXT.left;
  if (e.windows.length) return RUN.captures ? TEXT.notWritten : TEXT.noImages;
  return e.reason || (e.hidden ? TEXT.hidden : TEXT.noWindow);
};
const status = (e) => h("span", { class: `status ${e.kind}` }, TEXT.status[e.kind]);
const tags = (e) => [
  e.windows.length > 1 && [" ", h("span", { class: "tag" }, plural(e.windows.length, "window"))],
  stayedOpen(e) && [" ", h("span", { class: "tag open-window" }, "Not closed")],
];
const windowText = (e, w) =>
  [
    e.windows.length > 1 && `Window ${e.windows.indexOf(w) + 1} of ${e.windows.length}`,
    w.from_click && "opened by the click that closed the one before",
    !w.closed && `not closed: ${w.problem || "unknown reason"}`,
  ].filter(Boolean).join(", ");
const image = (e, w, cls) =>
  h("img", {
    class: cls, src: w.image, loading: "lazy", decoding: "async",
    alt: [`Window of ${e.id}: ${nameOf(e)}`, windowText(e, w)].filter(Boolean).join(", "),
    onerror: (event) => event.target.replaceWith(h("span", { class: "gone" }, TEXT.missingImage)),
  });
const thumb = (e) => {
  const why = whyNoImage(e);
  return why
    ? h("span", { class: "thumb none soft" }, why)
    : h("span", { class: "thumb" }, image(e, images(e)[0]));
};
const errorText = (error) =>
  error.count > 1 ? `${error.text}\n(written ${error.count} times)` : error.text;
const details = (e) => [
  e.reason && whyNoImage(e) !== e.reason && h("p", null, e.reason),
  e.notes.map((text) => h("p", { class: "small" }, text)),
  e.other_screens.map((one) =>
    h("p", { class: "small" }, one.why, one.image && [" ", h("a", { href: one.image }, "See the screen")])),
  e.errors.map((error) => h("pre", null, errorText(error))),
  e.kind === "check" && h("p", { class: "small" }, TEXT.checkHelp),
];

// Arrow keys inside a group: one Tab stop, then up, down, left, right.
const arrows = (box, onmove) => {
  const items = [...box.querySelectorAll("[data-id]")];
  items.forEach((item, i) => { item.tabIndex = i ? -1 : 0; });
  box.addEventListener("focusin", (event) => {
    const item = event.target.closest("[data-id]");
    if (item) items.forEach((other) => { other.tabIndex = other === item ? 0 : -1; });
  });
  box.addEventListener("keydown", (event) => {
    const at = items.indexOf(event.target);
    if (at < 0 || event.ctrlKey || event.altKey || event.metaKey) return;
    let to = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: items.length - 1 }[event.key];
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      const down = event.key === "ArrowDown";
      const from = event.target.getBoundingClientRect();
      const best = items.map((item, i) => [i, item.getBoundingClientRect()])
        .filter(([, r]) => (down ? r.top > from.top + 5 : r.top < from.top - 5))
        .sort((a, b) => Math.abs(a[1].top - from.top) - Math.abs(b[1].top - from.top) || Math.abs(a[1].left - from.left) - Math.abs(b[1].left - from.left));
      to = best.length ? best[0][0] : at;
    }
    if (to === undefined) return;
    event.preventDefault();
    const next = items[Math.max(0, Math.min(items.length - 1, to))];
    next.focus();
    next.scrollIntoView({ block: "nearest" });
    if (onmove) onmove(next);
  });
  return box;
};
const opener = (e, cls, ...content) =>
  h("button", { type: "button", class: cls, "data-id": e.id, "aria-label": label(e), onclick: () => openViewer(e) }, content);
const nameButton = (e) =>
  opener(e, null, h("code", null, e.id), h("span", { class: "soft small" }, e.hidden ? `line ${e.line}` : nameOf(e)));

// The filter, the search and the chosen event stay when the view changes.
const ICONS = {
  gallery: "M1 1h6v6H1zM9 1h6v6H9zM1 9h6v6H1zM9 9h6v6H9z",
  list: "M1 1h4v3H1zM1 6h4v3H1zM1 11h4v3H1zM7 1h8v13H7z",
  files: "M0 1h16v2H0zM2 3h1v5H2zM7.500 3h1v9h-1zM13 3h1v5h-1zM1 7h3v3H1zM6.500 11h3v3h-3zM12 7h3v3h-3z",
};
const icon = (view) => {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("aria-hidden", "true");
  path.setAttribute("d", ICONS[view]);
  svg.append(path);
  return svg;
};
const setView = (view) => {
  STATE.view = view;
  renderBody();
  reveal();
};
const reveal = () => {
  const chosen = byId("body").querySelector(".tile[aria-current], .beam [aria-current]");
  if (chosen) chosen.scrollIntoView({ block: "center" });
};
const markCurrent = (box, id) => box.querySelectorAll("[data-id]").forEach((b) => {
  if (b.dataset.id === id) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current");
});
// Tab enters the group on the chosen event.
const startOnCurrent = (box) => {
  const chosen = box.querySelector("[aria-current]");
  if (chosen) box.querySelectorAll("[data-id]").forEach((b) => { b.tabIndex = b === chosen ? 0 : -1; });
  return box;
};
const folded = (title, events) =>
  events.length > 0 &&
  h("details", null, h("summary", null, `${title} (${events.length})`),
    arrows(h("div", { class: "names" }, events.map(nameButton))));

const groupsOf = (events) => {
  const quiet = events.filter((e) => e.kind === "ok");
  return {
    check: events.filter((e) => e.kind === "check"),
    unfired: events.filter((e) => e.kind === "unfired"),
    windows: quiet.filter((e) => e.windows.length),
    none: quiet.filter((e) => !e.windows.length && !e.hidden),
    hidden: quiet.filter((e) => !e.windows.length && e.hidden),
    left: events.filter((e) => e.kind === "left"),
  };
};

// Gallery: only the windows.
const renderGallery = (events) => {
  const groups = groupsOf(events);
  ORDER = Object.values(groups).flat();
  if (!RUN.captures) {
    const showList = () => {
      setView("list");
      byId("views").querySelector("[aria-pressed=true]").focus();
    };
    return [h("div", { class: "empty" }, h("h2", null, TEXT.noImages),
      h("p", null, "Run try-events without ", h("code", null, "--no-captures"), " to see the windows here."),
      h("button", { type: "button", onclick: showList }, "Show the list"))];
  }
  const tile = (e) =>
    opener(e, `tile ${isProblem(e) ? e.kind : ""}`, thumb(e),
      h("span", { class: "name" }, isProblem(e) && [status(e), h("br")], h("code", null, e.id), tags(e), h("br"), nameOf(e)));
  const group = (title, list) => {
    if (!list.length) return null;
    const grid = h("div", { class: "gallery" }, list.map(tile));
    markCurrent(grid, STATE.current);
    return h("section", { class: "group" }, h("h2", null, `${title} (${list.length})`), startOnCurrent(arrows(grid)));
  };
  return [
    group("To check", groups.check),
    group("Not fired", groups.unfired),
    group("Other windows", groups.windows),
    group("No window seen", groups.none),
    h("div", { class: "group" }, folded("Hidden events, no window", groups.hidden), folded("Not reached", groups.left)),
  ];
};

// List: one event at a time, with all its windows.
const windowsOf = (e) =>
  h("div", { class: "windows" }, e.windows.map((w) =>
    h("div", null,
      windowText(e, w) && h("p", { class: "small" }, windowText(e, w)),
      w.image && h("button", {
        type: "button", class: "open", onclick: () => openViewer(e, w),
        "aria-label": ["Show", e.id, "at full size", e.windows.length > 1 && windowText(e, w)].filter(Boolean).join(" "),
      }, image(e, w, "shot")))));
const renderList = (events) => {
  const groups = groupsOf(events);
  ORDER = Object.values(groups).flat();
  const titles = {
    check: "To check", unfired: "Not fired", windows: "Other windows", none: "No window seen",
    hidden: "Hidden events, no window", left: "Not reached",
  };
  const view = h("div", { class: "view", "aria-live": "polite" });
  const find = (id) => ORDER.find((e) => e.id === id);
  const show = (e) => {
    STATE.current = e.id;
    markCurrent(list, e.id);
    const why = whyNoImage(e);
    view.replaceChildren(...[
      h("div", null, h("p", null, status(e), " ", h("code", null, e.id), tags(e)), h("h2", null, nameOf(e)),
        h("p", { class: "soft small" }, place(e))),
      details(e),
      why && h("p", { class: "shot-missing" }, why),
      e.windows.length > 0 && windowsOf(e),
    ].flat(Infinity).filter(Boolean));
  };
  const list = h("div", { class: "pick-list", role: "group", "aria-label": "Events" },
    Object.entries(groups).filter(([, items]) => items.length).map(([key, items]) => [
      h("h3", null, `${titles[key]} (${items.length})`),
      items.map((e) =>
        h("button", { type: "button", "data-id": e.id, "aria-label": label(e), onclick: () => show(e) },
          h("span", { class: `status ${e.kind}`, "aria-hidden": "true" }, TEXT.mark[e.kind]),
          h("code", null, e.id), h("small", null, nameOf(e)))),
    ]));
  arrows(list, (button) => show(find(button.dataset.id)));
  show(find(STATE.current) || ORDER[0]);
  startOnCurrent(list);
  requestAnimationFrame(() => {
    const chosen = list.querySelector("[aria-current]");
    if (!chosen) return;
    const move = chosen.getBoundingClientRect().top - list.getBoundingClientRect().top;
    list.scrollTop += move - list.clientHeight / 3;
  });
  return [h("div", { class: "split" }, list, view)];
};

// By file: one beam per file, one string per event; the chosen event opens under its beam.
const KEY = {
  check: "To check", unfired: "Not fired", ok: "No error written", hidden: "Hidden event", left: "Not reached",
};
const beamKind = (e) => (e.kind === "ok" && e.hidden ? "hidden" : e.kind);
const renderFiles = (events) => {
  ORDER = events;
  const files = new Map();
  for (const e of events) files.set(e.file, [...(files.get(e.file) || []), e]);
  const fileBox = ([file, list]) => {
    const bad = list.filter(isProblem).length;
    const panel = h("div", { class: "panel-place", "aria-live": "polite" });
    const string = (e) =>
      h("button", {
        type: "button", class: `${beamKind(e)}${isProblem(e) ? " low" : ""}`, "data-id": e.id,
        "aria-label": label(e), title: `${e.id}, ${nameOf(e)}`,
        onclick: () => choose(STATE.current === e.id && panel.children.length ? null : e),
      }, h("i"), h("b", null, e.id.split(".").pop()));
    const beam = h("div", { class: "beam", role: "group", "aria-label": `Events of ${file}` }, list.map(string));
    arrows(beam, (button) => choose(list.find((e) => e.id === button.dataset.id)));
    const node = h("section", { class: "file" },
      h("div", null, h("h2", null, file.replace(/^events\//, "")),
        h("p", { class: bad ? "small" : "small soft" }, bad ? `${bad} to look at` : plural(list.length, "event"))),
      h("div", null, beam, panel));
    return { list, beam, panel, node };
  };
  const panelOf = (e) => {
    const why = whyNoImage(e);
    return h("div", { class: why ? "panel is-text" : "panel" },
      !why && h("button", {
        type: "button", class: "open", "aria-label": `Show ${e.id} at full size`, onclick: () => openViewer(e),
      }, thumb(e)),
      h("div", null, h("p", null, status(e), " ", h("code", null, e.id), tags(e)), h("h3", null, nameOf(e)),
        h("p", { class: "soft small" }, place(e)), details(e), why && h("p", null, why)));
  };
  const boxes = [...files].map(fileBox);
  const choose = (e) => {
    STATE.current = e ? e.id : null;
    for (const box of boxes) {
      markCurrent(box.beam, STATE.current);
      box.panel.replaceChildren(...(e && box.list.includes(e) ? [panelOf(e)] : []));
    }
  };
  choose(events.find((e) => e.id === STATE.current) || events.find(isProblem));
  boxes.forEach((box) => startOnCurrent(box.beam));
  const key = Object.entries(KEY).filter(([kind]) => events.some((e) => beamKind(e) === kind));
  return [
    h("ul", { class: "key", "aria-label": "Key" },
      key.map(([kind, text]) => h("li", { class: "beam" }, h("span", { class: kind }, h("b")), text))),
    boxes.map((box) => box.node),
  ];
};

// Viewer: whole captures, window after window.
const VIEWER = { shots: [], index: 0, actual: false };
const openViewer = (e, w = null) => {
  VIEWER.shots = ORDER.flatMap((one) => (images(one).length ? images(one).map((shot) => [one, shot]) : [[one, null]]));
  VIEWER.index = Math.max(0, VIEWER.shots.findIndex(([one, shot]) => one === e && (!w || shot === w)));
  VIEWER.actual = false;
  showShot();
  if (!byId("viewer").open) byId("viewer").showModal();
  byId("v-next").focus();
};
const nextProblem = () => {
  const { shots, index } = VIEWER;
  for (let i = 1; i <= shots.length; i += 1) {
    const at = (index + i) % shots.length;
    if (isProblem(shots[at][0]) && shots[at][0] !== shots[index][0] && shots[at - 1]?.[0] !== shots[at][0]) return at;
  }
  return -1;
};
const showShot = () => {
  const { shots, index, actual } = VIEWER;
  const [e, w] = shots[index];
  byId("v-title").replaceChildren(status(e), " ", h("code", null, e.id), " ", h("strong", null, nameOf(e)), " ",
    h("span", { class: "soft small" },
      [w && windowText(e, w), place(e)].filter(Boolean).join(". "), `. ${index + 1} of ${shots.length}`));
  const canvas = byId("v-canvas");
  canvas.className = actual ? "canvas actual" : "canvas";
  canvas.tabIndex = actual ? 0 : -1;
  canvas.replaceChildren(w ? image(e, w) : h("p", null, whyNoImage(e)));
  byId("v-why").replaceChildren(...details(e).flat().filter(Boolean));
  byId("v-prev").disabled = index === 0;
  byId("v-next").disabled = index === shots.length - 1;
  byId("v-problem").disabled = nextProblem() < 0;
  byId("v-size").disabled = !w;
  byId("v-size").setAttribute("aria-pressed", String(actual));
};
const goTo = (at) => {
  if (at < 0 || at >= VIEWER.shots.length) return;
  VIEWER.index = at;
  showShot();
  if (document.activeElement === document.body || document.activeElement.disabled) byId("v-close").focus();
};
const renderViewer = () => {
  const viewer = byId("viewer");
  const button = (id, text, onclick) => h("button", { type: "button", id, onclick }, text);
  const toggleSize = () => {
    VIEWER.actual = !VIEWER.actual;
    showShot();
  };
  viewer.append(
    h("p", { id: "v-title", "aria-live": "polite" }),
    h("div", { id: "v-canvas", class: "canvas" }),
    h("div", { id: "v-why", class: "why", tabindex: "0", role: "group", "aria-label": "What is known of this event" }),
    h("div", { class: "row" },
      button("v-prev", "Previous", () => goTo(VIEWER.index - 1)),
      button("v-next", "Next", () => goTo(VIEWER.index + 1)),
      button("v-problem", "Next to check (N)", () => goTo(nextProblem())),
      button("v-size", "Actual size", toggleSize),
      button("v-close", "Close", () => viewer.close())));
  viewer.addEventListener("keydown", (event) => {
    if (event.ctrlKey || event.altKey || event.metaKey || document.activeElement === byId("v-canvas")) return;
    let at;
    if (event.key === "ArrowLeft") at = VIEWER.index - 1;
    else if (event.key === "ArrowRight") at = VIEWER.index + 1;
    else if (event.key.toLowerCase() === "n") at = nextProblem();
    else return;
    event.preventDefault();
    goTo(at);
  });
  // The page goes back to the event that was on screen.
  viewer.addEventListener("close", () => {
    STATE.current = VIEWER.shots[VIEWER.index][0].id;
    renderBody();
    reveal();
    const target = [...document.querySelectorAll("#body [data-id]")]
      .find((button) => button.dataset.id === STATE.current && button.checkVisibility());
    if (target) target.focus({ preventScroll: true });
  });
};

const FILTERS = {
  all: ["All", () => true],
  check: ["To check", (e) => e.kind === "check"],
  unfired: ["Not fired", (e) => e.kind === "unfired"],
  open: ["Not closed", stayedOpen],
  hidden: ["Hidden", (e) => e.hidden],
};
const searchedText = (e) =>
  [e.id, e.hidden ? "" : e.title, e.file, ...e.errors.map((error) => error.text)].join("\n").toLowerCase();
const renderBody = () => {
  const query = STATE.query.trim().toLowerCase();
  const shown = EVENTS.filter((e) => FILTERS[STATE.filter][1](e) && searchedText(e).includes(query));
  const press = (selector, name, value) =>
    document.querySelectorAll(selector).forEach((b) => b.setAttribute("aria-pressed", String(b.dataset[name] === value)));
  press("#filters button", "filter", STATE.filter);
  press("#views button", "view", STATE.view);
  byId("shown").textContent =
    shown.length === EVENTS.length ? "" : `${shown.length} of ${plural(EVENTS.length, "event")} shown`;
  const render = { gallery: renderGallery, list: renderList, files: renderFiles }[STATE.view];
  const content = shown.length ? render(shown) : [h("p", { class: "notice" }, "No event matches.")];
  byId("body").replaceChildren(...content.flat(Infinity).filter(Boolean));
};

const reached = count((e) => e.kind !== "left");
const runTitle = () => {
  const windows = EVENTS.reduce((sum, e) => sum + images(e).length, 0);
  if (!RUN.complete) return `Stopped after ${reached} of ${plural(EVENTS.length, "event")}`;
  if (RUN.captures) return `${plural(windows, "window")} to look at`;
  return `${plural(count((e) => e.state === "fired"), "event")} fired, no images`;
};
const renderHeader = () => {
  const check = count((e) => e.kind === "check");
  const results = [`${count((e) => e.state === "fired")} of ${plural(EVENTS.length, "event")} fired`, check && `${check} to check`];
  const facts = {
    Results: results.filter(Boolean).join(", "),
    Duration: formatTime(RUN.seconds),
    "Game version": RUN.game_version || TEXT.unknown,
    "Starting save": RUN.save,
  };
  byId("run-title").textContent = runTitle();
  document.title = `${runTitle()}, ${RUN.mod}`;
  byId("run-subtitle").textContent = [RUN.mod, formatDate(RUN.started_at)].filter(Boolean).join(", ");
  byId("run-facts").append(...Object.entries(facts).map(([name, value]) =>
    h("div", null, h("dt", null, name), h("dd", null, value))));
};
const renderMain = () => {
  const search = h("input", {
    type: "search", id: "search", "aria-label": "Search events and errors", placeholder: "Search events and errors",
    oninput: () => {
      STATE.query = search.value;
      renderBody();
    },
  });
  const filter = ([key, [text, test]]) => {
    const setFilter = () => {
      STATE.filter = key;
      renderBody();
    };
    return h("button", { type: "button", "data-filter": key, onclick: setFilter }, `${text} ${count(test)}`);
  };
  const usedFilters = Object.entries(FILTERS).filter(([key, [, test]]) => key !== "open" || count(test));
  const { loading_errors: loading, file_problems: problems } = RUN;
  byId("main").append(...[
    !RUN.complete && h("p", { class: "banner" }, h("strong", null, "This run is not complete. "),
      RUN.stopped || "It did not end.", ` The results of ${plural(reached, "event")} are kept.`),
    problems.length > 0 && h("p", { class: "banner" }, h("strong", null, "Some events may be missing. "), problems.join(" ")),
    h("div", { class: "toolbar" },
      h("div", { id: "views", role: "group", "aria-label": "View" }, Object.entries(VIEWS).map(([view, text]) =>
        h("button", { type: "button", "data-view": view, onclick: () => setView(view) }, icon(view), text))),
      search),
    h("div", { class: "row", id: "filters", role: "group", "aria-label": "Show" }, usedFilters.map(filter)),
    h("p", { class: "soft small", id: "shown", role: "status" }),
    h("div", { id: "body" }),
    h("section", { id: "sections" },
      loading.length > 0 && h("details", null,
        h("summary", null, `${plural(loading.length, "error")} written while the game was loading`),
        h("p", null, "Written before any event was fired. They are not repeated under an event."),
        h("pre", null, loading.map(errorText).join("\n"))),
      h("details", null, h("summary", null, "What this run does not check"),
        h("p", null, "This page does not say if an event is good or broken. An error can come only from the way the " +
          "event was fired, and an event without an error can still be wrong."),
        h("p", null, "Each event was fired once from the console, for the played character. The run does not check " +
          "the options, the conditions that make the events fire, or their balance."))),
  ].filter(Boolean));
};

renderHeader();
renderMain();
renderViewer();
renderBody();

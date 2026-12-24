// Header of the run, list of tests, and the sections below it.
// Texts from tests, mods and the game only ever become text nodes or attribute values:
// this page never builds HTML from a string.
const DATA = JSON.parse(document.getElementById("report-data").textContent);
const { run, tests } = DATA;
const byId = (id) => document.getElementById(id);

const h = (tag, props, ...children) => {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return node;
};

const formatTime = (seconds) => {
  if (seconds === null || seconds === undefined) return TEXT.unknown;
  if (seconds < 10) return `${seconds.toFixed(1)} s`;
  const total = Math.round(seconds);
  return total < 60 ? `${total} s` : `${Math.floor(total / 60)} min ${total % 60} s`;
};
const formatSize = (bytes) => {
  if (bytes === null || bytes === undefined) return TEXT.unknown;
  if (!bytes) return "0 MB";
  const mb = bytes / 1e6;
  if (mb >= 999.5) return `${(mb / 1000).toFixed(1)} GB`;
  return mb < 9.95 ? `${mb.toFixed(1)} MB` : `${Math.round(mb)} MB`;
};
const formatDate = (iso) => {
  const m = /^(\d{4})-(\d\d)-(\d\d)T(\d\d:\d\d)/.exec(iso || "");
  return m ? `${+m[3]} ${TEXT.months[m[2] - 1]} ${m[1]}, ${m[4]}` : null;
};

const isFailure = (test) => test.outcome === "failed" || test.outcome === "error";
// A test tried again has one entry per attempt; only the last one counts as the test.
const lastAttempts = tests.filter((test) => !test.superseded);
const count = (...outcomes) => lastAttempts.filter((t) => outcomes.includes(t.outcome)).length;
const statusLabel = (outcome) =>
  h("span", { class: `status ${outcome}` }, TEXT.status[outcome] || outcome);
const resultsText = () =>
  Object.keys(TEXT.counts)
    .filter((o) => count(o) || o === "passed" || o === "failed")
    .map((o) => `${count(o)} ${TEXT.counts[o]}`)
    .join(", ");
const diskTotal = () => run.disk && run.disk.reduce((sum, part) => sum + part.bytes, 0);
const datesText = () =>
  run.start_date || run.end_date
    ? TEXT.dates(run.start_date || TEXT.unknown, run.end_date || TEXT.unknown)
    : run.launch_error ? TEXT.notReached : TEXT.unknown;

const runTitle = () => {
  if (run.launch_error) return TEXT.title.notStarted;
  if (!tests.length) return TEXT.title.noTest;
  const failed = count("failed", "error");
  if (failed) return TEXT.title.failures(failed, lastAttempts.length);
  return count("flaky") ? TEXT.title.flaky(count("flaky")) : TEXT.title.noFailure;
};

const renderHeader = () => {
  const title = runTitle();
  const subtitle = [run.series, formatDate(run.started_at)].filter(Boolean).join(", ");
  document.title = [title, run.series].filter(Boolean).join(" - ");
  byId("run-title").textContent = title;
  byId("run-subtitle").textContent = subtitle;
  const facts = [
    [TEXT.facts.results, tests.length ? resultsText() : TEXT.title.noTest],
    [TEXT.facts.duration, [formatTime(run.seconds), run.estimate].filter(Boolean).join(", ")],
    [TEXT.facts.gameVersion, run.game_version || TEXT.unknown],
    [TEXT.facts.save, run.save || TEXT.none],
    [TEXT.facts.dates, datesText()],
    [TEXT.facts.disk, formatSize(diskTotal())],
  ];
  byId("run-facts").replaceChildren(
    ...facts.map(([name, value]) => h("div", null, h("dt", null, name), h("dd", null, value))),
  );
};

const bar = (share, slow) => {
  const fill = h("i");
  fill.style.width = `${Math.max(0, Math.min(1, share || 0)) * 100}%`;
  return h("span", { class: slow ? "track is-slow" : "track", "aria-hidden": "true" }, fill);
};

const picture = (file, alt) => {
  const image = h("img", { class: "shot", src: file.href, alt, loading: "lazy", decoding: "async" });
  const link = h("a", { href: file.href, target: "_blank", rel: "noopener" }, image);
  image.addEventListener("error", () =>
    link.replaceWith(h("p", { class: "shot-missing" }, TEXT.missingImage(file.name))));
  return link;
};

const closeButton = (dialog) =>
  h("button", { type: "button", onclick: () => dialog.close() }, TEXT.close);

const showFailureSave = (test) => {
  const dialog = byId("save-dialog");
  dialog.replaceChildren(
    h("h2", { id: "save-dialog-title" }, TEXT.failureSave.title),
    h("p", null, TEXT.failureSave.intro),
    h("pre", null, test.failure_save),
    h("ol", null, TEXT.failureSave.steps.map((step) => h("li", null, step))),
    closeButton(dialog),
  );
  dialog.showModal();
};

let messageTimer;
const say = (text) => {
  byId("message").textContent = text;
  clearTimeout(messageTimer);
  messageTimer = setTimeout(() => byId("message").replaceChildren(), 3500);
};

const showSummary = (test) => {
  const dialog = byId("copy-dialog");
  const text = h("textarea", { readonly: true, rows: 12, "aria-labelledby": "copy-dialog-title" });
  text.value = test.summary;
  dialog.replaceChildren(
    h("h2", { id: "copy-dialog-title" }, TEXT.copy.title),
    h("p", null, TEXT.copy.intro),
    text,
    closeButton(dialog),
  );
  dialog.showModal();
  text.focus();
  text.select();
  text.scrollTop = 0;
};

// Browsers can refuse the clipboard: the text is then shown, already selected.
const copySummary = async (test) => {
  try {
    await navigator.clipboard.writeText(test.summary);
  } catch {
    showSummary(test);
    return;
  }
  say(TEXT.copied);
};

const replayLink = (test) => `#test=${tests.indexOf(test)}`;
const failureActions = (test) => [
  h("button", { type: "button", onclick: () => copySummary(test) }, TEXT.copySummary),
  test.failure_save &&
    h("button", { type: "button", onclick: () => showFailureSave(test) }, TEXT.showFailureSave),
];

const failedStepText = (test) => {
  if (!test.step_count) return null;
  if (!test.failed_step) return h("p", null, TEXT.failedBefore);
  const text = test.failed_in_step ? TEXT.failedAt : TEXT.failedAfter;
  return h("p", null, text(test.failed_step, test.step_count), h("code", null, test.failed_label));
};

const captureLinks = (test) =>
  test.captures.length > 0 &&
  h("div", null,
    h("p", null, h("strong", null, TEXT.otherCaptures)),
    h("ul", { class: "links" }, test.captures.map((file) =>
      h("li", null, file.href
        ? h("a", { href: file.href, target: "_blank", rel: "noopener" }, file.name)
        : file.name))));

const failureCapture = (test) => {
  if (test.failure_capture) return picture(test.failure_capture, TEXT.failureCapture(test.name));
  return test.failure_capture_note &&
    h("p", { class: "small soft" }, TEXT.noFailureCapture(test.failure_capture_note));
};

const failureBox = (test) => {
  const capture = failureCapture(test);
  return h("div", { class: capture ? "failure" : "failure is-text" },
    capture && h("div", null, capture),
    h("div", null,
      test.error && h("pre", { tabindex: "0" }, test.error),
      failedStepText(test),
      captureLinks(test),
      test.failure_save_note &&
        h("p", { class: "small soft" }, TEXT.noFailureSave(test.failure_save_note)),
      h("div", { class: "row" },
        h("a", { class: "button go", href: replayLink(test) }, TEXT.replay.open),
        failureActions(test))));
};

const longest = Math.max(1e-9, ...tests.map((t) => t.seconds || 0));
const testSummary = (test) => {
  const notes = [
    test.file,
    test.attempt && TEXT.attempt(test.attempt),
    test.fresh_save && TEXT.freshSave,
  ].filter(Boolean).join(", ");
  return [
    statusLabel(test.outcome),
    h("span", null,
      h("code", null, test.name),
      h("br"),
      h("span", { class: "soft small" }, notes, test.skip_reason && `. ${test.skip_reason}`)),
    test.outcome === "skipped" ? h("span") : bar(test.seconds / longest, test.slow),
    h("span", { class: "time" },
      test.outcome === "skipped" ? TEXT.notRun : formatTime(test.seconds),
      test.slow && [h("br"), h("span", { class: "slow small" }, TEXT.slowStep)]),
  ];
};
const testRow = (test) => h("a", { class: "test", href: replayLink(test) }, testSummary(test));
// When the game did not start, its error is shown once above the list.
const hasFailureBox = (test) => isFailure(test) && !(run.launch_error && test.outcome === "error");
const testItem = (test) => h("li", null, testRow(test), hasFailureBox(test) && failureBox(test));
const listRank = (test) => (isFailure(test) ? 0 : test.outcome === "flaky" ? 1 : 2);
const inListOrder = () => [...tests].sort((a, b) => listRank(a) - listRank(b));

const FILTERS = {
  all: () => true,
  failed: isFailure,
  passed: (test) => test.outcome === "passed",
  skipped: (test) => test.outcome === "skipped",
};
const shownTests = { filter: "all", query: "" };
const searchedText = (test) =>
  [test.file, test.name, ...test.commands].join("\n").toLowerCase();

const applyFilters = (items) => {
  const query = shownTests.query.trim().toLowerCase();
  let shown = 0;
  for (const { test, node, text } of items) {
    const match = FILTERS[shownTests.filter](test) && text.includes(query);
    node.hidden = !match;
    if (match) shown += 1;
  }
  for (const button of document.querySelectorAll("#filters button")) {
    button.setAttribute("aria-pressed", String(button.dataset.filter === shownTests.filter));
  }
  byId("shown-count").textContent = TEXT.shown(shown, items.length);
  byId("nothing-found").hidden = shown > 0;
};

const listControls = (items) => {
  const search = h("input", {
    type: "search",
    id: "search",
    "aria-label": TEXT.search,
    placeholder: TEXT.search,
    oninput: () => {
      shownTests.query = search.value;
      applyFilters(items);
    },
  });
  const filterButton = (name) =>
    h("button", {
      type: "button",
      "data-filter": name,
      onclick: () => {
        shownTests.filter = name;
        applyFilters(items);
      },
    }, `${TEXT.filter[name]} ${tests.filter(FILTERS[name]).length}`);
  const showAll = () => {
    Object.assign(shownTests, { filter: "all", query: "" });
    search.value = "";
    applyFilters(items);
    search.focus();
  };
  return [
    h("div", { class: "row controls" },
      search,
      h("div", { class: "row", id: "filters", role: "group", "aria-label": TEXT.filters },
        Object.keys(FILTERS).map(filterButton))),
    h("p", { class: "soft small", id: "shown-count", role: "status" }),
    h("p", { class: "notice", id: "nothing-found", hidden: true },
      TEXT.nothingFound, " ",
      h("button", { type: "button", onclick: showAll }, TEXT.showAll)),
  ];
};

const section = (title, ...content) =>
  h("details", null, h("summary", null, title), ...content);
const errorLines = (lines) => [
  h("pre", null, lines.shown.join("\n")),
  lines.more > 0 && h("p", { class: "soft" }, TEXT.moreLines(lines.more)),
];
const definitions = (pairs) =>
  pairs.filter(([, value]) => value && value.length).map(([name, value]) =>
    h("p", null, `${name}: `, Array.isArray(value)
      ? value.flatMap((item, i) => [i ? ", " : null, h("code", null, item)])
      : value));

const diskSection = () => {
  if (!run.disk) return section(TEXT.sections.disk, h("p", null, TEXT.diskUnknown));
  if (!run.disk.length) return section(TEXT.sections.disk, h("p", null, TEXT.diskNothing));
  const biggest = Math.max(1, ...run.disk.map((part) => part.bytes));
  return section(TEXT.sections.disk, h("div", { class: "disk" }, run.disk.map((part) => {
    const label = TEXT.diskParts[part.key];
    return [
      h("span", null, label(part.count)),
      bar(part.bytes / biggest),
      h("b", null, formatSize(part.bytes)),
    ];
  })));
};

const guardianSection = () => {
  const { note, restored, removed, moved, anomalies } = run.guardian;
  const lists = definitions([
    [TEXT.guardian.restored, restored],
    [TEXT.guardian.removed, removed],
    [TEXT.guardian.moved, moved],
    [TEXT.guardian.anomalies, anomalies],
  ]);
  return section(TEXT.sections.guardian,
    note && h("p", null, note),
    lists.length ? lists : !note && h("p", null, TEXT.guardian.nothing));
};

const bottomSections = () => [
  diskSection(),
  guardianSection(),
  run.loading_errors.shown.length > 0 &&
    section(TEXT.sections.loading(run.loading_errors.shown.length + run.loading_errors.more),
      ...errorLines(run.loading_errors)),
  (run.mod_loading_errors.shown.length > 0 || run.mod_problems.length > 0) &&
    section(TEXT.sections.mods,
      run.mod_loading_errors.shown.length > 0 && errorLines(run.mod_loading_errors),
      run.mod_problems.map((problem) => h("p", null, problem))),
  run.shutdown_errors.shown.length > 0 &&
    section(TEXT.sections.shutdown(run.shutdown_errors.shown.length + run.shutdown_errors.more),
      ...errorLines(run.shutdown_errors)),
  section(TEXT.sections.run, ...definitions([
    [TEXT.puppetking, run.puppetking_version],
    [TEXT.isolation, run.isolation && (run.reload_count
      ? `${run.isolation} (${TEXT.reloads(run.reload_count, formatTime(run.reload_seconds))})`
      : run.isolation)],
    [TEXT.retries, run.retries],
    [TEXT.keptOpen, run.kept_open && TEXT.keptOpenText(
      formatTime(run.kept_open.seconds), run.kept_open.test, run.kept_open.ended_by)],
  ])),
].filter(Boolean);

const renderList = () => {
  const list = byId("view-list");
  if (run.launch_error) {
    list.append(
      h("div", { class: "error-box" },
        h("b", null, TEXT.launch.label), h("pre", null, run.launch_error)),
      h("p", null, tests.length ? TEXT.launch.help : `${TEXT.launch.noTest} ${TEXT.launch.help}`));
  } else if (!tests.length) {
    list.append(h("p", null, TEXT.noTestRecorded));
  }
  if (run.log_silence) list.append(h("p", "log-silence", TEXT.logSilence(run.log_silence)));
  const items = inListOrder().map((test) =>
    ({ test, node: testItem(test), text: searchedText(test) }));
  const withControls = items.length > 0 && !run.launch_error;
  if (withControls) list.append(...listControls(items));
  list.append(
    h("ul", { class: "tests", id: "tests" }, items.map((item) => item.node)),
    h("section", { id: "sections" }, bottomSections()));
  if (withControls) applyFilters(items);
};

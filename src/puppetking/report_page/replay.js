// Replay of one test: its steps as strings, the screen before and after, the details.
const R = TEXT.replay;
const replay = { test: null, index: 0, mode: "side" };
let listScroll = 0;

const kindName = (step) => R.kinds[step.kind] || step.kind;
const isFailedEntry = (test, step) =>
  step.kind === "failure" || (test.failed_in_step && step.number === test.failed_step);
const failedIndex = (test) => test.steps.findIndex((step) => isFailedEntry(test, step));
const hasGameErrors = (step) => Boolean(step.game_errors);
const imageFile = (href) => ({ href, name: decodeURIComponent(href.split("/").pop()) });

const stringItem = (test, step, index, longestStep) => {
  const failed = isFailedEntry(test, step);
  const string = h("i");
  string.style.height = `${8 + ((step.seconds || 0) / longestStep) * 56}px`;
  const marks = [
    step.phase && h("span", { class: "soft" }, R.phases[step.phase] || step.phase),
    step.failed && !failed && h("span", { class: "bad" }, R.failed),
    hasGameErrors(step) && h("span", { class: "bad" }, R.gameError),
    step.slow && h("span", { class: "slow" }, R.slow),
  ];
  return h("li", null,
    h("button", {
      type: "button",
      class: failed && "is-failed",
      title: step.label,
      onclick: () => showStep(index),
    },
    string,
    h("b", null, failed ? "✕" : step.number),
    h("span", null, kindName(step)),
    step.seconds !== undefined && h("span", { class: "soft" }, formatTime(step.seconds)),
    marks));
};

const stepStrings = (test) => {
  const longestStep = Math.max(1e-9, ...test.steps.map((step) => step.seconds || 0));
  return [
    h("nav", { class: "strings", "aria-label": R.steps },
      h("ol", null, test.steps.map((step, i) => stringItem(test, step, i, longestStep)))),
    h("p", { class: "small soft" }, R.help),
  ];
};

const figure = (href, caption, alt) =>
  h("figure", null, picture(imageFile(href), alt), h("figcaption", null, caption));
const missingFigure = (when) =>
  h("figure", null, h("p", { class: "no-picture" }, R.captureMissing[when]));
const withDate = (caption, date) => (date ? `${caption}, ${date}` : caption);

const noPicture = (test) => {
  let title = R.noCapture;
  let help = null;
  if (test.images === "deleted") [title, help] = [R.capturesDeleted, R.capturesDeletedHelp];
  else if (run.trace_note) help = run.trace_note;
  else if (run.trace_mode === "off") [title, help] = [R.capturesOff, R.capturesOffHelp];
  return h("div", { class: "no-picture" }, h("strong", null, title), help && h("p", null, help));
};

const modeButtons = () =>
  Object.keys(R.modes).map((mode) =>
    h("button", {
      type: "button",
      "data-mode": mode,
      "aria-pressed": String(replay.mode === mode),
      onclick: () => setMode(mode),
    }, R.modes[mode]));

const hasCaptures = (test) =>
  Boolean(test.image_start) || test.steps.some((step) => step.before || step.after);

const BLINK_MS = 900;
let blinkTimer = null;
const stopBlinking = () => {
  clearInterval(blinkTimer);
  blinkTimer = null;
};
// Both pictures are in the same place and only one is visible, so a change stands out.
const blinkingPictures = (first, second) => {
  const pictures = h("div", { class: "pictures blink" }, first, second);
  blinkTimer = setInterval(() => pictures.classList.toggle("is-second"), BLINK_MS);
  return pictures;
};

const stepPictures = (step) => {
  const { before, after } = step;
  const mode = replay.mode;
  const alt = (when) => R.screenAt(when, step.number);
  const showBefore = () => before
    ? figure(before, withDate(R.before, step.from), alt(R.before))
    : missingFigure("before");
  const showAfter = () => after
    ? figure(after, withDate(R.after, step.to), alt(R.after))
    : missingFigure("after");
  if (before === after) {
    return [
      h("strong", null, R.unchanged),
      h("div", { class: "pictures" }, figure(after, withDate(`${R.before} / ${R.after}`, step.to), alt(R.after))),
    ];
  }
  return [
    h("div", { class: "row", role: "group", "aria-label": R.captures }, modeButtons()),
    mode === "blink" && before && after
      ? blinkingPictures(showBefore(), showAfter())
      : h("div", { class: mode === "blink" ? "pictures side" : `pictures ${mode}` },
        mode !== "after" && showBefore(),
        mode !== "before" && showAfter()),
  ];
};

const stage = (test, step) => {
  if (step.before || step.after) return stepPictures(step);
  if (isFailedEntry(test, step) && test.failure_capture) {
    return h("div", { class: "pictures" },
      figure(test.failure_capture.href, R.atFailure, TEXT.failureCapture(test.name)));
  }
  if (step.kind !== "failure") return noPicture(test);
  const note = test.failure_capture_note &&
    h("p", null, TEXT.noFailureCapture(test.failure_capture_note));
  const earlier = test.steps[replay.index - 1];
  const last = earlier ? earlier.after : test.image_start;
  if (last) {
    const alt = earlier ? R.screenAt(R.after, earlier.number) : R.startOfTest;
    return [note, h("div", { class: "pictures" }, figure(last, R.beforeFailure, alt))];
  }
  return note ? h("div", { class: "no-picture" }, note) : noPicture(test);
};

const block = (title, className, ...content) =>
  h("section", null, h("h3", { class: className }, title), ...content);

const replyText = (command) => {
  if (command.status === "missing") return h("p", { class: "soft" }, R.noReply);
  if (command.reply === undefined) return null;
  return command.reply ? h("pre", null, command.reply) : h("p", { class: "soft" }, R.emptyReply);
};
const consoleReply = (step) => {
  if (step.result !== undefined) {
    return block(R.reply, null, replyText({ reply: step.result }));
  }
  // A wait sends the same command every day: the same reply is shown once.
  const replies = new Map();
  for (const command of step.commands || []) {
    if (command.probe || !replyText(command)) continue;
    const key = JSON.stringify([command.text, command.status, command.reply]);
    const seen = replies.get(key) || { command, times: 0 };
    replies.set(key, { command, times: seen.times + 1 });
  }
  if (!replies.size) return null;
  return block(R.reply, null, [...replies.values()].map(({ command, times }) => [
    (replies.size > 1 || times > 1) && h("p", null,
      h("code", null, command.text), times > 1 && ` (${R.repeated(times)})`),
    replyText(command),
  ]));
};
const errorBlock = (title, lines, more) =>
  block(title, "bad", errorLines({ shown: lines, more: more || 0 }));

const failureDetails = (test, step) => {
  const earlier = test.steps.slice(0, replay.index).findIndex(hasGameErrors);
  return [
    h("div", { class: "error-box" },
      h("b", null, step.kind === "failure" ? R.error : R.failedHere), h("pre", null, test.error || TEXT.unknown)),
    earlier >= 0 && h("p", null, h("button", { type: "button", onclick: () => jumpToStep(earlier) },
      R.earlierError(test.steps[earlier].number))),
    step.kind === "failure" && h("p", null, R.failureIntro),
  ];
};

const stepDates = (step) => {
  if (!step.from && !step.to) return null;
  return TEXT.dates(step.from || TEXT.unknown, step.to || TEXT.unknown);
};
const stepFacts = (step) => {
  const time = [formatTime(step.seconds), step.usual && R.usually(formatTime(step.usual))];
  const facts = [
    [R.result, step.failed ? R.failed : R.results[step.kind] || R.done],
    [R.time, [time.filter(Boolean).join(", "),
      step.slow && [" ", h("span", { class: "slow" }, R.slow)]]],
    [R.date, stepDates(step)],
    [R.namedStep, step.path && step.path.join(" > ")],
    [R.file, step.file && [h("code", null, step.file),
      step.file_bytes && ` (${formatSize(step.file_bytes)})`]],
  ];
  return h("dl", null, facts.filter(([, value]) => value).map(([name, value]) =>
    [h("dt", null, name), h("dd", null, value)]));
};

const details = (test, step) => {
  const failed = isFailedEntry(test, step);
  const isLast = replay.index === test.steps.length - 1;
  return [
    h("div", null,
      h("h2", { id: "step-title" }, step.kind === "failure"
        ? R.failureTitle
        : R.stepTitle(step.number, kindName(step))),
      step.label && h("code", null, step.label)),
    failed && failureDetails(test, step),
    step.failed && !failed && h("div", { class: "error-box" },
      h("b", null, R.stepFailed), step.error && h("pre", null, step.error)),
    step.kind !== "failure" && stepFacts(step),
    hasGameErrors(step) && errorBlock(R.newErrors, step.game_errors, step.game_errors_more),
    (failed || (isLast && failedIndex(test) < 0)) && test.late_errors.shown.length > 0 &&
      errorBlock(R.lateErrors, test.late_errors.shown, test.late_errors.more),
    consoleReply(step),
    step.log && block(R.log, null, errorLines({ shown: step.log, more: step.log_more || 0 })),
    step.commands && block(R.sent, null,
      h("pre", null, step.commands.map((c) => c.text + (c.probe ? R.probe : "")).join("\n"))),
  ];
};

const startText = (test) => {
  if (!test.uses_game) return null;
  if (test.fresh_save_status) return R.freshSave[test.fresh_save_status];
  if (!test.previous_test) return R.firstTest;
  return [R.sharedGame, h("code", null, test.previous_test)];
};
const nextFailure = (test) => {
  const failures = inListOrder().filter(isFailure);
  const next = failures[(failures.indexOf(test) + 1) % failures.length];
  return next && next !== test ? next : null;
};
const nothingToReplay = (test) => {
  if (test.outcome === "skipped") {
    return test.skip_reason ? `${R.skipped} ${test.skip_reason}` : R.skipped;
  }
  return test.uses_game ? R.noStep : R.noGame;
};

const renderReplay = (test) => {
  const next = nextFailure(test);
  const place = [test.file, test.attempt && TEXT.attempt(test.attempt), test.outcome !== "skipped" && formatTime(test.seconds)];
  byId("view-replay").replaceChildren(...[
    h("div", { class: "row" },
      h("a", { class: "button", href: "#list" }, R.back),
      h("span", { class: "grow" }),
      isFailure(test) && failureActions(test),
      next && h("a", { class: "button", href: replayLink(next) }, R.next)),
    h("div", { class: "row replay-title" },
      h("h2", { id: "replay-title", tabindex: "-1" }, test.name),
      statusLabel(test.outcome),
      h("span", { class: "soft" }, place.filter(Boolean).join(", "), ". ", startText(test))),
    test.steps.length
      ? [
        stepStrings(test),
        h("div", { class: test.uses_game ? "replay" : "replay is-text" },
          test.uses_game && h("section", { class: "stage", id: "stage", "aria-label": R.captures }),
          h("section", { class: "details", id: "details", "aria-labelledby": "step-title" })),
      ]
      : [
        h("p", { class: "notice" }, nothingToReplay(test)),
        test.image_start && h("div", { class: "stage" }, h("div", { class: "pictures" },
          figure(test.image_start, R.startOfTest, R.startOfTest))),
      ],
    test.captures.length > 0 && h("div", { id: "other-captures" }, captureLinks(test)),
  ].flat(Infinity).filter(Boolean));
};

const append = (node, content) =>
  node.replaceChildren(...[content].flat(Infinity).filter(Boolean));
const renderStage = () => {
  stopBlinking();
  if (!byId("stage")) return;
  append(byId("stage"), [
    stage(replay.test, replay.test.steps[replay.index]),
    hasCaptures(replay.test) && h("div", { class: "row slideshow-button" },
      h("button", { type: "button", onclick: () => openSlideshow(replay.test) }, R.playSlideshow)),
  ]);
};

const setMode = (mode) => {
  replay.mode = mode;
  renderStage();
  const button = document.querySelector(`[data-mode="${mode}"]`);
  if (button) button.focus();
};

const markCurrentStep = () => {
  const strip = document.querySelector(".strings");
  const buttons = [...strip.querySelectorAll("button")];
  const hadFocus = strip.contains(document.activeElement);
  buttons.forEach((button, i) => {
    button.tabIndex = i === replay.index ? 0 : -1;
    if (i === replay.index) button.setAttribute("aria-current", "step");
    else button.removeAttribute("aria-current");
  });
  const button = buttons[replay.index];
  if (hadFocus) button.focus({ preventScroll: true });
  const place = button.getBoundingClientRect();
  const visible = strip.getBoundingClientRect();
  if (place.right > visible.right) strip.scrollLeft += place.right - visible.right;
  if (place.left < visible.left) strip.scrollLeft += place.left - visible.left;
};

const showStep = (index) => {
  const { test } = replay;
  if (!test || !test.steps.length) return;
  replay.index = Math.max(0, Math.min(test.steps.length - 1, index));
  markCurrentStep();
  renderStage();
  append(byId("details"), details(test, test.steps[replay.index]));
  // The address keeps the step without a new entry: "back" always returns to the list.
  try {
    history.replaceState(null, "", `${replayLink(test)}&step=${replay.index + 1}`);
  } catch {
    // Some browsers refuse too many changes in a row, for example with an arrow key held down.
  }
};
const jumpToStep = (index) => {
  showStep(index);
  document.querySelector(".strings [aria-current]").focus();
};

const showList = () => {
  const opened = replay.test;
  replay.test = null;
  stopBlinking();
  byId("view-replay").hidden = true;
  byId("view-list").hidden = false;
  byId("top").classList.remove("slim");
  renderHeader();
  if (!opened) return;
  scrollTo(0, listScroll);
  const row = document.querySelector(`#tests a.test[href="${replayLink(opened)}"]`);
  if (row) row.focus({ preventScroll: true });
};

const showReplay = (test, index) => {
  if (!replay.test) listScroll = lastListScroll;
  // Another test opens with both screens side by side: nothing moves until asked.
  if (replay.test !== test) replay.mode = "side";
  replay.test = test;
  byId("view-list").hidden = true;
  byId("view-replay").hidden = false;
  byId("top").classList.add("slim");
  renderReplay(test);
  document.title = `${test.name} - ${TEXT.status[test.outcome] || test.outcome}`;
  showStep(index === null ? Math.max(0, failedIndex(test)) : index);
  scrollTo(0, 0);
  byId("replay-title").focus({ preventScroll: true });
};

// Views follow the address: "#test=3" or "#test=3&step=5", anything else is the list.
let lastListScroll = 0;
addEventListener("scroll", () => {
  if (!replay.test) lastListScroll = scrollY;
}, { passive: true });
const route = () => {
  const match = /^#test=(\d+)(?:&step=(\d+))?$/.exec(location.hash);
  const test = match && tests[Number(match[1])];
  if (test) showReplay(test, match[2] ? Number(match[2]) - 1 : null);
  else showList();
};

const onKey = (event) => {
  const move = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
  if (!move || !replay.test) return;
  if (event.ctrlKey || event.altKey || event.metaKey || event.shiftKey) return;
  if (event.target.closest("input, select, textarea, dialog")) return;
  event.preventDefault();
  showStep(replay.index + move);
};

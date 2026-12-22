// Slideshow of a whole test: the screen at the start, then one screen per step.
const L = TEXT.slideshow;
const SPEEDS = { slow: 2500, normal: 1400, fast: 700 };
const slideshow = { slides: [], index: 0, timer: null, speed: "normal" };

const testSlides = (test) => {
  const first = test.steps[0];
  const start = test.image_start || (first && first.before);
  let last = start;
  const slides = [{ image: start, title: L.start, label: test.name }];
  for (const step of test.steps) {
    const failed = isFailedEntry(test, step);
    const ended = step.kind === "failure"
      ? test.failure_capture && test.failure_capture.href
      : step.after;
    // A failure without its own capture still shows the last screen before it.
    const image = ended || (step.kind === "failure" ? last : null);
    if (image) last = image;
    slides.push({
      image,
      failed: failed || step.failed,
      title: step.kind === "failure"
        ? R.failureTitle
        : L.step(step.number, test.step_count, kindName(step)),
      label: step.label,
      result: step.failed ? R.failed : failed ? null : R.results[step.kind] || R.done,
      error: failed ? test.error : step.error,
    });
  }
  return slides;
};

const showSlide = () => {
  const { slides, index, timer } = slideshow;
  const slide = slides[index];
  const image = slide.image && h("img", { src: slide.image, alt: slide.title });
  const missing = () => h("p", null, L.noImage);
  if (image) image.addEventListener("error", () => image.replaceWith(missing()));
  byId("slide-picture").replaceChildren(image || missing());
  append(byId("slide-caption"), [
    h("strong", { id: "slide-title", class: slide.failed && "bad" },
      slide.failed && "✕ ", slide.title),
    slide.label && h("code", null, slide.label),
    slide.result && h("p", null, slide.result),
    slide.error && h("p", { class: "bad" }, slide.error.split("\n")[0]),
  ]);
  byId("slide-caption").setAttribute("aria-live", timer ? "off" : "polite");
  byId("slide-play").textContent = timer ? L.pause : L.play;
  byId("slide-previous").disabled = index === 0;
  byId("slide-next").disabled = index === slides.length - 1;
  const next = slides[index + 1];
  if (next && next.image) new Image().src = next.image;
};

const pauseSlideshow = () => {
  clearInterval(slideshow.timer);
  slideshow.timer = null;
};
const playSlideshow = () => {
  pauseSlideshow();
  const last = slideshow.slides.length - 1;
  if (slideshow.index >= last) slideshow.index = 0;
  slideshow.timer = setInterval(() => {
    slideshow.index = Math.min(last, slideshow.index + 1);
    if (slideshow.index === last) pauseSlideshow();
    showSlide();
  }, SPEEDS[slideshow.speed]);
  showSlide();
};
const moveSlide = (move) => {
  pauseSlideshow();
  slideshow.index = Math.max(0, Math.min(slideshow.slides.length - 1, slideshow.index + move));
  showSlide();
};

const openSlideshow = (test) => {
  slideshow.slides = testSlides(test);
  slideshow.index = 0;
  byId("slideshow").showModal();
  playSlideshow();
  byId("slide-play").focus();
};

const renderSlideshow = () => {
  const dialog = byId("slideshow");
  const button = (id, text, onclick) => h("button", { type: "button", id, onclick }, text);
  const speed = h("select", {
    onchange: () => {
      slideshow.speed = speed.value;
      if (slideshow.timer) playSlideshow();
    },
  }, Object.entries(L.speeds).map(([value, text]) =>
    h("option", { value, selected: value === slideshow.speed }, text)));
  dialog.append(
    h("div", { id: "slide-picture" }),
    h("div", { id: "slide-caption" }),
    h("div", { class: "row" },
      button("slide-previous", L.previous, () => moveSlide(-1)),
      button("slide-play", L.play, () => {
        if (!slideshow.timer) return playSlideshow();
        pauseSlideshow();
        return showSlide();
      }),
      button("slide-next", L.next, () => moveSlide(1)),
      h("label", null, L.speed, speed),
      h("span", { class: "grow" }),
      closeButton(dialog)));
  dialog.addEventListener("close", pauseSlideshow);
  dialog.addEventListener("keydown", (event) => {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!move || event.target === speed || event.ctrlKey || event.altKey || event.metaKey) return;
    event.preventDefault();
    moveSlide(move);
  });
};

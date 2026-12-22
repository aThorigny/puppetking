renderHeader();
renderList();
renderSlideshow();
addEventListener("hashchange", route);
document.addEventListener("keydown", onKey);
route();

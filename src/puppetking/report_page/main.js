renderHeader();
renderList();
addEventListener("hashchange", route);
document.addEventListener("keydown", onKey);
route();

// Applies the saved or preferred theme before the page paints.
(function () {
  var t = null;
  try { t = localStorage.getItem("skyfold-theme"); } catch (e) { /* private mode */ }
  if (t !== "light" && t !== "dark") {
    t = window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
  }
  document.documentElement.setAttribute("data-theme", t);
})();

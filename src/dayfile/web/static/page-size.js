// Cards per page on the Log. Runs in <head>, before the page draws: with no size in the address,
// reopen the size this browser chose last (from the newest events). A size in the address wins.
// Changing the select submits its form, which goes back to the newest events.
(function () {
  var KEY = "dayfile.pageSize";
  var SIZES = ["10", "25", "50", "100", "200"];
  function stored() {
    try { return window.localStorage.getItem(KEY); } catch (e) { return null; }
  }
  function store(value) {
    try { window.localStorage.setItem(KEY, value); } catch (e) { /* private mode or blocked */ }
  }
  var url = new URL(window.location.href);
  if (!url.searchParams.has("limit")) {
    var last = stored();
    if (last && last !== SIZES[0] && SIZES.indexOf(last) >= 0) {
      url.searchParams.set("limit", last);
      url.searchParams.delete("before");
      window.location.replace(url.toString());
      return;
    }
  }
  document.addEventListener("DOMContentLoaded", function () {
    var select = document.getElementById("page-size");
    if (!select) return;
    var go = select.form.querySelector("[data-page-size-go]");
    if (go) go.hidden = true;
    select.addEventListener("change", function () {
      if (SIZES.indexOf(select.value) >= 0) store(select.value);
      select.form.submit();
    });
  });
})();

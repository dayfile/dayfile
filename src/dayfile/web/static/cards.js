// Event cards: a tap on a collapsed card's text expands it (Read more still works), and a tap on a
// chart shows it large in a dialog (Esc, Close or a tap outside closes it). Without scripts the
// cards keep Read more and the charts stay at card size.
(function () {
  var dialog = null;

  function chartDialog() {
    if (dialog) return dialog;
    dialog = document.createElement("dialog");
    dialog.className = "modal chart-modal";
    dialog.innerHTML = '<div class="chart-close"><button type="button" class="ghost">Close</button></div><img alt="">';
    dialog.querySelector("button").addEventListener("click", function () { dialog.close(); });
    dialog.addEventListener("click", function (e) { if (e.target === dialog) dialog.close(); });
    document.body.appendChild(dialog);
    return dialog;
  }

  function enlarge(chart) {
    var d = chartDialog();
    if (!d.showModal) return;
    var img = d.querySelector("img");
    img.src = chart.src;
    img.alt = chart.alt;
    d.setAttribute("aria-label", chart.alt || "Chart");
    d.showModal();
    d.querySelector("button").focus();
  }

  document.addEventListener("click", function (e) {
    if (!e.target.closest) return;
    var zoom = e.target.closest(".event .chart-zoom");
    if (zoom) {
      e.preventDefault();
      enlarge(zoom.querySelector("img"));
      return;
    }
    var box = e.target.closest(".event .text.clamp");
    if (!box) return;
    var toggle = box.previousElementSibling;
    if (!toggle || !toggle.classList.contains("more-toggle") || toggle.checked) return;
    if (e.target.closest("a, button, input, select, textarea, summary, code.ref")) return;
    if (window.getSelection && String(window.getSelection())) return;  // selecting text, not tapping
    toggle.checked = true;
  });
})();

// Install support (M18): register the service worker, which stores only public files.
if ('serviceWorker' in navigator) {
  window.addEventListener('load', function () {
    navigator.serviceWorker.register('/sw.js').catch(function () {});
  });
}

// In the installed app (it runs standalone), posts and closes are written with the source
// "pwa" instead of "web", so the log shows where they came from.
document.addEventListener('submit', function (event) {
  var form = event.target;
  var action = form.getAttribute('action') || '';
  if (!window.matchMedia('(display-mode: standalone)').matches) return;
  if (action !== '/log/post' && action.indexOf('/log/event/') !== 0) return;
  if (form.querySelector('input[name="via"]')) return;
  var via = document.createElement('input');
  via.type = 'hidden';
  via.name = 'via';
  via.value = 'pwa';
  form.appendChild(via);
});

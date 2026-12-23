(function () {
  var root = document.documentElement;
  try {
    if (localStorage.getItem('beacon-theme') === 'light') root.setAttribute('data-theme', 'light');
  } catch (e) {}
  function init() {
    var btn = document.getElementById('theme-toggle');
    if (!btn) return;
    var syncLabel = function () {
      btn.textContent = root.getAttribute('data-theme') === 'light' ? 'Dark' : 'Light';
    };
    syncLabel();
    btn.addEventListener('click', function () {
      var light = root.getAttribute('data-theme') !== 'light';
      if (light) root.setAttribute('data-theme', 'light'); else root.removeAttribute('data-theme');
      try { localStorage.setItem('beacon-theme', light ? 'light' : 'dark'); } catch (e) {}
      syncLabel();
    });
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();

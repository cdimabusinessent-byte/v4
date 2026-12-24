(function () {
  var root = document.documentElement;
  try {
    if (localStorage.getItem('beacon-theme') === 'light') root.setAttribute('data-theme', 'light');
  } catch (e) {}
  function init() {
    var buttons = document.querySelectorAll('#theme-toggle, [data-theme-toggle]');
    if (!buttons.length) return;
    var primary = document.getElementById('theme-toggle');
    var syncLabel = function () {
      if (primary) primary.textContent = root.getAttribute('data-theme') === 'light' ? 'Dark' : 'Light';
    };
    syncLabel();
    buttons.forEach(function (btn) {
      btn.addEventListener('click', function () {
        var light = root.getAttribute('data-theme') !== 'light';
        if (light) root.setAttribute('data-theme', 'light'); else root.removeAttribute('data-theme');
        try { localStorage.setItem('beacon-theme', light ? 'light' : 'dark'); } catch (e) {}
        syncLabel();
      });
    });
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();

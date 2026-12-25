// Runs before the first paint (a classic script in <head>, allowed by script-src 'self'): puts the saved appearance
// settings on <html>, so the token stylesheet alone themes the page and a chosen theme never flashes the other one.
// No colours here: src/lib/tokens.ts is their only source. The keys and values are those of src/lib/theme.svelte.ts,
// read as src/lib/prefs.ts reads them: the cookie first (it is shared by every port `rushes serve` and the desktop app
// start on), then localStorage (tests/unit/theme.test.ts keeps the three in step).
(function () {
  var cookies = {};
  try {
    var parts = document.cookie.split('; ');
    for (var i = 0; i < parts.length; i++) {
      var at = parts[i].indexOf('=');
      if (at > 0) cookies[parts[i].slice(0, at)] = decodeURIComponent(parts[i].slice(at + 1));
    }
  } catch (e) {
    /* no cookies here */
  }
  function read(key) {
    var name = key.replace(/[^a-z0-9]/gi, '_');
    if (Object.prototype.hasOwnProperty.call(cookies, name)) return cookies[name];
    try {
      return localStorage.getItem(key);
    } catch (e) {
      return null; /* storage is blocked: the page follows the system theme */
    }
  }
  var el = document.documentElement;
  var theme = read('rushes.theme');
  if (theme === 'studio') theme = 'dark';
  if (theme === 'dark' || theme === 'light') el.setAttribute('data-theme', theme);
  if (read('rushes.contrast') === 'more') el.setAttribute('data-contrast', 'more');
  if (read('rushes.density') === 'comfortable') el.setAttribute('data-density', 'comfortable');
  if (read('rushes.motion') === 'reduce') el.setAttribute('data-motion', 'reduce');
  // the text size set in the browser: from a quarter larger on, names take more lines (src/lib/theme.svelte.ts)
  if (parseFloat(getComputedStyle(el).fontSize) >= 20) el.setAttribute('data-text', 'large');
})();

/* One request at a time, only while the page is visible and live. */
"use strict";
function pollAppPage({url, update, failed, reset, paused, delay = () => 5000}) {
  let timer = null, active = null, hidden = false;
  const visible = () => !hidden && !document.hidden && !paused?.();

  async function poll() {
    timer = null;
    if (!visible() || active) return;
    const request = new AbortController();
    active = request;
    const current = () => active === request && visible();
    const timeout = setTimeout(() => request.abort(), 8000);
    try {
      const response = await fetch(url(), {cache: "no-store", signal: request.signal});
      const data = await response.json();
      if (!current()) return;
      if (response.ok) await update(data, request.signal, current);
      else failed(response.status, data);
    } catch {
      if (current()) failed();
    } finally {
      clearTimeout(timeout);
      if (active === request) {
        active = null;
        if (visible()) timer = setTimeout(poll, delay());
      }
    }
  }

  function sync() {
    if (visible()) {
      // The initial pageshow can arrive during or after the first read.
      if (!active && timer === null) void poll();
      return;
    }
    clearTimeout(timer);
    timer = null;
    active?.abort();
    active = null;
    if (!paused?.()) reset?.();
  }
  document.addEventListener("visibilitychange", sync);
  addEventListener("pagehide", () => { hidden = true; sync(); });
  addEventListener("pageshow", () => { hidden = false; sync(); });
  sync();
  return sync;
}

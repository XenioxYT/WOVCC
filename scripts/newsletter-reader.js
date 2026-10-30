/* Active time is measured on this web page only, never inside an email client. */
(function () {
  "use strict";
  const endpoint = document.body.dataset.readingUrl;
  if (!endpoint) return;
  const session = crypto.randomUUID();
  let activeSeconds = 0;
  let lastTick = performance.now();
  let lastInteraction = Date.now();
  for (const event of ["pointerdown", "keydown", "scroll", "touchstart"]) {
    addEventListener(
      event,
      () => {
        lastInteraction = Date.now();
      },
      { passive: true },
    );
  }
  function tick() {
    const now = performance.now();
    const elapsed = Math.min(5, (now - lastTick) / 1000);
    lastTick = now;
    if (
      !document.hidden &&
      document.hasFocus() &&
      Date.now() - lastInteraction < 60000
    ) {
      activeSeconds += elapsed;
    }
  }
  function report() {
    tick();
    const body = JSON.stringify({
      session_key: session,
      active_seconds: Math.floor(activeSeconds),
    });
    navigator.sendBeacon(
      endpoint,
      new Blob([body], { type: "application/json" }),
    );
  }
  setInterval(tick, 1000);
  setInterval(report, 15000);
  addEventListener("pagehide", report);
  document.addEventListener("visibilitychange", report);
  report();
})();

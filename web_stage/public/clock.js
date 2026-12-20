// Keep animation on real time without drawing at 144+ Hz on gaming laptops,
// and pause WebGL2 frame draws while the tab is hidden in the background.
export function runStage(view, beforeFrame) {
  const period = 1000 / 60;
  let previous = performance.now(), next = previous, rafId = 0;
  function tick(now) {
    rafId = 0;
    if (document.hidden) return;
    if (now >= next - .5) {
      const seconds = Math.max(0, Math.min(.1, (now - previous) / 1000));
      beforeFrame?.(now, seconds);
      view.advance(seconds);
      previous = now;
      next = now - next > period ? now + period : next + period;
    }
    rafId = requestAnimationFrame(tick);
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      if (rafId) {
        cancelAnimationFrame(rafId);
        rafId = 0;
      }
    } else if (!rafId) {
      previous = next = performance.now();
      rafId = requestAnimationFrame(tick);
    }
  });
  rafId = requestAnimationFrame(tick);
}

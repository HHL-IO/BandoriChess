// Keep animation on real time without drawing at 144+ Hz on gaming laptops.
export function runStage(view, beforeFrame) {
  const period = 1000 / 60;
  let previous = performance.now(), next = previous;
  function tick(now) {
    if (now >= next - .5) {
      const seconds = Math.max(0, Math.min(.1, (now - previous) / 1000));
      beforeFrame?.(now, seconds);
      view.advance(seconds);
      previous = now;
      next = now - next > period ? now + period : next + period;
    }
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
}

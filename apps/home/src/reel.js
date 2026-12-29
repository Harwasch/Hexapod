// The line of places: a ring with no first or last, so there is always one on either side of the chosen
// place, which rests in the exact middle. Swipe it, or press a name; where it comes to rest is chosen.

/** The way from the middle to `at` on a ring `all` around, going whichever side is shorter. */
export const offset = (at, x, all) => {
  const d = (((at - x) % all) + all) % all;
  return d > all / 2 ? d - all : d;
};

/** `row` holds the buttons and the line under the chosen one. `choose(button)` when a swipe rests on another. */
export function reel(row, calm, choose) {
  const box = row.parentNode;
  const picks = [...row.querySelectorAll("button")];
  const line = row.querySelector("i");
  let at = [], // the middle of each name along the ring
    wide = [],
    all = 0,
    x = 0, // what is in the middle now, and where that is going
    to = 0,
    under = 0,
    chosen = 0,
    hold = null, // the finger on it
    last = 0,
    frame = 0;

  const draw = () => {
    if (!all) return;
    const mid = box.clientWidth / 2;
    picks.forEach((b, i) => {
      b.style.transform = `translateX(${mid + offset(at[i], x, all) - wide[i] / 2}px)`;
    });
    line.style.width = `${under}px`;
    line.style.transform = `translate(${mid + offset(at[chosen], x, all) - under / 2}px,38px)`;
  };
  const inner = (i) => {
    const pad = parseFloat(getComputedStyle(picks[i]).paddingLeft) || 0;
    return wide[i] - pad * 2;
  };
  const step = (now) => {
    const near = 1 - Math.exp(-Math.min(50, now - last) / 110);
    last = now;
    const goal = inner(chosen);
    if (!hold) x += (to - x) * near;
    under += (goal - under) * near;
    const rest = !hold && Math.abs(to - x) < 0.2 && Math.abs(goal - under) < 0.2;
    if (rest) {
      x = to = ((to % all) + all) % all;
      under = goal;
    }
    draw();
    frame = rest ? 0 : requestAnimationFrame(step);
  };
  const run = () => {
    if (!all) return;
    if (calm && !hold) {
      x = to;
      under = inner(chosen);
      draw();
    } else if (!frame) {
      last = performance.now();
      frame = requestAnimationFrame(step);
    }
  };
  const aim = (i) => {
    if (all) to = x + offset(at[i], x, all);
    run();
  };
  const nearest = (p) =>
    at.reduce(
      (n, a, i) => (Math.abs(offset(a, p, all)) < Math.abs(offset(at[n], p, all)) ? i : n),
      0,
    );
  const settle = (p) => {
    const i = nearest(p);
    if (i === chosen) aim(i);
    else choose(picks[i]);
  };

  // Names change width when the font arrives, and the box with the window.
  const measure = new ResizeObserver(() => {
    wide = picks.map((b) => b.offsetWidth);
    if (!wide[0]) return;
    all = 0;
    at = wide.map((w) => (all += w) - w / 2);
    x = to = at[chosen];
    under = inner(chosen);
    draw();
  });
  [box, ...picks].forEach((e) => measure.observe(e));

  let moved = false;
  box.addEventListener("pointerdown", (e) => {
    moved = false;
    if (all && e.isPrimary && !e.button) hold = { id: e.pointerId, from: e.clientX, x, seen: [] };
  });
  box.addEventListener("pointermove", (e) => {
    if (!hold || e.pointerId !== hold.id) return;
    const by = hold.from - e.clientX;
    if (!moved && Math.abs(by) < 6) return;
    if (!moved) box.setPointerCapture(e.pointerId);
    moved = true;
    x = to = hold.x + by;
    hold.seen = [...hold.seen.filter((s) => e.timeStamp - s.t < 90), { t: e.timeStamp, x }];
    run();
  });
  const drop = (e) => {
    if (!hold || e.pointerId !== hold.id) return;
    const s = hold.seen.filter((s) => e.timeStamp - s.t < 90);
    hold = null;
    if (!moved) return;
    const speed = s.length > 1 ? (x - s[0].x) / Math.max(8, e.timeStamp - s[0].t) : 0;
    settle(x + speed * 160);
  };
  box.addEventListener("pointerup", drop);
  box.addEventListener("pointercancel", drop);
  // The end of a swipe is not a press.
  box.addEventListener(
    "click",
    (e) => {
      if (moved && e.detail) e.stopPropagation();
      moved = false;
    },
    true,
  );
  let still = 0;
  box.addEventListener(
    "wheel",
    (e) => {
      if (!all || Math.abs(e.deltaX) <= Math.abs(e.deltaY)) return;
      e.preventDefault();
      x = to = x + e.deltaX;
      run();
      clearTimeout(still);
      still = setTimeout(() => settle(x), 140);
    },
    { passive: false },
  );
  // Tab brings a name into view; leaving goes back to the chosen one.
  row.addEventListener("focusin", (e) => {
    if (e.target.matches(":focus-visible")) aim(picks.indexOf(e.target));
  });
  row.addEventListener("focusout", (e) => {
    if (!row.contains(e.relatedTarget)) aim(chosen);
  });

  return {
    /** Brings this one to the middle, the shorter way round. */
    go: (b) => {
      chosen = picks.indexOf(b);
      aim(chosen);
    },
    /** The one `n` further along. */
    next: (n) => picks[(chosen + n + picks.length) % picks.length],
  };
}

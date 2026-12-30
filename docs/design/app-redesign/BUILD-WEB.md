# Build plan: the new design in the website

The owner chose "Website and iPhone together" on 2026-12-30; `BUILD-IPHONE.md` is the other half. The design is `prototype/` on `codex/research-app-redesign` (1a142382a): Activity timeline that
opens into tracks, phone layout 1, Expert off by default. `prototype/CONTROLS.md` maps each control to today's code.

Base: the newest `origin/claude/release`. Branch: `codex/feat-app-redesign`. Website only (`apps/web/src/scene`, `capture`). No API
change in steps 1 to 4. Each step is a commit that works by itself, and nothing is released before the owner has seen it.

1. **Look.** One set of tokens (ground, line, ink, mute, teal, red, five type sizes, three radii) replacing the 111 colours and 16
   sizes in the scene styles; Instrument Sans; the words of `BRIEF.md`.
2. **Place.** Header, camera tiles, phone layout 1, one thing open at a time, the "..." menu. Every existing control stays reachable.
3. **Timeline.** Activity from the events and presence the page already reads; rows; year-to-second zoom. Keep the speed work
   (stretch reads, kept past layers) and the alerts.
4. **Expert, existing functions first.** Layers, navigation, scale, walls, camera placement, scan facts, Improve, Simulate, robot, Draw.
5. **Expert, new.** Measure, compare dates, flat projection, opacity. Export and manual alignment need the API: plan apart.
6. **Places and Scan.** Place cards, first-time page, the browser scanner's screens.

Not shown unless real: camera delay and frame rate, coverage and alignment error appear only where the server has the number. Nothing
from the prototype's sample data goes into the product.

**Proof.** The repo's web gate plus browser tests per step; pictures at the seven sizes; the owner's real scans looked at on hwgeekom
only (never in this public repo); a real iPhone in Safari before release.

**Meets other work:** "Draw this view", live scan, browser scanner and phone threads touch the same folders: rebase on `claude/release`
before each step and tell them before step 2 lands.

**Together:** website and phone app are shown and released together. Neither goes live before the owner's word.

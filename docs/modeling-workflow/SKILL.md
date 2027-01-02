---
name: room-modeling
description: Rebuild a scanned room from posed photos and depth as separate, physically stable 3D objects that look like the photos. Use for room or place modeling meant for simulation or editing.
---

# Model a room that looks real and holds still

The photos are the truth. The scan is an aid for tracing and surface. Depth is coarse: use it only to catch errors over
about 5 cm. Work in metres, +Y up, in the scan's own frame. Never recentre, turn or rescale the room.

Save a small passing room early, then improve it. A room that looks right but moves or overlaps is not finished.

## 1. Inventory

Go through all photos you were given. List every visible object: name, loose, fixed or hinged, material, estimated size,
best photos, how sure you are. Anything a person could pick up or move is loose. Fixed things are built in or mounted,
and need a reason.

## 2. Big surfaces first

Place floor, walls, ceiling, openings and large furniture. Measure from at least two photos taken from different places
and check against clear depth. Keep the floor level and clean. Everything else stands on these, so fix them before you go on.

## 3. Objects, in small groups

- One closed object per real thing, built from its real parts: legs, seams, gaps, thickness. No box standing in for an object.
- Stand it exactly on what holds it up, on its real contact area. No overlap over 1 mm, nothing floating.
- Give it an estimated mass for its material and volume, and mark it as estimated. Keep the centre of mass where the real one is.
- After each group, run the solid check and let it rest under gravity. Fix the cause, by shape or position, before you add more.
  Never make a loose object fixed, add damping or raise friction to pass.
- Collision shapes follow the visible shape and keep real gaps, such as the space under a table. Fixed objects need them
  too. If you write convex parts yourself, round their corners to 32-bit first and then take the convex hull. Otherwise a
  simulator can drop the whole object without an error.
- Plants, trees, flowers and wreaths keep their detailed leaves. Only their collision shape is simple.
- Finish sides no photo shows in a plausible way, and mark them as guessed.

## 4. Shape before paint

Lay the object's outline over at least three photos from different sides. Aim for
a median error under 3 pixels at full size over all photos that show the object. Paint on a wrong shape smears, and most photos will not fit it. Rebuild soft things as a clean closed mesh pulled
onto the scan and the photo outlines. Smooth out the scan's bumps.

## 5. Look

- Use the sharpest, closest and most frontal photo for each patch. Averaging many photos blurs.
- Leave out pixels that show another object, highlights and reflections.
- Match exposure between photos and hide the seams.
- Glass, screens and polished metal keep a clean material, with colours taken from the photos.
- Fill areas no photo shows with the object's own neighbouring surface, never flat grey.
- Judge the paint only on photos you did not paint with. Photos used as paint always seem to improve.
- Paint straight from the photos onto clean shapes. Do not paste torn pieces of the scan's surface on objects.
- No clearly visible face may be one flat colour where the photos show texture, print, wear or shading. Check close-ups
  beside the real photos; average photo scores hide this.
- List for every object how much of its visible surface carries real photo colour, and put a close-up beside the photo.
  Start with the small objects: a list ranked by whole-picture change never reaches them.
- If the paint looks worse than the plain material, go back to the material.

## 6. Every round

1. Render from the check photos' cameras. Look at each pair, whole and zoomed in. Also compare some of the other photos:
   a few fixed views can hide a badly wrong object. Render some new viewpoints between the photos too: a surface can
   match at the photo positions and be torn or wavy everywhere else.
2. Write down the five worst differences, worst first. Fix those, not the small things you happen to see.
3. Keep a change only if it looks closer and makes no other view clearly worse.
4. Run the solid check and the placement check. A failure ranks with the worst visual fault.
5. Save and propose. Keep a dated copy.

When a reviewer sends a ranked list, work through it in order before your own ideas.

## 7. Stop

Stop when every object in the inventory is modelled, every check passes, and two reviews in a row bring only small gains,
or when the time or budget ends. Say what is guessed, missing or still looks wrong.

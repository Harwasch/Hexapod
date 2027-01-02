# Room modeling workflow

Status: written down 2027-01-01 from two test rooms. Each part has been tried, the whole chain has never run from start
to end, and nothing here is live. The skill is a draft: [SKILL.md](SKILL.md). Test scores stay outside the repo, so that no
builder can read them.

It is a **harness** with **tools** and pass marks. The know-how is a **skill**. The **prompt** holds only the goal, the time and
the file format. Rules that must never be skipped belong in the harness: a builder ignored every tool that was optional.

| Step                       | Lives in                    | Who                            | Passes when                                                                                                          | Evidence                            |
| -------------------------- | --------------------------- | ------------------------------ | -------------------------------------------------------------------------------------------------------------------- | ----------------------------------- |
| 0 Split photos, set budget | harness                     | code                           | the builder can't reach a hidden photo                                                                               | two rooms                           |
| 1 Inventory                | skill                       | builder                        | every visible object listed                                                                                          | one room                            |
| 2 Big surfaces             | skill, placement check      | builder                        | within 5 cm of clear depth, or a stated reason                                                                       | simulated rooms                     |
| 3 Objects in small groups  | skill, solid check          | builder                        | overlap under 1 mm, nothing floats, under 5 mm and 1° of movement in 5 s                                             | two rooms, slightly different rules |
| 4 Shape before paint       | skill                       | builder                        | median outline error under 3 pixels over all photos that show the object                                             | one room                            |
| 5 Look                     | skill, later a tool         | builder                        | closer in most check views, clearly worse in none, judged on photos left out of the paint; clean from new viewpoints | one room (photo paint)              |
| 6 Gate                     | harness                     | code, then the judge           | solid passes first; looks are scored second and never override it                                                    | one room                            |
| 7 Fresh reviewer           | harness calls, skill guides | a model other than the builder | two reviews in a row with small gains, or the budget ends                                                            | one room                            |

The solid check, placement check and gate exist in `tools/room-bench` on branch `codex/agent-room-solid-v2` (`c7e17b9f`),
which has not been used in a real build. Builder: Opus 5.6. Final touches: Astra 6.3. They were never compared on the same room.

## Not worth retrying

- Object drafts from a single-pass reconstruction model as a starting point.
- Repairing overlaps automatically after the build. It did not carry over to new rooms.
- Painting before position and shape are right.
- Pieces of the scan's own surface on separate objects. In a small trial it did not bring a clear gain; clean shapes with
  direct photo paint did as well.
- Judging by looks alone, or using LiDAR as the truth.
- Offering important checks as optional tools.

## What the customer agent lacks

Compared with the customer agent (`docs/agent-customers.md` and `tools/agent-kit` on `claude/release`):

- Limits. The kit allows 64 objects, 1,000,000 bytes per file and 4,194,304 bytes in all. Both test rooms had over 100 objects.
- Object data: mass, collision shapes and the reason an object is fixed.
- The solid and placement checks, as a gate ahead of the looks score.
- A reviewer from another model, renders from new viewpoints, and this skill.
- A budget for many review rounds. Today a run stops at 90 minutes or after three proposals without a gain.

## Open

- Whether several agents, each on one object group under an orchestrator, are faster without losing quality. A test is
  being prepared.
- Photo paint on every object. So far only a few large objects were painted; small ones were skipped.
- Tipping when pushed. The pass mark is not settled, and a general rule (broad flat contact, low centre of mass) is not tested yet.
- Time and cost of a full run for a customer.

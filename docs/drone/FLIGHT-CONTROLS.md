# Pause, Come home and the way ahead

What the buttons on the flight screen mean. Every one of them is a wish. The guard goes on deciding each move, the
battery reserve and any landing, and no limit changes.

| Control     | What it does                                                                | When it's off                                          | How it ends                                                                       |
| ----------- | --------------------------------------------------------------------------- | ------------------------------------------------------ | --------------------------------------------------------------------------------- |
| Stop        | As before: straight to the guard                                            | Never in flight                                        | Landing                                                                           |
| Pause       | Hovers. The explorer isn't asked, so it doesn't give up on places meanwhile | Position lost, landing, low battery                    | Resume, Come home, Stop, or 45 s before the battery is only good for the way home |
| Come home   | The explorer behaves as with a battery that is only good for the way home   | Position lost, landing, already on its way             | "Clear to land?" over the start. There is no way back to scanning                 |
| Scan closer | Not built. One more place for the explorer, never a move of its own         | No position, or the spot isn't inside the allowed area | Scanned, or "Can't reach" when the explorer gives it up                           |

- A pause that runs out turns into Come home, never back into scanning: a person may have walked in.
- Without a known way home the pause counts the battery alone, and Come home does what the explorer does today: it
  hovers, looks for the way, and the guard asks for a landing.
- The way ahead and the next spot are drawn only from the wish the guard accepted last. They go away with a pause, a
  lost position, a landing, or half a second after the guard last accepted one.
- Time left is what the battery allows for scanning before the way home, not how long the scan still takes. On the way
  home there is none.

Built in the app's flight code and the explorer, tested in simulation (`pauseHoversAndStillGetsHome`,
`showsOnlyTheWayTheGuardAccepted`, `resumeAndReturn`). No screen shows the buttons yet, and nothing has flown with them.

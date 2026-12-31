# Second Mac run

Commit `37b9f6f65`, GitHub run 52877371352, simulator with made-up rooms. All six screen tests passed.
Each sheet reads left to right in test order. The purple edge is the sheet, not the app.

The screen after Stop is in `15` and `16`. Loading record from that test, in milliseconds after the screen appeared:

| Step | Time |
| --- | --- |
| Load starts | 783 |
| Shape read | 799 |
| 3D view ready | 877 |
| First 3D picture drawn | 977 |

Still to fix: Places shows at most three models at once, so other rooms fall back to a photo or the drawn room (`16`, `20`).
A small photo sits cut off at the left edge after Stop (`15`). The place name is shortened next to the test badge (`14`).

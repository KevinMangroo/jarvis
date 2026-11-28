# Wall mount case

A 15° tilted bedside wall mount for a 52Pi 10.1" touchscreen with a Raspberry Pi 5 on its back.

![Mounted, side view](../../docs/assembly/s8.png)

## Parts

| File | What | In this repo |
|---|---|---|
| Case halves + fit test | The base case, split down the middle to fit a 220 mm bed, with the port edge opened up and a cable notch added | Generate from `jarvis_case_v2.scad` (see below) |
| `3_wall_bracket_15deg.stl` | Tilted VESA 75 bracket, hangs on a French cleat | Yes |
| `4_wall_cleat.stl` | Wall cleat | Yes |
| `5_splice_small.stl`, `6_splice_large.stl` | Plates glued across the seam | Yes |

The base case is [52PI 10.1" RPi Touchscreen Case - VESA Mount](https://makerworld.com/en/models/1458633) on MakerWorld.
Its STL isn't redistributed here. To build the split halves:

1. Download the model from MakerWorld.
2. Extract the main body as `body.stl` next to `jarvis_case_v2.scad`. It's the largest of the 4 bodies in the file.
3. Export each half:
   ```bash
   openscad -o case_left.stl  -D 'PART="case_left"'  jarvis_case_v2.scad
   openscad -o case_right.stl -D 'PART="case_right"' jarvis_case_v2.scad
   openscad -o fit_test.stl   -D 'PART="fit_test"'   jarvis_case_v2.scad
   ```

Print settings, hardware and assembly are in [PRINT-NOTES.md](PRINT-NOTES.md). There is a step-by-step guide with renders in [docs/assembly](../../docs/assembly).

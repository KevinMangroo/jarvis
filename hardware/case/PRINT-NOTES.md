# JARVIS case v2: MakerWorld 52Pi EP-0185 case, split for a 220 x 220 bed

This is built on MakerWorld model 1458633, "52PI 10.1in RPi Touchscreen Case - VESA Mount", which was made for this screen.

Changes from the original:
- Cut in half down the centre so each half fits the bed.
- The 4 port cutouts on the left edge are merged into one open slot, 105 mm long.
- A cable notch is added low on the right edge.
- The desk legs are replaced by a 15 degree wall bracket that hangs on a French cleat.

## Print order
0. fit_test.stl: a 32 mm strip of the port edge. Set the screen's left edge in it and check:
   - the glass drops into the 6 mm pocket;
   - the corner screw hole lines up;
   - every port clears the slot.
1. and 2. The two case halves (case_left.stl, case_right.stl; generate them as described in README.md), 127 x 150 x 52 mm each. Print them face down, as exported.
3. Wall bracket, 95 x 107 x 39 mm. Print with the face plate down, as exported.
4. to 6. Wall cleat and the two splice plates. Print flat.

## Settings
- PLA or PETG, 0.2 mm layers, 3 walls, 15-20% infill.
- **Case halves and fit test:** supports on, "touching build plate" only. The supports fill the 6 mm screen pocket and the port slot. The back of the screen rests on the supported face, so a rough finish there is fine.
- **Bracket:** no supports. If the bridge over the cleat pocket sags, turn on "touching build plate" supports.

## Hardware
- 4 pieces of 1.75 mm filament, 12 mm long. These are the alignment pins in the Pi box walls.
- Superglue (CA) or plastic weld for the seam.
- The screen's 4 corner screws, to fix the screen to the case (3 mm holes).
- 4 x M3 x 12 screws and 4 x M3 nuts, to fix the bracket to the case's VESA 75 face. Put the nuts in from inside the Pi box before the screen goes in.
- 2 x #8 / 4 mm wood screws and drywall anchors, for the wall cleat.

## Assembly
1. Push the pins into one half. Glue the seam face, press the halves together, and clamp them flat on glass or a table.
2. Glue the splice plates across the seam on the back face. Both plates sit clear of the vent grilles.
   - The small plate goes on the narrow strip beside the Pi box.
   - The large plate goes on the wide strip on the other side.
3. Fix the bracket to the VESA face. Put the THICK end toward the TOP of the screen, which is the edge WITHOUT the hinge bumps. The screen then tilts 15 degrees down toward the bed.
4. Screw the cleat to the wall with the slanted edge on top, sloping down toward the wall. Level it.
5. Lower the case so the bracket's pocket drops over the cleat. To take it down, lift straight up.

## Ports and power
The port area on the left edge, as you face the screen, is open from top to bottom. Power can exit there, or through the notch low on the right edge.

// JARVIS case v2: MakerWorld 1458633 "52PI 10.1in RPi Touchscreen Case - VESA Mount"
// (made for the 52Pi EP-0185 screen), cut in half for a 220 x 220 bed, plus a
// 15 degree tilted VESA wall bracket on a French cleat.
//
// Model coords (as published): x = width, y = depth (0 = screen face, 52 = VESA face),
// z = height, with +z being the REAL BOTTOM (the model is drawn upside down).
// The screen's port side is +x, which is the viewer's LEFT when mounted.

PART = "preview";
$fn = 40;

// ---------- case halves ----------
pin_d = 2.0;   pin_depth = 6;              // 1.75 mm filament pins, 12 mm long
pins  = [[21.5,-33.5],[48.5,-21.5],[21.5,57.5],[48.5,36.5]];   // (y,z) on the x=0 cut, all in the Pi-box walls
open_ports = true;                          // merge the 4 port cutouts on the left edge into one slot

module body() import("body.stl");

module port_slot()  translate([116.5, 5.0, -56.5]) cube([8, 12.6, 105.5]);    // x 116.5..124.5, y 5..17.6, z -56.5..49
module cable_notch() translate([-124.5, 8.0, 35]) cube([8, 9.5, 12]);         // right edge, low (real bottom = +z)

module pin_holes() for (p = pins) translate([0, p[0], p[1]]) rotate([0,90,0]) cylinder(d=pin_d, h=2*pin_depth, center=true, $fn=16);

module half(side) difference() {
    intersection() {
        body();
        translate([side > 0 ? 0 : -200, -1, -100]) cube([200, 60, 200]);
    }
    pin_holes();
    if (side > 0 && open_ports) port_slot();
    if (side < 0) cable_notch();
}

// splice plates glued across the seam on the back face (y = 21.2), clear of all vents
module splice(h) linear_extrude(2) offset(r=2) square([36, h-4], center=true);

// ---------- tilted VESA wall bracket ----------
tilt = 15;  H = 100;  Wd = 95;  t_bot = 14;  t_top = t_bot + H*tan(tilt);
plate = 4;  side = 4;  L = H/cos(tilt);
vesa = 75;  vesa_hole = 3.4;
bar_w = 56;  bar_h = 34;
cl_w = 50;  cl_t = 8;  cl_h = 30;  Zc = H - 10;   // top outer edge of the wall cleat
clr = 0.4;

module wedge() rotate([90,0,90]) linear_extrude(Wd, center=true) polygon([[0,0],[t_bot,0],[t_top,H],[0,H]]);
module face_frame() translate([0, t_bot, 0]) rotate([-tilt,0,0]) children();   // local y = outward normal, local z = up the face

module bracket() difference() {
    intersection() {
        wedge();
        union() {
            face_frame() translate([-Wd/2, -plate, -5]) cube([Wd, plate, L+10]);
            for (s=[-1,1]) translate([s > 0 ? Wd/2-side : -Wd/2, -1, -1]) cube([side, 60, H+2]);
            // cleat bar: a 13 mm strip against the wall, tied to the face by a top cap and two webs
            intersection() {
                translate([-bar_w/2, -1, H-bar_h]) cube([bar_w, 60, bar_h+1]);
                union() {
                    translate([-bar_w/2, -1, H-bar_h]) cube([bar_w, 14, bar_h+1]);
                    translate([-bar_w/2, -1, H-4]) cube([bar_w, 60, 5]);
                    for (s=[-1,1]) translate([s > 0 ? bar_w/2-4 : -bar_w/2, -1, H-bar_h]) cube([4, 60, bar_h+1]);
                }
            }
        }
    }
    // cleat pocket, open at the bottom so the bracket drops onto the wall cleat
    rotate([90,0,90]) linear_extrude(cl_w + 2*clr, center=true)
        polygon([[-1, Zc-cl_t-1+0.6], [cl_t+clr, Zc+clr+0.6], [cl_t+clr, -10], [-1, -10]]);   // 0.6 mm above the cleat bevel
    // VESA 75 holes through the face plate, counterbored from the back for M3 heads
    face_frame() for (x=[-1,1], z=[-1,1]) translate([x*vesa/2, 0, L/2 + z*vesa/2]) rotate([90,0,0]) {
        cylinder(d=vesa_hole, h=20, center=true);
        translate([0,0,plate-1.2]) cylinder(d=6.4, h=20);
    }
    // vent slots so the Pi fan can breathe (air rises through the open-ended frame)
    face_frame() for (i=[0:4]) translate([0, 0, 14 + i*9]) rotate([90,0,0]) hull()
        for (x=[-20,20]) translate([x,0,0]) cylinder(d=4.5, h=20, center=true);
}

module wall_cleat() difference() {
    rotate([90,0,90]) linear_extrude(cl_w, center=true) polygon([[0,0],[cl_t,0],[cl_t,cl_h],[0,cl_h-cl_t]]);
    for (x=[-15,15]) translate([x, 0, 11]) rotate([-90,0,0]) {
        translate([0,0,-1]) cylinder(d=4.6, h=20);
        translate([0,0,cl_t-4.2]) cylinder(d1=4.6, d2=9.4, h=4.21);       // countersink, #8 / 4 mm wood screw
    }
}

// ---------- outputs (print orientation; the export script drops each part onto z=0) ----------
if (PART == "case_left")   rotate([90,0,0]) half( 1);     // port side (viewer's left)
if (PART == "case_right")  rotate([90,0,0]) half(-1);
if (PART == "splice_top")  splice(13);
if (PART == "splice_bot")  splice(32);
if (PART == "bracket")     rotate([-90+tilt,0,0]) bracket();    // face plate down
if (PART == "wall_cleat")  rotate([90,0,0]) wall_cleat();       // wall face down
if (PART == "fit_test")    rotate([90,0,0]) intersection() { half(1); translate([95,-1,-80]) cube([40,60,160]); }

if (PART == "preview") {
    color("SteelBlue") { half(1); translate([4,0,0]) half(-1); }
    // bracket face sits on the VESA face (y = 52); real top is -z, so flip the bracket
    color("Orange") translate([0, 52, 9.7]) rotate([0,0,0]) rotate([180,0,0]) rotate([-90,0,0])
        rotate([tilt,0,0]) translate([0, -t_bot - (H/2)*tan(tilt), -H/2]) bracket();
}

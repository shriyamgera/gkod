// A stand-in parts figurine for the figurine screen's browser test, made by our own OpenSCAD code (never a model's
// output): a body that carries a peg, and a domed head with a socket, joined at one cut 22 mm up. Each piece prints
// with no supports: the socket's roof is a steep cone, not a flat ceiling.
// view: 0 the print plate (both pieces on the bed), 1 put together, 2 pulled apart along the cut
view = 0; // [0:1:2]
$fn = 48;

cut = 22;
peg_r = 2;
peg_h = 4;
socket_r = peg_r + 0.2;

module body() {
  scale([1, 0.7, 1]) cylinder(h = cut, r = 14);
  translate([0, 0, cut - 0.01]) cylinder(h = peg_h, r = peg_r);
}

module head() {
  difference() {
    scale([1, 0.7, 1]) intersection() {
      sphere(r = 14);
      translate([-15, -15, 0]) cube([30, 30, 15]);
    }
    translate([0, 0, -0.01]) cylinder(h = peg_h + 0.3, r = socket_r);
    translate([0, 0, peg_h + 0.29]) cylinder(h = 2 * socket_r, r1 = socket_r, r2 = 0);
  }
}

if (view == 0) {
  body();
  translate([36, 0, 0]) head();
} else {
  body();
  translate([0, 0, cut + (view == 2 ? 14 : 0)]) head();
}

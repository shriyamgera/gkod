// A stand-in figurine for the figurine screen's browser test, made by our own OpenSCAD code (never a model's
// output): a 3 mm oval plinth, a round body, a head and a beak, about 51 mm tall. The underside of the head and the
// beak hang out, so it needs supports, like a real figurine.
$fn = 40;

scale([1, 0.62, 1]) cylinder(h = 3, r = 30);

translate([0, 0, 3]) hull() {
  translate([0, 0, 15]) sphere(r = 16);
  cylinder(h = 1, r = 12);
}

translate([6, 0, 40]) sphere(r = 11);

translate([15, 0, 40]) rotate([0, 90, 0]) cylinder(h = 9, r1 = 4, r2 = 0.5);

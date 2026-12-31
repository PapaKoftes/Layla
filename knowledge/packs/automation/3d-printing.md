---
priority: support
domain: automation
aspect: brigid
summary: FDM design rules, orientation, clearances, inserts, material choice, calibration order, print faults.
---

# 3D Printing (FDM)

Starting points for a tuned 3D printer with a 0.4 mm nozzle. Print a small test of the critical feature first.

## 3D print design rules

- **Orientation decides strength.** Layers pull apart far more easily than they tear across. Lay the part so the load runs along the layers.
- **Overhangs** are safe to about 45 degrees from vertical; beyond that use support, or a chamfer instead of a fillet on the underside.
- **Bridges** about 10 mm without thinking, 20 with good cooling.
- **Walls** in multiples of the line width: 0.8 mm is the practical minimum, 1.2 to 1.6 for anything handled. More perimeters usually add more strength than more infill.
- **Holes print small.** Add about 0.2 to 0.4 mm, or print undersize and drill. Horizontal holes: a teardrop or flat top avoids support.
- **Clearance** between mating printed parts: about 0.15 mm tight, 0.2 snug sliding, 0.3 loose. Print-in-place joints 0.3 to 0.4.
- **Elephant's foot:** chamfer the bottom edge 0.3 to 0.5 mm, or first-layer spread will ruin the fit.

## Threads and heat-set inserts

Heat-set inserts beat printed threads. Follow the maker's hole size (slightly under the insert's outer diameter), leave a boss at least 1.5 times the knurl diameter, add perimeters there, and press in slowly. Printed threads are fine from about M6 upward for occasional use. For real clamping, trap a nut or bolt right through.

## Choosing filament

| Filament | Good for | Watch |
|---|---|---|
| PLA | Jigs, prototypes, stiff parts | Creeps under constant load, softens near 55 to 60 C (a car in summer) |
| PETG | General functional parts | Strings; sticks too well to smooth PEI |
| ASA, ABS | Outdoors (ASA), heat to about 95 C | Warps; needs an enclosure and ventilation |
| TPU | Feet, gaskets, grips | Print slowly; direct drive |
| PA (nylon) | Wear, toughness | Must be dry; absorbs water and grows |
| Fibre-filled | Stiffness | Hardened nozzle; irritant dust when sanded |

Printed parts are not food-safe by default, and not for anything where failure hurts someone.

## Calibrate the printer in this order

Dry filament, level and Z offset, temperature, flow, pressure advance, retraction. Changing retraction to fix wet filament is the classic lost weekend.

## Print faults

| You see | Try first |
|---|---|
| First layer will not stick | Wash the plate with dish soap, lower Z slightly |
| Corners lift (warping) | Brim, hotter bed, enclosure, no draught |
| Stringing | Dry the filament, then temperature down, then retraction |
| Layer shift | Belt tension, speed and acceleration, nozzle hitting a curled edge |
| Weak layers | Hotter, slower, less fan |
| Rough top | More top layers, check flow |

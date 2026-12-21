---
priority: core
domain: automation
aspect: brigid
summary: Parametric modelling that survives edits, design for machining and sheet, fits, general tolerances.
---

# CAD, Design for Manufacture and Tolerances

## CAD models that survive a change

- Put driving dimensions in named parameters. Sketch from the origin and its planes, not from edges a later feature may remove.
- Fully constrain sketches. Keep them simple; add fillets and chamfers **last**, as features.
- Model in the order the part is made: stock, big cuts, holes, edges.
- STEP for exchanging solids, DXF for 2D profiles, STL or 3MF for printing only. Check units on every import: a part 25.4 times too big or small is inches against millimetres.

## Design for machining (DFM)

- A rotating tool cannot cut a sharp internal corner. Make the internal radius larger than the tool radius (about 1.3 times) so it does not dwell there. For a mating square corner use a dog-bone or T-bone relief.
- Pocket depth up to about 3 times tool diameter is easy, 4 to 5 needs care, beyond that expect deflection and chatter.
- Thin walls: in aluminum be cautious below about 1 mm, in plastics 1.5 mm, thicker if tall.
- Standard drill sizes; hole depth up to about 4 times diameter without pecking. Blind tapped holes need room below the thread; useful engagement is about 1 to 1.5 times diameter in steel, up to 2 in aluminum.
- **Count the setups.** Each flip adds cost and stacks error. Put every feature that must relate accurately into the same setup.
- Chamfer outside edges rather than rounding them: one tool, one pass.

## Shaft and hole fits (ISO 286, hole basis)

| Fit | Feel | 10 mm example (micrometres) |
|---|---|---|
| H7/g6 | Slides, little play | Hole 0 to +15, shaft -5 to -14 |
| H7/h6 | Assembles by hand, locates | Hole 0 to +15, shaft 0 to -9 |
| H7/p6 | Press fit, stays put | Hole 0 to +15, shaft +15 to +24 |

## General tolerances (ISO 2768-1, plus or minus mm)

| Nominal size, mm | f (fine) | m (medium) |
|---|---|---|
| 0.5 to 6 | 0.05 | 0.1 |
| over 6 to 30 | 0.1 | 0.2 |
| over 30 to 120 | 0.15 | 0.3 |
| over 120 to 400 | 0.2 | 0.5 |
| over 400 to 1000 | 0.3 | 0.8 |

ISO 2768-2 (the H, K, L geometry classes, as in "ISO 2768-mK") has been withdrawn, and a newer ISO 2768 edition is listed. Check the current edition before putting it on a new drawing.

Tolerance only what matters. Every tight number is paid for; ask what happens if it is 0.1 mm off and loosen it if the answer is "nothing". For a chain of parts add the worst cases, or redesign so the error lands in a slot or a shim.

## Sheet goods and cabinet panels

Measure the sheet: "18 mm" plywood is often 17.3 to 18.2 and varies across the stack. Dado and slot widths follow the measured thickness plus about 0.1 to 0.2 mm. MDF holds screws badly in the edge: use confirmats, dowels or cams, and pilot holes. Leave room for backs, hinges and uneven walls; design a scribe.

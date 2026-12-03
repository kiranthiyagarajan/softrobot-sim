# CoLI source files

- Paper: Z. Tang, C. Xiao, "CoLI: A Reproducible Platform for Continuum Robot Learning via Monolithic
  3D Printing and Isomorphic Teleoperation", IROS 2026, https://arxiv.org/abs/2606.20389
- CAD: https://github.com/TangRobot/CoLI, `CAD/Continuum_robot/Continuum_robot.3mf`, Apache License 2.0
  (https://www.apache.org/licenses/LICENSE-2.0)
- `examples/files/coli_tdcr_h2d.gcode.3mf` was derived from that 3MF. It was sliced with Bambu Studio 2.5 CLI using
  the project's own settings: Bambu H2D 0.4 mm, 0.2 mm layers, PLA disks with 5 walls and 25 % grid
  infill, the TPU 95A backbone with 30 walls, and tree supports in PLA. Two things were changed to
  make the CLI accept the file:
  - The file version tag was lowered from 2.8 to 2.5.
  - The H2D start/end, tool-change and layer-change G-code templates were replaced with stubs.

  Neither change affects the toolpaths. Slicer estimate: 27.7 h, 1225 layers. The paper quotes about 29 h.
- Measurements compared (paper Sec. III-A2, IV-A1, Fig. 5A):
  - single-joint force–deformation slope of about 3.2 N/mm
  - disk contact at 30° per joint
  - no damage after 15 h of operation

# Kestrel Electronics · Plant 2 Overview

## Production Topology

Plant 2 operates two interconnected electronics assembly lines (`LINE-A` and `LINE-B`) fed by `RAW-STOCK` through `J1-INBOUND` and merged at `J4-QC-MERGE` into the shared Quality Inspection station (`QC-1`) before `FINISHED-GOODS`.

- **Line A (Precision SMT):** `M1-SMT-A` (Stage 1) -> `M2-REFLOW-A` (Stage 2) -> `M3-AOI-A` (Stage 3).
- **Line B (Flexible Module):** `M4-SMT-B` (Stage 1) -> `M5-PRESS-B` (Stage 2) -> `M6-TEST-B` (Stage 3).
- **Crossover Belts:** `C-X12` connects `J2-XOVER-1` between Stage 1 and Stage 2; `C-X23` connects `J3-XOVER-2` between Stage 2 and Stage 3.

## Supported Product SKUs

All six machines support `PCB-CTRL`, `SENSOR-MOD`, and `PWR-BOARD` batches (`6` units per batch). Every completed batch must pass `QC-1` (`min_quality_score >= 90.0`).

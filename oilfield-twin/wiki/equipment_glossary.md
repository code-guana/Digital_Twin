# Equipment Glossary — Upstream Oilfield Surface Facilities

> Plain-text field notes (Karpathy-style). Keep entries short, factual, and cross-linked to [`corrosion_notes.md`](corrosion_notes.md).
> **Scope**: Upstream gathering & central tank battery (CTB) surface assets.

## Quick Comparison Matrix

| Equipment Type | Phases | Typical Pressure | Primary Code Context | Water-Wet Risk at Low Bulk Water Cut? |
|---|---|---|---|---|
| **Well / Wellhead & Flowline** | Multiphase (gas + oil + water) | High–Medium (50–1,500 psig) | API 6A / ASME B31.3 / API 570 | Low–Moderate (slugging / low spots) |
| **Atmospheric Storage Tank** | Oil or Produced Water | Atmospheric (~0–2 oz/in²) | API 653 / API 650 / API 12F | **High** (stagnant water bottoms & sediment) |
| **Gun Barrel (Wash Tank)** | 3-Phase (gas + oil + water, gravity) | Atmospheric (~0–8 oz/in²) | API 653 / API 12F | **High** (continuous water leg & interface) |
| **Test Separator (Tester)** | 2-Phase or 3-Phase | Medium–High (50–1,000 psig) | API 510 / ASME Sec VIII Div 1 | **High** (intermittent slugging, mixed wells) |
| **Bulk Separator** | 2-Phase or 3-Phase | Medium (30–500 psig) | API 510 / ASME Sec VIII Div 1 | Moderate–High (high throughput, sand/solids) |
| **2-Phase Separator** | Gas + Total Liquid | Low–High (30–1,200 psig) | API 510 / ASME Sec VIII Div 1 | Moderate (bottom sump & wet-gas top condensation) |
| **3-Phase Separator** | Gas + Oil + Water | Low–High (30–1,200 psig) | API 510 / ASME Sec VIII Div 1 | **High** (water boot, weir, & emulsion interface) |

---

## 1. Producing Well / Wellhead & Flowline (`Well`)
- **Role**: Delivers reservoir fluids (crude oil, produced water, associated gas, trace solids) from the wellbore tree through the choke and surface flowline to the manifold/battery.
- **Typical envelope**: 50–1,500 psig, 80–180 °F (higher in deep/gas-condensate wells).
- **Dominant threats**:
  - Sweet CO₂ corrosion (`FeCO₃` film stability depends on T, pH, and velocity).
  - Sour H₂S corrosion & Sulfide Stress Cracking (SSC) screening at high `P_H2S`.
  - Velocity-assisted erosion-corrosion downstream of chokes and elbows.
  - Low-spot water pooling during low-rate shut-ins or intermittent artificial lift.
- **Inspection focus**: Choke body, first elbow downstream of choke, 6 o'clock position at low spots, riser transitions.

## 2. Atmospheric Storage Tank (`Storage Tank`)
- **Role**: Holds stabilized crude oil (sales/stock tank) or produced water prior to pipeline/trucking/injection.
- **Typical envelope**: Near atmospheric (0–0.5 psig), 60–120 °F (higher if heated).
- **Dominant threats**:
  - **Oil tanks**: Bottom-plate under-deposit corrosion from free-water bottoms + paraffin/BS&W sludge; vapor-space acid gas (H₂S/CO₂/O₂ ingress) corrosion on roof & upper shell.
  - **Produced water tanks**: High-salinity brine pitting, oxygen ingress corrosion (especially if no gas blanket!), MIC (microbially influenced corrosion).
- **Inspection focus**: Floor plates (especially annular ring), shell-to-bottom chime, oil-water interface band, roof underside / thief hatch area.
- **Note**: Internal coatings (epoxy/phenolic) and cathodic protection / FRP liners dramatically reduce uniform rate, *unless* holidays or coating disbondment occur.

## 3. Gun Barrel / Wash Tank (`Gun Barrel`)
- **Role**: Large vertical atmospheric vessel using gravity settling and long residence time (often with a spreader bar and internal/external water leg) to break oil-water emulsions before crude goes to stock tanks.
- **Typical envelope**: Atmospheric (0–1 psig), 80–150 °F (frequently assisted by heater-treaters or heat exchangers).
- **Dominant threats**:
  - Continuous free-water contact in the lower section (elevated conductivity at high `Cl⁻`).
  - Under-deposit corrosion beneath settled solids/scale/sand.
  - Emulsion-zone / oil-water interface band pitting.
  - Wet H₂S/CO₂ vapor-space attack under the deck if gas blanket fails or sour gas evolves.
- **Inspection focus**: Lower shell courses, water leg / siphon line, internal spreader/baffle welds, interface elevation, floor plates.

## 4. Test Separator / Tester (`Test Separator`)
- **Role**: Dedicated vessel used to temporarily isolate a single producing well so operators can meter individual oil, water, and gas rates (GOR, water cut, decline curve validation).
- **Typical envelope**: 50–1,000 psig, 70–160 °F.
- **Dominant threats**:
  - Sees **every** well on the pad sequentially — fluid chemistry swings wildly (sweet well followed by sour/high-water-cut well).
  - Intermittent flow / stagnant periods between well tests foster under-deposit corrosion and pitting.
  - Sand/solids impingement at inlet diverter during high-rate well cleanups or flowback.
- **Inspection focus**: Inlet nozzle & diverter plate, liquid-level control valves, bottom drain/sump, internal weir & baffles.

## 5. Bulk Separator / Production Separator (`Bulk Separator`)
- **Role**: High-throughput manifold vessel receiving commingled production from multiple wells (everything *not* currently routed to the tester).
- **Typical envelope**: 30–500 psig, 70–160 °F.
- **Dominant threats**:
  - Highest cumulative liquid/sand throughput → erosion-corrosion near inlet & liquid dump outlets.
  - Commingled fluid compatibility issues (CaCO₃ / BaSO₄ / FeS scaling promoting under-deposit attack).
  - CO₂/H₂S corrosion governed by blended gas composition and water cut.
- **Inspection focus**: Inlet impingement zone, bottom shell 6 o'clock (sand bed edge), mist extractor support welds, water/liquid dump nozzles.

## 6. 2-Phase Separator (`2-Phase Separator`)
- **Role**: Separates gas from total liquid (oil + water remain combined). Common upstream of a gun barrel/heater-treater or on gas-dominant pads.
- **Typical envelope**: 30–1,200 psig, 60–180 °F.
- **Dominant threats**:
  - **Bottom (liquid zone)**: Water-wetting depends on emulsion inversion point (see `corrosion_notes.md`); free water droplets drop out in dead zones.
  - **Top (gas zone)**: Water vapor condensation with dissolved CO₂/H₂S ("top-of-line" / wet-gas condensation attack), especially if ambient-cooled.
  - Pressure cycling / fatigue near nozzles.
- **Inspection focus**: 6 o'clock shell, 12 o'clock vapor space, inlet diverter, mist eliminator, level bridle/nozzles.

## 7. 3-Phase Separator (`3-Phase Separator`)
- **Role**: Separates wellstream into **gas**, **crude oil**, and **free produced water** inside one pressurized vessel (using retention time, baffles, and an oil/water weir or interface level controller).
- **Typical envelope**: 30–1,200 psig, 70–180 °F.
- **Dominant threats**:
  - **Water section / boot**: 100% water-wet even if bulk wellhead water cut is only 15–30%!
  - **High `Cl⁻` + elevated T**: High risk of pitting and `Cl⁻`-SCC if built from 304/316L stainless steel instead of coated CS or Duplex 2205.
  - **Oil-water interface & weir**: Crevice corrosion, under-deposit attack, scale buildup.
  - **Gas section**: Wet acid-gas condensation above demister/baffles.
- **Inspection focus**: Water boot shell & drain nozzle, weir weldment, interface band, sand jetting area, vapor-space nozzles.

---

## Notes & Open Questions (Keep Updating!)
- [ ] Add local field heater-treater / FWKO (Free-Water Knockout) notes once Battery 2 data arrives.
- [ ] Capture actual API 510/653 `t_min` calculations per vessel nameplate MAWP and joint efficiency `E`.
- [ ] Record sand-production flags for Pad A wells.

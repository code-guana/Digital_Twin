# Corrosion & Material Screening Notes

> Plain-text engineering notes (Karpathy-style). All equations here mirror `physics.py` line for line.
> **Disclaimer**: These rules are **transparent screening heuristics** for education, prioritization, and what-if exploration — **not** a substitute for formal API 579 FFS, NACE MR0175 / ISO 15156 compliance qualification, or certified API 510/653/570 inspector judgment.

Cross-reference: [`equipment_glossary.md`](equipment_glossary.md)

---

## 1. Fluids: Crude Oil & Produced Water

### Water Cut & Oil-Wetting Heuristic
- **Oil-continuous emulsion (low water cut, < ~20–30%)**: Crude oil often wets the steel surface and suppresses uniform corrosion in **flowing** lines/vessels.
- **Inversion band (~20–50%)**: Transition between water-in-oil and oil-in-water; localized corrosion spikes unpredictably depending on API gravity, asphaltene/wax content, and shear.
- **Water-continuous (> ~50%)**: Steel surface is predominantly water-wet → treat as full aqueous exposure.
- **Critical exception (stagnant/separated zones)**: Atmospheric **Storage Tanks**, **Gun Barrels**, and **3-Phase Separators** drop out free water *even when bulk inlet water cut is low*. In `physics.py`, those assets get a water-wetting floor (`f_wc >= 0.85`).

### Produced Water Chemistry Drivers
- **pH**: Lower pH increases H⁺ reduction and dissolves protective `FeCO₃` (siderite) scale. Typical produced water ranges from pH 4.5 (very acidic/high CO₂) to 7.5 (buffered by bicarbonate).
- **Chlorides (`Cl⁻`)**: Drives brine conductivity, disrupts passive films on stainless steels, and promotes pitting / crevice corrosion / `Cl⁻`-SCC.
- **Dissolved Oxygen (`O₂`)**: Trace O₂ ingress (e.g., broken gas blanket on atmospheric tanks) accelerates carbon steel corrosion drastically and causes severe pitting. *(Not yet parameterized in `physics.py` baseline — track in asset notes.)*

---

## 2. Sweet Corrosion (CO₂) — Baseline Model

Carbon steel dissolves in carbonic acid (`H₂CO₃`) formed by dissolved CO₂.

### Partial Pressure
$$P_{\text{CO}_2} = P_{\text{abs}} \cdot \frac{\text{CO}_2\text{ mol\%}}{100}$$
where $P_{\text{abs}} = P_{\text{psig}} + 14.7\text{ psia}$. Convert to bar for de Waard–Milliams (`1 bar = 14.5038 psia`).

### de Waard–Milliams (1995) Bare-Metal Baseline
In `physics.py`, the bare-metal, zero-scale carbon steel rate (in `mm/yr`) is:
$$\log_{10}(V_{\text{cor,base}}) = 5.8 - \frac{1710}{T_K} + 0.67 \cdot \log_{10}(P_{\text{CO}_2,\text{bar}})$$
Convert to US oilfield units (`mpy`, mils per year):
$$\text{CR}_{\text{base,mpy}} = V_{\text{cor,base}} \times 39.3701$$

### Transparent Modifying Factors in `physics.py`
$$\text{CR}_{\text{model}} = \text{CR}_{\text{base,mpy}} \cdot f_{\text{pH}} \cdot f_{\text{scale}} \cdot f_{\text{wc}} \cdot f_{\text{Cl}} \cdot f_{\text{H}_2\text{S}} \cdot f_{\text{mat}} \cdot f_{\text{mitigation}}$$

| Factor | Physical Meaning | Key Behavior |
|---|---|---|
| `f_pH` | Acidity / bicarbonate buffering | Lower pH (< 5.0) accelerates (`> 1.0`); buffered pH (> 6.0) reduces (`< 1.0`). |
| `f_scale` | `FeCO₃` protective scale above ~150 °F | At T > 150 °F (66 °C) and pH ≥ 5.5, siderite partially shields bare steel (smoothly tapers rate down; *never* below a safe floor due to flow/spalling risk). |
| `f_wc` | Water-wetting fraction | Scales from oil-wet (`~0.15` below 20% WC) to water-wet (`1.0` above 50% WC). Floor of `0.85` for tanks, gun barrels, and 3-phase separators. |
| `f_cl` | Brine conductivity / localized attack | Gentle multiplier (`1.0` to `1.45`) on carbon steel as `Cl⁻` climbs from 5,000 to 150,000+ ppm. |
| `f_h2s` | Trace H₂S film competition | Slight suppression of uniform CO₂ attack at very low H₂S (thin FeS film), offset by localized pitting/sour risk flagged separately! |
| `f_mat` | Alloy general corrosion resistance | Carbon Steel = `1.0`, 316L SS = `0.08`, Duplex 2205 = `0.04`, Super Duplex 2507 = `0.02`, Inconel 625 = `0.01`, FRP = `0.02`. **Warning**: low general rate does NOT prevent localized pitting or SCC! |
| `f_mitigation` | Coating + chemical inhibitor | Coating credit (`None`=1.0, `Degraded`=0.85, `Fair`=0.55, `Good`=0.25) combined with inhibitor efficiency (capped at 95% effective uptime). |

---

## 3. Sour Corrosion (H₂S) & SSC Screening

### Partial Pressure
$$P_{\text{H}_2\text{S}} = P_{\text{abs}} \cdot \frac{\text{H}_2\text{S}_{\text{ppm}}}{10^6}$$

### Screening Rules (NACE MR0175 / ISO 15156-2 Awareness)
- **Sour service trigger**: `P_H2S >= 0.05 psia` (0.0034 bar / 0.3 kPa) → flag **Sour / SSC Screening Required** (hardness control, PWHT, material qualification required for susceptible carbon/low-alloy steels).
- **CO₂ / H₂S ratio rule of thumb** (field heuristic):
  - `CO₂/H₂S > 500`: Sweet-dominated (CO₂ governs uniform corrosion).
  - `20 <= CO₂/H₂S <= 500`: Mixed regime (competitive FeCO₃ / FeS films — watch for localized pitting).
  - `CO₂/H₂S < 20`: Sour-dominated (H₂S / iron sulfide scale and cracking risk govern).
- Note: Iron sulfide (`FeS`) scales are often brittle/conductive; scratches or flow disruptions can trigger deep pitting.

---

## 4. Chloride (`Cl⁻`) & Material Selection Rules

| Material | Sweet (CO₂) | Sour (H₂S) | High Chloride (`Cl⁻`) | Typical Screening Limits / Notes |
|---|---|---|---|---|
| **Carbon Steel (CS)** | Fair (with inhibitor/coating) | SSC risk if `P_H2S >= 0.05 psia` (needs hardness/PWHT control) | Pitting & under-deposit risk | Lowest capex; dominant choice for oilfield vessels & tanks with corrosion allowance (`0.125–0.25 in.`) + coatings/inhibitors. |
| **316L Stainless Steel** | Excellent (general) | Check ISO 15156 limits | **Susceptible to `Cl⁻`-SCC & pitting** | Flag **Warning** at `T >= 140 °F` and `Cl⁻ >= 500 ppm`; **High Risk** at `T >= 140 °F` and `Cl⁻ >= 1,000 ppm`. Pitting flag above `1,000–2,000 ppm Cl⁻`. |
| **Duplex 2205 (DSS)** | Excellent | Limited (strict `P_H2S` / `T` / `pH` bounds) | Good | Strong resistance vs 316L; flag envelope check if `T >= 200 °F` and `Cl⁻ >= 50,000 ppm` or `P_H2S >= 1.5 psia`. |
| **Super Duplex 2507** | Excellent | Better than 2205 (still check ISO 15156) | Very good | Used in hot, high-salinity produced water / offshore separators. |
| **Inconel 625 / CRA** | Excellent | Excellent | Excellent | Very high capex; cladding or critical internals only. |
| **Coated CS (Epoxy / FBE)** | Good if intact | Good barrier (still need base metal SSC check!) | Good if holiday-free | Holiday/mechanical damage causes intense localized pitting at defects. |
| **FRP (Fiberglass)** | Immune to electrochemical corrosion | Immune | Immune | **Temperature limit**: flag warning above `180 °F` (depends on resin system & pressure rating). Typically atmospheric tanks & low-pressure water lines. |

---

## 5. Remaining Life & Inspection Intervals (API 510 / 653 / 570 Basis)

- **Remaining corrosion allowance**:
  $$CA_{\text{rem}} = \max(0,\ t_{\text{actual}} - t_{\text{min}})\quad [\text{in.}]$$
- **Measured corrosion rate** (from two thickness inspections separated by $\Delta t$ years):
  $$\text{CR}_{\text{meas}} = \frac{t_{\text{prev}} - t_{\text{curr}}}{\Delta t} \times 1000\quad [\text{mpy}]$$
- **Remaining life**:
  $$\text{RL} = \frac{CA_{\text{rem}}}{\text{CR}_{\text{mpy}} / 1000}\quad [\text{years}]$$
- **Screening next-inspection interval** (half-life heuristic):
  - Pressure vessels / separators (`API 510`-style cap): $\min(\text{RL} / 2,\ 10\text{ yr})$
  - Atmospheric tanks (`API 653`-style cap): $\min(\text{RL} / 2,\ 10\text{ yr})$ (note: formal API 653 uses specific internal/external caps up to 15–20 yr depending on shell/bottom & RBI)
  - Flowlines / piping (`API 570`-style cap): $\min(\text{RL} / 2,\ 5\text{ yr})$ for high-priority Class 1 screening

### Status Thresholds in `app.py`
- **Retire / Below `t_min`**: `t_actual <= t_min`
- **Critical**: `RL < 2.0 yr`
- **Watch**: `2.0 <= RL < 5.0 yr`
- **Healthy**: `RL >= 5.0 yr`

---

## Notes & Open Questions
- [ ] Add wall shear stress / erosional velocity (`API RP 14E`: $V_e = C / \sqrt{\rho_m}$) once line IDs and gas/liquid densities are populated.
- [ ] Calibrate `f_mitigation` against actual Battery 1 UT/coupon measurements.
- [ ] Add oxygen ingress flag for produced water storage tanks without gas blanketing.

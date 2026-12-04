# Benchmarks and tier notes

Moved out of SKILL.md («Pick the model»).

- Measured across two benchmarks:
  - **2026-11-20 (Antigravity 2.33.0, 5 tasks, 48 runs, 16 models):** every run passed except Hydrogen (Low) on one nested
    case of the largest task. Model time (small tasks / largest): Hydrogen (Low) 0.5 / 1.3 min, Hydrogen (Medium)
    0.7–1.5 / 3.8, Hydrogen (High) 1.1–2.7 / 8.7, Neon (Medium) 2.3–2.8 / 8.0, Neon (High) 3.6–5.9 / 17, Orchestrator
    (Neon) 4.5–6.3 / 21, Hydrogen (XHigh) 2.8–5.2 / 40, Carbon (High) & Orchestrator (Carbon) 11–21 / 26, Claude Sonnet
    5.5 (High) 0.8–1.6 / 6.3.
  - **2026-11-24 (Antigravity 2.35.0, 2 tasks: DAG scheduler 14 tests + 4-bug parser/offset/quota fix 4 tests, 20 runs,
    ≈ $10.50 at API prices in total):** times and costs match the plugin's usage records; the pass rates come only from
    that benchmark's own report (its folder is gone). Per that report every active Hydrogen & Neon run passed 100% — Hydrogen (Low) 24 / 36 s ($0.12–$0.15),
    Hydrogen (Medium) 53 / 72 s ($0.17–$0.30), **Neon (Low) 70 / 75 s ($0.30–$0.31)** (2× faster than Hydrogen (High)
    at about the same cost, so it joined `standard`), Hydrogen (High) 2.1 / 2.7 min, Neon (Medium) 2.1 / 2.7 min,
    Hydrogen (XHigh) 3.4 / 7.7 min, Neon (High) 4.6 / 5.6 min, Orchestrator (Neon) 5.5 min on A (`3` Neon + `4` Hydrogen
    calls; B > 9 min planning at the 540 s cap), Carbon (Medium) 4/4 at 8.3 min before final cutoff, Orchestrator (Carbon)
    & Carbon (High) > 9 min at the 540 s cap.
- `ultra` is Carbon at its recommended High effort — every step at full depth —, then Orchestrator (Carbon), where
  Carbon plans and Hydrogen carries the plan out. Per the changelog, paid Google AI Pro gets Neon and Orchestrator (Neon)
  since Antigravity 2.34; nothing there gives it Carbon. Only the configurable Orchestrator defaults to High effort
  (App 2.35.0: Settings > Models starts at High; there you also pick the Planner/Executor pair). Carbon's API price
  doubles on 2026-12-01.

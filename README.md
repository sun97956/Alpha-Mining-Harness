# Alpha-Mining-Harness

**Controlled LLM Factor Evolution**

Alpha-Mining-Harness (AMH) is a research harness for evolving cross-sectional equity factors with LLM sub-agents, deterministic formula checks, population admission rules, and auditable candidate records.

## Research Question

> Can LLM-driven factor evolution generate incremental predictive signals beyond traditional quantitative factors?

## Project Scope

| Area | Design |
|---|---|
| Initial population | 50 classic equity factors |
| Candidate generation | One LLM sub-agent assigned to each in-pool factor |
| Transformation families | Window, smoothing, normalization, neutralization, conditioning, synthesis, and related methods |
| Population control | Admission rules, correlation checks, validation elimination, and population cap |
| Audit trail | Population records and a ledger covering accepted and rejected candidates |

## How the System Works

```mermaid
flowchart LR
    A[Initial factor population] --> B[Assign one sub-agent per factor]
    B --> C[Propose mechanism and transformed formula]
    C --> D[Guardrails: operators, complexity, coverage]
    D --> E[Parent comparison and correlation checks]
    E -->|Does not pass| F[Reject and record in ledger]
    E -->|Passes| G[Admit to population]
    G --> H[Rolling validation elimination]
    H --> I[Managed factor population]
    I --> B
```

### Candidate generation

Each in-pool factor is assigned to one LLM sub-agent as the designated parent. The sub-agent proposes a transformed formula together with a mechanism hypothesis, a modification note, and an expected direction. Available transformation families include window-length changes, smoothing, normalization changes, neutralization, sign reversal, conditioning, ratio forms, weighted synthesis, product synthesis, conditional synthesis, and orthogonal synthesis.

Dual-parent hybridization is allowed: a candidate may keep its designated parent and select a second parent from the pool. To limit concentration on a small number of parents, each factor may be selected as the second parent at most **3 times per round**.

The material pack given to each sub-agent includes the current population (factor categories, economic meanings where available, and formulas) **and the previous round's candidate records**, including the transformations tried, the formulas proposed, and their evaluation outcomes. This history feedback is part of the main protocol; removing it defines the blind-generation ablation.

### Admission and records

A candidate must first pass formula guardrails, including an operator whitelist, a complexity limit, and coverage requirements. It is then compared with its parent on the sample period:

- the candidate's directional IC must be **higher than the parent's**, and
- its directional ICIR must be **no lower than the parent's**.

For dual-parent candidates, the comparison parent is the **stronger of the two parents**. The candidate must also pass a correlation check against the current pool: its maximum absolute correlation with any in-pool factor must not exceed **0.80**.

After admission, candidates go through **rolling validation elimination**: factors whose directional IC turns negative on the validation segment are removed from the pool. If the pool exceeds the population cap of **70** after validation, the excess is removed by sample-period absolute IC.

Every candidate is recorded in the ledger, including rejected candidates and rejection reasons, so the full evolution history can be audited.

## Experimental Protocol

### Initial population

The classic factor library contains 200 factors, of which 158 are transcribed into computable formulas. The initial population of **50 factors** is selected from the computable library by absolute 20-day Rank IC over **2000–2007**, with greedy de-duplication at a pairwise absolute-correlation threshold of **0.80**.

### Rolling windows

Evolution runs over three rolling windows and uses **only data through 2016**, so that the out-of-sample evaluation period is never touched during generation, admission, or validation elimination.

| Window | Sample period | Validation period |
|---|---|---|
| 1 | 2000–2007 | 2008–2010 |
| 2 | 2003–2010 | 2011–2013 |
| 3 | 2006–2013 | 2014–2016 |

Within each window, candidates are generated and compared with their parents on the sample period, admitted under the rules above, and then subject to validation elimination on the validation segment. The pool carries over to the next window.

### Evaluation split

Once the population is frozen after Window 3, factor pools are evaluated out of sample:

| Segment | Period | Use |
|---|---|---|
| Development | 2000–2016 | Evolution, validation, and model/iteration selection |
| Out-of-sample (OOS) | 2017–2019 | Final pool evaluation |
| Holdout | 2020–2026 | Final holdout evaluation |

The label is the 20-trading-day forward return, `close(t+21)/close(t+1)-1`. Factor performance is measured by daily cross-sectional Rank IC, sign-adjusted by each factor's expected direction (directional IC). Signal cut-off dates reserve a purge period so that 20-day labels do not cross segment boundaries.

### Protocol parameters

| Parameter | Value |
|---|---|
| Initial population | 50 classic factors |
| Population cap | 70 |
| Second-parent selection cap | 3 per round |
| Correlation gate | 0.80 (maximum absolute correlation with the pool) |
| Admission | Directional IC above parent and directional ICIR no lower than parent |
| Dual-parent comparison | Against the stronger parent |
| Validation elimination | Directional IC below zero on the validation segment |
| History in material pack | Previous round's candidate and validation records included |

## Repository Structure

```text
Alpha-Mining-Harness/
├── README.md              # this file
├── SKILL.md               # operating manual for the agents (read before running)
├── classic_library.md     # classic factor library index (200 factors)
├── classic_library/       # classic factors by family (13 files)
├── pool.json              # 158 computable classic factors with scorecards
├── population.json        # current factor population and elimination records
├── build_population.py    # build the initial population from pool.json
├── gen_context.py         # generate the material pack for one round
├── loop.py                # backtest candidates and apply admission rules
├── validate.py            # out-of-sample validation and elimination
├── engine_ext.py          # formula engine: operators, fields, evaluation
├── bt_ext.py              # backtest helpers (IC / ICIR / coverage)
├── conversions.py         # formula conversion utilities
├── requirements.txt       # Python dependencies
└── docs/                  # architecture diagram
```

## Getting Started

This section is a complete walkthrough of one evolution window. Follow the steps in order; each step names the exact command to run and the file it produces.

### What you need before starting

1. **Python 3.11 or later**, with the dependencies installed:

   ```bash
   git clone https://github.com/sun97956/Alpha-Mining-Harness.git
   cd Alpha-Mining-Harness
   pip install -r requirements.txt
   ```

2. **opencode**, the agent framework the system runs on. Install it from [opencode.ai](https://opencode.ai) and connect a model provider (any provider opencode supports). Check it works:

   ```bash
   opencode --version
   ```

3. **Market data.** The price panel is not in the repository. Put these four files in a `data/` folder in the repository root:

   ```text
   data/panel.parquet                 daily open/high/low/close/volume/mktcap panel
   data/securities.parquet            security master
   data/membership_intervals.parquet  point-in-time index membership
   data/spy_benchmark.parquet         benchmark series
   ```

   Without `data/panel.parquet` the backtest scripts cannot run. Agents never read these files directly; only the backtest scripts load them.

4. **The initial population.** `population.json` already contains the starting pool: 50 classic factors, all in-pool. Nothing to build for a first run.

### Step 1: generate the material pack

```bash
python gen_context.py
```

This writes `research/evolution/context_round1.md`: every in-pool factor with its formula and economic meaning, the 14 modification methods, the hard constraints, and the candidate format. The main agent reads this pack before assigning work.

### Step 2: run candidate generation in opencode

Start opencode in the repository root:

```bash
opencode
```

Then give the main agent this instruction, with the window dates filled in (Window 1 shown):

```text
Read SKILL.md and research/evolution/context_round1.md, then run one evolution
round for Window 1 (sample period 2000-01-03 to 2007-12-31, validation period
2008-01-01 to 2010-12-31). Assign one sub-agent per in-pool factor. Each
sub-agent modifies its assigned factor, optionally combining it with a second
factor it selects, and returns one candidate in the format SKILL.md specifies.
Save all candidates to research/evolution/candidates_round1.json.
```

What happens: the main agent spawns one sub-agent per in-pool factor (50 sub-agents in round 1). Each sub-agent sees the full pool, picks a modification method, and returns one candidate formula with its parent factor, method, expected sign, and a one-sentence mechanism hypothesis. The main agent collects the candidates into `research/evolution/candidates_round1.json`. This step uses model API calls; expect it to take a while and cost accordingly.

### Step 3: backtest and admission

```bash
python loop.py --candidates research/evolution/candidates_round1.json --train-start 2000-01-03 --train-end 2007-12-31
```

`loop.py` does four things in order: static guardrails (operator whitelist, at most 15 operators per formula, rolling windows at most 252 days), backtest on the sample period (20-day Rank IC, ICIR, coverage for every candidate and every parent), admission (a candidate enters the pool only if its directional IC beats its parent's, its directional ICIR is no lower, and its maximum absolute correlation with the pool is at most 0.80), and bookkeeping (results written to `population.json` and one line per candidate appended to `ledger.jsonl`).

### Step 4: validation elimination

```bash
python validate.py --window 1 --valid-start 2008-01-01 --valid-end 2010-12-31
```

The pool is frozen and scored on the validation period. Factors whose directional IC turns negative are eliminated; the rest carry over. A snapshot is saved to `research/evolution/population_window1.json`.

### Step 5: next window

Repeat Steps 1–4 with the next window's dates:

| Window | `--train-start` | `--train-end` | `--valid-start` | `--valid-end` |
|---|---|---|---|---|
| 1 | 2000-01-03 | 2007-12-31 | 2008-01-01 | 2010-12-31 |
| 2 | 2003-01-01 | 2010-12-31 | 2011-01-01 | 2013-12-31 |
| 3 | 2006-01-01 | 2013-12-31 | 2014-01-01 | 2016-12-31 |

Evolution uses only data through 2016. After Window 3 the pool is frozen; 2017–2019 (OOS) and 2020–2026 (holdout) are used only for final evaluation, never for generation or selection.

### Where things are recorded

- `population.json` — current pool: every factor's formula, parents, methods, scorecard, validation record, and status (in-pool or eliminated, with reason).
- `ledger.jsonl` — one line per candidate ever tried: formula, method, verdict, and sample-period metrics.
- `research/evolution/` — per-round material packs, candidate files, and window snapshots.
- `SKILL.md` — the operating manual the agents follow: round procedure, candidate format, hard constraints, selection rules. Read it before changing any rule.

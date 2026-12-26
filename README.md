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

### 1. Environment

Python 3.11 or later. Install the dependencies:

```bash
pip install -r requirements.txt
```

Candidate generation runs on [opencode](https://opencode.ai): the main agent is an opencode session and each sub-agent is one of its sub-agents. Install opencode and configure a model provider before running a round. `SKILL.md` is the operating manual the agents follow; read it before the first run.

### 2. Data

Market data is not distributed with the repository. Place the data files under `data/`:

```text
data/
├── panel.parquet               # daily price/volume panel, point-in-time constituents
├── securities.parquet          # security master
├── membership_intervals.parquet # index membership intervals
└── spy_benchmark.parquet       # benchmark series
```

Formula fields are limited to `open`, `high`, `low`, `close`, `volume`, `mktcap`, `mktret`, `ivol20`, and `resid_ret`. Agents never read raw data values; only the backtest scripts load the panel.

### 3. Initial population

`population.json` ships with the initial population of 50 classic factors. To rebuild it from `pool.json`:

```bash
python build_population.py
```

### 4. Running one evolution window

Each window has a sample period and a validation period (see the rolling-window table above). One round proceeds as follows.

Generate the material pack for the round (in-pool factors with economic meaning, method vocabulary, constraints, candidate format):

```bash
python gen_context.py
```

Start a fresh opencode session in the repository root and instruct the main agent to run the round for the stated window dates. The main agent assigns one sub-agent per in-pool factor; each sub-agent modifies its assigned factor, optionally combining it with a second factor it selects, and returns one candidate. Candidates are archived under `research/evolution/` (`round{n}_incoming.json`, then `candidates_round{n}.json`).

Backtest the candidates on the sample period and apply the admission rules:

```bash
python loop.py --candidates research/evolution/candidates_round1.json --train-start 2000-01-03 --train-end 2007-12-31
```

`loop.py` applies static guardrails first (operator whitelist, complexity cap 15, rolling-window cap 252 days), then computes IC, ICIR, and coverage for each candidate, checks the correlation gate (maximum absolute correlation with the pool above 0.80 is not admitted), and writes results back to `population.json` and `ledger.jsonl`.

Run validation elimination on the validation segment:

```bash
python validate.py --window 1 --valid-start 2008-01-01 --valid-end 2010-12-31
```

Factors whose directional IC on the validation segment is below zero are eliminated; survivors carry over to the next window. A population snapshot is saved under `research/evolution/`.

Repeat for Windows 2 and 3 with their sample and validation dates. Evolution uses only data through 2016; 2017–2019 and 2020–2026 are reserved for final evaluation of the frozen pool.

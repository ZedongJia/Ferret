# Ferret — Sparse-Region-Aware IPv6 Active Address Discovery

> **Ferreting Out the IPv6 Long Tail: Sparse-Region-Aware Active Address Discovery**

Ferret is a lightweight target generation algorithm (TGA) for IPv6 active address
discovery. Unlike prior work that collapses on the *long tail* of seed-sparse
Autonomous Systems (ASes), Ferret jointly optimizes three quantities that other
TGAs trade off against each other:

1. **Overall Hit** — total number of newly discovered active IPv6 addresses.
2. **Dense-AS coverage** — breadth over well-populated ASes.
3. **Sparse-tail hit rate** — productivity in ASes with only a handful of seeds,
   where prior candidate pools either saturate below budget or degenerate into
   noise.

## Abstract

IPv6 active address discovery is a fundamental primitive for internet-scale
network measurement, but existing target generation algorithms (TGAs) fail
systematically on the long tail of seed-sparse ASes: their sparse-tail candidate
pool either saturates well below the probing budget, or scales without
translating into hits — the tail hit rate collapses to a few percent. Any
solution must also preserve overall Hit and dense-AS coverage.

We propose **Ferret**, a lightweight system that meets these three requirements
jointly. A **Bidirectional Divisive Hierarchical Clustering (BiDHC)** with
**min–max splitting** folds a two-stage **backward-and-transfer** step into its
recursion, so outliers in seed-sparse subtrees are recovered rather than
discarded. Within each region, a **conditional posterior-mean depth-first
search** — backed by a **global marginal fallback** when the conditional
history is empty — keeps candidate ordering data-driven exactly where prior
methods degenerate to noise. **Independent per-region budgets with pool-aware
rebalancing** then route freed budget to surviving high-productivity regions
without cannibalizing head coverage.

Evaluated against eight recent TGAs on IPv6 Hitlist snapshots (January–April
2026), Ferret delivers the highest Hit and the highest dense-AS coverage across
probing budgets from 10M to 50M, and an order-of-magnitude higher hit rate in
the seed-sparse tail. It runs **6–10× faster** than any method reaching
comparable Hit or AS coverage, with **no GPU requirement**.

## Method Overview

Ferret is a three-stage pipeline. Each stage is implemented in
[core/](core/) and drives the loop in [main.py](main.py).

| Stage              | Module                                     | Role                                                                 |
|--------------------|--------------------------------------------|----------------------------------------------------------------------|
| Region mining      | [core/miner.py](core/miner.py)             | Cluster seeds into pattern regions via BiDHC + backward-transfer     |
| Target generation  | [core/generator.py](core/generator.py)     | Conditional posterior-mean DFS with global marginal fallback         |
| Probing / feedback | [core/scanner.py](core/scanner.py)         | Alias filtering, ZMap probing, feedback-driven per-region rebalancing|

### 1. Region Mining — Bidirectional Divisive Hierarchical Clustering
[core/miner.py](core/miner.py) turns raw seed addresses into a set of `Region`
objects, each described by a 32-nibble pattern vector with a subset of *free*
nibbles.

- **Min–max split** ([miner.py:140](core/miner.py#L140)):
  at each recursion, pick the fixed-nibble candidate with **minimum entropy**
  (most concentrated), then pull the **max-count value** as the selected group
  and recurse on the rest.
- **Bidirectional traversal**: the recursion is run **left-to-right** and then
  **right-to-left** ([miner.py:278-288](core/miner.py#L278-L288)). This exposes
  both prefix- and suffix-dominated structure without doubling the seed set.
- **Backward-and-transfer** ([miner.py:50](core/miner.py#L50)):
  singleton outliers that fall out of a subtree are not discarded — they are
  (a) turned into a low-byte `TYPE_TRANSFER` region of their own, and
  (b) attached by Hamming-nearest match to the surviving regions in the same
  branch. This is what recovers the sparse tail.

### 2. Target Generation — Conditional Posterior-Mean DFS
[core/generator.py](core/generator.py) generates probe targets per region.

- For each region, a **global marginal** `P(nibble = v)` over all seeds is
  precomputed ([generator.py:102-110](core/generator.py#L102-L110)) using a
  Beta(1,1) posterior:  `(1 + hits) / (2 + hits + misses)`.
- The DFS walks free nibbles in order. At each depth it prefers the
  **conditional posterior mean** given the already-fixed nibbles
  ([generator.py:34-52](core/generator.py#L34-L52)); when the conditional
  history is empty (no seed matches so far), it falls back to the
  **global marginal**. This keeps ordering data-driven even in sparse subtrees.
- The workload is fanned out over a `multiprocessing.Pool`
  ([generator.py:170](core/generator.py#L170)) so region generation scales
  linearly with worker count.

### 3. Probing & Pool-Aware Rebalancing
[core/scanner.py](core/scanner.py) drives ZMap and returns feedback.

- **Alias filter**: incoming targets that fall inside a known
  aliased prefix (a `SubnetTree`) are counted as pseudo-hits and never probed
  ([scanner.py:75](core/scanner.py#L75)).
- **Cache filter**: any target already stored in the SQLite address map is
  short-circuited ([scanner.py:68](core/scanner.py#L68)).
- **ZMap invocation**: the remaining set is shuffled and passed to
  `zmap.icmpv6_scan` in [core/backbone/zmap.py](core/backbone/zmap.py).
- **Feedback → rebalancing**: `Generator.update`
  ([generator.py:226](core/generator.py#L226)) re-scores each region:
  a region whose posterior hit rate falls below `--thre` is frozen
  (`max_budget = 0`), freeing its share of the probing budget for surviving,
  high-productivity regions.

The outer loop in [main.py:52](main.py#L52) repeats generate → scan → update
for up to `LoopCount = 10` rounds, or until the budget is exhausted.

## Data

Ferret consumes the public **IPv6 Hitlist** dataset from
<https://ipv6hitlist.github.io/>.

### Seed addresses

```sh
wget https://alcatraz.net.in.tum.de/ipv6-hitlist-service/open/responsive-addresses.txt.xz
xz -d responsive-addresses.txt.xz
```

### Aliased-prefix database

Required to filter out aliased regions before probing:

```sh
wget https://alcatraz.net.in.tum.de/ipv6-hitlist-service/open/aliased-prefixes.txt.xz
xz -d aliased-prefixes.txt.xz
```

## Installation

Ferret targets Linux and requires Python 3.10+, ZMap ≥ 3.0 with IPv6 support,
and root privileges to send raw ICMPv6.

```sh
# system packages
sudo apt-get install zmap

# python dependencies
pip install numpy psutil tqdm pysubnettree
```

`pysubnettree` provides the `SubnetTree` module used for aliased-prefix
lookups; on some distributions it may require `libcrypto`/`libssl` headers.

## Usage

Ferret must be run with **root** (raw socket access for ZMap).

```sh
sudo python main.py \
    --zmap-args     "sudo zmap --ipv6-source-ip=<IPv6_ADDR> -M icmp6_echoscan -c 1" \
    --seed          <path_to_seed_txt> \
    --alias-prefix-db-path <path_to_aliased_prefixes_txt> \
    --output-dir    <output_dir> \
    --budget        10000000 \
    --workers       24 \
    --thre          0.1 \
    --alpha         2
```

### CLI Arguments

| Flag                        | Short | Type   | Description                                                                        |
|-----------------------------|-------|--------|------------------------------------------------------------------------------------|
| `--zmap-args`               | `-z`  | str    | Full ZMap invocation string (must include `--ipv6-source-ip`, probe module, etc.)  |
| `--seed`                    | `-s`  | str    | Seed file (`.txt`, one IPv6 per line; SQLite planned)                              |
| `--alias-prefix-db-path`    | `-l`  | str    | Path to aliased-prefixes file                                                      |
| `--output-dir`              | `-o`  | str    | Output directory (created if missing)                                              |
| `--budget`                  | `-c`  | int    | Total probing budget (number of addresses to send)                                 |
| `--workers`                 | `-w`  | int    | Number of worker processes for the generation pool                                 |
| `--thre`                    | `-t`  | float  | Minimum tolerated per-region hit rate `τ`; regions below this are frozen           |
| `--alpha`                   | `-a`  | int    | `α` — minimum number of free nibbles per leaf region (BiDHC stopping criterion)    |

### Outputs

Written under `--output-dir`:

- `address.sqlite` — cumulative address map (probed / cached / aliased).
- `address.csv`    — final dump of all addresses (including four types: [seed, alias, forward, transfer]).
- `metric.txt`     — a single line `elapsed_seconds,peak_rss_MiB`.

> Note: forward + transfer = Gen

## Repository Layout

```
Ferret-repo/
├── main.py                       # entry point: budget loop and process pool
├── core/
│   ├── data.py                   # Region / Address dataclasses + SQLite AddrMap
│   ├── miner.py                  # BiDHC region mining
│   ├── generator.py              # Conditional posterior-mean DFS target gen
│   ├── scanner.py                # Alias filter + ZMap driver + feedback
│   └── backbone/
│       ├── zmap.py               # real ZMap ICMPv6 backend
│       └── fake.py               # deterministic fake backend for offline runs
└── README.md
```

## Reproducing the Paper Results

The evaluation in the paper uses IPv6 Hitlist snapshots from **January–April
2026** and compares Ferret against eight recent TGAs at budgets of
10M / 20M / 30M / 40M / 50M. To reproduce a single point:

1. Download the corresponding snapshot from
   [ipv6hitlist.github.io](https://ipv6hitlist.github.io/).
2. Split into `seed` / `ground-truth` by AS as described in §4 of the paper.
3. Run the CLI above with `--budget` set to the target point.
4. Compare `address.csv` against the ground truth for Hit, AS coverage, and
   sparse-tail hit rate.

Ferret is CPU-only; on a 24-core machine a 10M-budget run completes in roughly
the same wall-clock time as the ZMap probing itself.

## Citation

TBD.

## License

TBD.

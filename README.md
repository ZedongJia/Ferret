# Ferret — Thorough IPv6 Active Address Discovery

> **Ferreting Beyond the Seed Distribution: Thorough IPv6 Active Address Discovery**

Ferret is a lightweight target generation algorithm (TGA) for IPv6 active address discovery. It mines latent hit-dense regions regardless of their representation in the seed distribution while preserving Autonomous System (AS) coverage in both
breadth and depth.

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
├── LICENSE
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

## License

MIT License. See [LICENSE](LICENSE) for details.

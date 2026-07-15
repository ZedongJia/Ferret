# Ferreting Out the IPv6 Long Tail: Sparse-Region-Aware Active Address Discovery

```abstract
IPv6 active address discovery is a fundamental primitive for internet-scale network measurement, but existing target generation algorithms (TGAs) fail systematically on the long tail of seed-sparse ASes: their sparse-tail candidate pool either saturates well below the probing budget, or scales without translating into hits---the tail hit rate collapses to a few percent. Any solution must also preserve overall Hit and dense-AS coverage.

We propose Ferret, a lightweight system that meets these three requirements jointly. A Bidirectional Divisive Hierarchical Clustering with min--max splitting folds a two-stage backward-and-transfer step into its recursion, so outliers in seed-sparse subtrees are recovered rather than discarded. Within each region, a conditional posterior-mean depth-first search---backed by a global marginal fallback when the conditional history is empty---keeps candidate ordering data-driven exactly where prior methods degenerate to noise. Independent per-region budgets with pool-aware rebalancing then route freed budget to surviving high-productivity regions without cannibalizing head coverage.

Evaluated against eight recent TGAs on IPv6 Hitlist snapshots (January--April 2026), Ferret delivers the highest Hit and the highest dense-AS coverage across probing budgets from 10M to 50M, and an order-of-magnitude higher hit rate in the seed-sparse tail. It runs 6--10 times faster than any method reaching comparable Hit or AS coverage, with no GPU requirement.
```

## Data Info

IPv6Hitlist

all data is from `https://ipv6hitlist.github.io/`

## Acquire Seed Dataset

```sh
wget https://alcatraz.net.in.tum.de/ipv6-hitlist-service/open/responsive-addresses.txt.xz
xz -d responsive-addresses.txt.xz

```

## Acquire Aliased Prefixes

```sh
wget https://alcatraz.net.in.tum.de/ipv6-hitlist-service/open/aliased-prefixes.txt.xz
xz -d aliased-prefixes.txt.xz

```

## Run

acquire `root`

```sh
python main.py \
    --zmap-args "sudo zmap --ipv6-source-ip=[IPv6_address] -M icmp6_echoscan -c 1" \
    --seed [path_to_seed] \
    --alias-prefix-db-path [path_to_aliased_prefix_file] \
    --output-dir [output_dir] \
    --budget 10000000 \
    --workers 24 \
    --thre 0.1 \
    --alpha 2
```


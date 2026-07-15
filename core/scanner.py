from itertools import chain

import SubnetTree
from .data import TYPE_ALIAS, ProbeRequest, ADDRMAP, Address, Feedback
import typing
import random
from tqdm import tqdm
from .backbone import zmap, fake

DEFAULT_PROBERS = [
    "icmpv6",
    # "tcp/22",
    # "udp/161",
    # "esp",
]

# implement the probe types of DEFAULT_PROBERS
REG_SCAN_FUNC: dict[str, typing.Callable[[str, list[str], set[str]], None]] = {
    # "icmpv6": fake.icmpv6_scan,
    "icmpv6": zmap.icmpv6_scan,
    # "icmpv6": _6travel.icmpv6_scan,
    # "tcp/22": _6travel.tcp22_scan,
    # "udp/161": _6travel.udp161_scan,
    # "esp": _6travel.esp_scan,
}


class Scanner:
    def __init__(self, zmap_args: str, alias_prefix_db_path: str):
        self._zmap_args = zmap_args
        self._aptree = self._load_aptree(alias_prefix_db_path)

    def _load_aptree(self, alias_prefix_db_path: str) -> SubnetTree.SubnetTree:
        # Create subnet tree and load prefixes
        tree = SubnetTree.SubnetTree()

        print(f"[+] Loading prefixes from {alias_prefix_db_path}...")
        prefix_count = 0
        with open(alias_prefix_db_path, "r") as f:
            for line in tqdm(f):
                line = line.rstrip("\n")
                if line:
                    try:
                        tree[line] = line
                        prefix_count += 1
                    except ValueError as e:
                        print(f"Warning: Skipping invalid prefix '{line}': {e}")

        print(f"[+] Loaded {prefix_count} prefixes")
        return tree

    def _clip(
        self,
        requests: list[ProbeRequest],
        budget: int,
        addr_str2info: dict[str, tuple[str, str]],
        addr_str2addr: dict[str, Address],
    ):
        cache_hit = 0
        alias_hit = 0

        # scan targets
        scan_targets = set[str]()
        scan_requests: list[ProbeRequest] = []
        for request in tqdm(requests, desc="[Scan] Lookuping", dynamic_ncols=True):
            addr = ADDRMAP.get_addr_by_addr(request.addr_str)

            # [CheckPoint 1]: check if the address has been detected
            if addr is not None:
                cache_hit += 1
                addr_str2addr[addr._str] = addr
                continue

            # [CheckPoint 2]: check if the address is in alias prefix
            if request.addr_str in self._aptree:
                alias_hit += 1
                addr_str2info[request.addr_str] = (TYPE_ALIAS, request.probes[0])
                continue

            # [Rest] need to be scanned
            scan_targets.add(request.addr_str)
            scan_requests.append(request)

        # clip targets
        if len(scan_targets) > budget:
            scan_targets = set(random.sample(list(scan_targets), budget))
            scan_requests = list(
                filter(lambda request: request.addr_str in scan_targets, scan_requests)
            )

        return scan_requests, len(scan_targets), cache_hit, alias_hit

    def _scan(
        self, requests: list[ProbeRequest], addr_str2info: dict[str, tuple[str, str]]
    ):
        scan_hit = 0
        scan_total = 0

        # active
        active_addrs = set[str]()
        for probe_idx in range(len(DEFAULT_PROBERS)):
            if len(requests) == 0:
                break

            probe_map: dict[str, dict[str, list[ProbeRequest]]] = {
                probe: {} for probe in DEFAULT_PROBERS
            }
            for request in requests:
                probe = request.probes[probe_idx]

                _addr_map = probe_map[probe]
                if request.addr_str not in _addr_map:
                    _addr_map[request.addr_str] = []
                probe_map[probe][request.addr_str].append(request)
                addr_str2info[request.addr_str] = (request._type, probe)

            rest_requests = []
            for probe in probe_map:
                _addr_map = probe_map[probe]
                if len(_addr_map) == 0:
                    continue

                # scan
                addr_strs = list(_addr_map.keys())
                random.shuffle(addr_strs)
                REG_SCAN_FUNC[probe](self._zmap_args, addr_strs, active_addrs)
                scan_total += len(addr_strs)

                # update
                for _addr_str, _requests in _addr_map.items():
                    if _addr_str in active_addrs:
                        scan_hit += 1
                        continue
                    rest_requests.extend(_requests)
            requests = rest_requests

        return active_addrs, scan_hit, scan_total

    def scan(self, requests: list[ProbeRequest], budget: int) -> tuple[Feedback, int]:
        """
        Reply Structure: Feedback
        """

        # results from db
        addr_str2addr: dict[str, Address] = {}

        # target address info (wrote back to db)
        addr_str2info = dict[str, tuple[str, str]]()

        scan_requests, num_of_scan_targets, cache_hit, alias_hit = self._clip(
            requests, budget, addr_str2info, addr_str2addr
        )
        budget -= num_of_scan_targets

        active_addrs, scan_hit, scan_total = self._scan(scan_requests, addr_str2info)

        # save back to db
        ADDRMAP.begin()
        for addr_str, (_type, probe) in tqdm(
            addr_str2info.items(),
            total=len(addr_str2info),
            desc="[Scan] Saving",
            dynamic_ncols=True,
        ):
            is_active = addr_str in active_addrs
            addr_id = ADDRMAP.add(addr_str, probe, _type, is_active)
            addr_str2addr[addr_str] = Address(addr_id, addr_str, probe, is_active)
        # commit
        ADDRMAP.commit()

        # generate responses for scan & alias requests
        feedback: Feedback = {}
        for request in tqdm(
            requests,
            desc="[Scan] Packing",
            dynamic_ncols=True,
        ):
            addr = addr_str2addr.get(request.addr_str, None)
            if addr is None:
                # is clipped
                continue
            if request.region._id not in feedback:
                feedback[request.region._id] = (request.region, [])
            feedback[request.region._id][1].append(addr)

        print(
            f"Cache hit: {cache_hit:<10}"
            f" | Alias hit: {alias_hit:<10}"
            f" | Scan hit: {scan_hit}/{scan_total} ({scan_hit/(scan_total + 0.00001):.2%})"
            f" | Addr Hit: {scan_hit}/{num_of_scan_targets} ({scan_hit/(num_of_scan_targets + 0.00001):.2%})"
            f" | Total Requests: {len(requests):<10}"
        )

        return feedback, budget

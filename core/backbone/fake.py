import random

RESPONSE_RATE = 0.3


def icmpv6_scan(zmap_args: str, addr_strs: list[str], active_addresses: set[str]):
    for addr_str in random.sample(addr_strs, int(RESPONSE_RATE * len(addr_strs))):
        active_addresses.add(addr_str)

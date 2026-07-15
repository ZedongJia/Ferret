import os

TMP_DIR = "tmp"
os.makedirs(TMP_DIR, exist_ok=True)


def icmpv6_scan(zmap_args: str, addr_strs: list[str], active_addresses: set[str]):
    with open(os.path.join(TMP_DIR, "tmp_input.txt"), "w") as fout:
        for addr_str in addr_strs:
            fout.write(addr_str + "\n")
    os.system(
        zmap_args
        + f" --ipv6-target-file={os.path.join(TMP_DIR, 'tmp_input.txt')} -o {os.path.join(TMP_DIR, 'tmp_output.csv')}"
    )
    with open(os.path.join(TMP_DIR, "tmp_output.csv"), "r") as fout:
        for line in fout:
            active_addresses.add(line.rstrip("\n"))

import math
import os
import time
import psutil
import numpy as np
import multiprocessing
import multiprocessing.pool
from core.miner import RegionMiner
from core.scanner import Scanner
from core.generator import Generator
from core.data import load_addrs, ADDRMAP, Region
import argparse

MemoryProcess = psutil.Process()
Peak_mem = 0.0
Time_point = 0.0


"""
attempt to try at least 10 rounds
"""
LoopCount = 10


def inspect_init():
    global Time_point
    Time_point = time.time()


def inspect_check():
    global Peak_mem

    rss = MemoryProcess.memory_info().rss / 1024 / 1024
    Peak_mem = max(Peak_mem, rss)
    print(
        f">> RSS: {rss:.2f} MB, Peak RSS: {Peak_mem:.2f} MB, Running time: {time.time() - Time_point:.2f} s"
    )


def mining_allocation_regions(alpha: int):
    """
    创建miner局部变量, 此函数退出释放内存
    """

    # mining regions
    miner = RegionMiner()
    regions = miner.mine(alpha)

    return regions


def probing_allocation_regions(
    args: dict, regions: list[Region], pool: multiprocessing.pool.Pool
):
    global Time_point

    generator = Generator(regions, args["threshold"], pool)

    scanner = Scanner(args["zmap_args"], args["alias_prefix_db_path"])

    loop = 0
    loop_budget = args["total_budget"]

    while loop_budget > 0:
        print()
        print(f"Loop {loop}, budget: {loop_budget}".center(50, "*"))

        generator.set_scale_factor(args["total_budget"], LoopCount)

        requests = generator.generate()

        if len(requests) == 0:
            # exhausted
            print("Terminated (exhausted)")
            break

        feedback, loop_budget = scanner.scan(requests, loop_budget)
        generator.update(feedback)
        loop += 1

        inspect_check()


def get_args():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "-z",
        "--zmap-args",
        type=str,
        required=True,
        help="zmap arguments",
    )
    parser.add_argument(
        "-s",
        "--seed",
        type=str,
        required=True,
        help="seed path (.txt or .sqlite[support later])",
    )
    parser.add_argument(
        "-l",
        "--alias-prefix-db-path",
        type=str,
        required=True,
        help="alias prefix database path",
    )
    parser.add_argument(
        "-o", "--output-dir", type=str, required=True, help="output dirpath"
    )
    parser.add_argument("-c", "--budget", type=int, required=True, help="budget")
    parser.add_argument(
        "-w", "--workers", type=int, required=True, help="number of process workers"
    )
    parser.add_argument(
        "-t", "--thre", type=float, required=True, help="minimal tolerated hit rate"
    )
    parser.add_argument("-a", "--alpha", type=int, required=True, help="alpha-region")

    args = parser.parse_args()
    os.makedirs(args.output_dir, exist_ok=True)
    return {
        "zmap_args": args.zmap_args,
        "seed_path": args.seed,
        "alias_prefix_db_path": args.alias_prefix_db_path,
        "db_path": os.path.join(args.output_dir, "address.sqlite"),
        "output_metric": os.path.join(args.output_dir, "metric.txt"),
        "output_path": os.path.join(args.output_dir, "address.csv"),
        "total_budget": args.budget,
        "max_workers": args.workers,
        "threshold": args.thre,
        "alpha": args.alpha,
    }
    

if __name__ == "__main__":

    inspect_init()
    np.random.seed(2026)
    args = get_args()
    print(args)

    # 避免子进程由于竞争父进程相同资源而锁死（一些第三方库）
    multiprocessing.set_start_method("spawn")

    with multiprocessing.Pool(args["max_workers"]) as pool:
        # 立即启动所有 worker 进程，提前fork，避免后续fork太多内存
        for f in pool.imap_unordered(time.sleep, [0] * args["max_workers"]):
            pass

        if os.path.exists(args["db_path"]):
            os.system(f"rm -f {args['db_path']}")

        load_addrs(args["seed_path"], args["db_path"])
        inspect_check()

        regions = mining_allocation_regions(args["alpha"])
        inspect_check()

        probing_allocation_regions(args, regions, pool)

        hit = ADDRMAP.dump(args["output_path"])
        print(">> Final hit:", hit, ", Rate:", f"{hit / args['total_budget']:.2f}")
        inspect_check()
        with open(args["output_metric"], "w") as f:
            # time,mem
            f.write(f"{time.time() - Time_point},{Peak_mem}")

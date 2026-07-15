import math
import time
import numpy as np
from multiprocessing.pool import Pool
from tqdm import tqdm
from .data import (
    Region,
    ProbeRequest,
    Feedback,
    vec2addr_str,
    addr_str2vec,
)
from typing import List, Tuple, Dict


def _allocate_recursive(
    targets: List[str],
    budget: int,
    seg_mat: np.ndarray,
    reward_vec: np.ndarray,
    nibble_to_col: Dict[int, int],
    current_addr_vec: List[int],
    remaining_nibbles: List[int],
    indices: np.ndarray,
    global_proba: dict[tuple[int, int], float],
):
    """递归分配地址（在子进程中执行）"""
    if len(remaining_nibbles) == 0:
        if len(indices) == 0:
            targets.append(vec2addr_str(current_addr_vec))
        return

    nibble_scores = []
    for nibble in remaining_nibbles:
        if len(indices) == 0:
            # fallback [new direction]
            for val in range(16):
                nibble_scores.append(
                    (nibble, val, global_proba[(nibble, val)])
                )
        else:
            # maximize
            col_idx = nibble_to_col[nibble]
            rewards = reward_vec[indices]
            for val in range(16):
                val_mask = seg_mat[indices, col_idx] == val
                hits = np.sum(rewards[val_mask] == 1)
                misses = np.sum(rewards[val_mask] == 0)
                sampled_proba = (1 + hits) / (2 + hits + misses)
                nibble_scores.append(
                    (nibble, val, sampled_proba)
                )

    nibble_scores.sort(key=lambda x: (-x[2], x[0]))
    # sel_nibble = nibble_scores[0][0]

    for nibble, val, _ in nibble_scores:
        # if nibble != sel_nibble:
        #     continue
        current_addr_vec[nibble] = val
        col_idx = nibble_to_col[nibble]
        new_mask = seg_mat[indices, col_idx] == val
        new_indices = indices[new_mask]
        new_remaining = [n for n in remaining_nibbles if n != nibble]

        if len(targets) >= budget:
            return

        _allocate_recursive(
            targets,
            budget,
            seg_mat,
            reward_vec,
            nibble_to_col,
            current_addr_vec,
            new_remaining,
            new_indices,
            global_proba,
        )


def _process_region_worker(args) -> Tuple[List[str], int]:
    (
        rid,
        free_nibbles,
        pattern_vec,
        seg_mat,
        reward_vec,
        nibble_to_col,
        budget,
    ) = args

    # 生成 targets
    targets = []

    if budget == 0:
        return targets, rid

    """
    Global Proba Guide
    """
    global_proba = {}
    # (nibble, value) : proba
    for nibble in free_nibbles:
        col_idx = nibble_to_col[nibble]
        for val in range(16):
            val_mask = seg_mat[:, col_idx] == val
            hits = np.sum(reward_vec[val_mask] == 1)
            misses = np.sum(reward_vec[val_mask] == 0)
            global_proba[(nibble, val)] = (1 + hits) / (2 + hits + misses)

    _allocate_recursive(
        targets,
        budget,
        seg_mat,
        reward_vec,
        nibble_to_col,
        pattern_vec,
        free_nibbles,
        np.arange(len(seg_mat)),
        global_proba,
    )

    return targets, rid


class Generator:
    def __init__(
        self,
        regions: list[Region],
        threshold: float,
        pool: Pool,
    ) -> None:
        self._regions = regions
        self._rid2region = {region._id: region for region in regions}

        self._max_budget_per_region = (
            16  # k: scaling factor for budget allocation (default 16)
        )
        self._threshold = threshold  # τ: global hit rate threshold
        self._pool = pool

        # number of works per worker processing
        self._chunksize = 20

    def set_scale_factor(self, total_budget: int, expect_loop_num: int):
        self._max_budget_per_region = int(
            math.ceil(total_budget / len(self._regions) / expect_loop_num)
        )
        print("[Generator] Set Max budget per region:", self._max_budget_per_region)

    def _wrap_args(self):
        for region in self._regions:
            if region.max_budget == 0:
                budget = 0
            else:
                budget = math.ceil(region.hit_rate * self._max_budget_per_region)
            # budget = math.ceil(region.hit_rate * region.max_budget)

            yield (
                region._id,
                region.free_nibbles,
                region.pat_vec,
                region.seg_mat,
                region.reward_vec,
                region.nibble_to_col,
                budget,
            )

    def generate(self) -> list[ProbeRequest]:
        print("[Generator] Start generating...")
        requests = []
        rest_regions = []

        st = time.time()
        rid2probes = {}
        for targets, rid in tqdm(
            self._pool.imap_unordered(
                _process_region_worker, self._wrap_args(), chunksize=self._chunksize
            ),
            total=len(self._regions),
            desc=f"[Generator] Generating",
            dynamic_ncols=True,
        ):
            if len(targets) == 0:
                # drop
                self._rid2region.pop(rid, None)
                continue

            region = self._rid2region[rid]

            if rid not in rid2probes:
                rid2probes[rid] = list(
                    map(
                        lambda x: x[0],
                        sorted(region.probe_cnter.items(), key=lambda x: -x[1]),
                    )
                )

            # 将 targets_data 转换为 Target 对象
            for target in targets:
                # 找到对应的 Region
                requests.append(
                    ProbeRequest(
                        addr_str=target,
                        _type=region._type,
                        probes=rid2probes[rid],
                        region=region,
                    )
                )
            rest_regions.append(region)

        ed = time.time()
        print(
            f"Generated: {len(requests)}, time cost: {ed-st:.2f}s, avg: {(ed-st)/len(self._regions):.4f}s/region"
        )
        print(
            "Drop regions:",
            len(self._regions) - len(rest_regions),
            ", Rest:",
            len(rest_regions),
        )
        self._regions = rest_regions
        return requests

    def update(self, feedback: Feedback):
        # 对每个Region进行向量化更新
        for region, addrs in tqdm(
            feedback.values(),
            total=len(feedback),
            desc="[Generator] Updating",
            dynamic_ncols=True,
        ):
            # hit / gen
            num_hit = 0
            num_gen = 0

            new_seg_vecs = []
            new_rewards = []
            for addr in addrs:
                addr_vec = addr_str2vec(addr._str)
                new_seg_vecs.append(
                    [addr_vec[nibble] for nibble in region.free_nibbles]
                )

                if addr.is_active:
                    region.probe_cnter[addr.probe] += 1
                    new_rewards.append(1)
                    num_hit += 1
                else:
                    new_rewards.append(0)
                num_gen += 1

            new_seg_mat = np.array(new_seg_vecs, dtype=np.uint8)
            new_reward_vec = np.array(new_rewards, dtype=np.uint8)

            # 追加到现有矩阵
            region.seg_mat = np.vstack([region.seg_mat, new_seg_mat], dtype=np.uint8)
            region.reward_vec = np.concatenate(
                [region.reward_vec, new_reward_vec], dtype=np.uint8
            )

            # update budget
            region.num_hit += num_hit
            region.num_gen += num_gen
            # calc hit rate
            region.hit_rate = (1 + region.num_hit) / (2 + region.num_gen)

            # if num_hit > 0:
            #     # increase budget [warm up]
            #     region.max_budget = min(
            #         region.max_budget * 2, self._max_budget_per_region
            #     )
            # else:
            if region.hit_rate < self._threshold:
                # can not tolerate
                region.max_budget = 0

import numpy as np
from .data import (
    ADDRMAP,
    _Region,
    Region,
    DIM,
    DIM_SET,
    addr_str2vec,
    TYPE_FORWARD,
    TYPE_TRANSFER,
)
from .scanner import DEFAULT_PROBERS
from tqdm import tqdm
from collections import Counter


class RegionMiner:
    def __init__(self) -> None:
        self._regions: list[_Region] = []
        self._pat2rid: dict[tuple, int] = {}

        self._is_actives: list[bool] = []
        self._probes: list[str] = []
        vecs = []
        for addr_str, probe, is_active in tqdm(
            ADDRMAP.query("SELECT addr_str, probe, is_active FROM addresses"),
            desc="[RegionMiner] Loading",
            dynamic_ncols=True,
        ):
            self._is_actives.append(is_active)
            self._probes.append(probe)
            vecs.append(addr_str2vec(addr_str))

        self._vec_mat = np.array(vecs, dtype=np.uint8)

        self._batch_size = 100

        self._total_outlier = 0
        self._total_iter_counting = 0
        self._total_transfer_counting = 0

    def _make_pat_vec(
        self, addr_idxes: list[int], free_nibbles: list[int]
    ) -> list[int]:
        pat_vec = self._vec_mat[addr_idxes[0]].tolist()
        for nibble in free_nibbles:
            pat_vec[nibble] = Region.MASK
        return pat_vec

    def _transfer(
        self,
        outlier_idxes: list[int],
        region_idxes: list[int],
        fixed_nibbles: set[int],
        alpha: int,
        bar: tqdm,
    ):
        # low-byte transfer
        free_nibbles = sorted(DIM_SET.difference(fixed_nibbles))[-alpha:]
        for outlier_idx in outlier_idxes:
            self._total_transfer_counting += 1
            self._make_region(
                free_nibbles.copy(),
                [outlier_idx],
                TYPE_TRANSFER,
            )

        # region-based transfer
        if len(self._regions) == 0:
            bar.update(len(outlier_idxes))
            return
        pat_mat = np.array(
            [self._regions[region_idx].pat_vec for region_idx in region_idxes],
            dtype=np.uint8,
        )
        mask_mat = pat_mat == Region.MASK  # 布尔掩码, (num_regions, n)

        for start in range(0, len(outlier_idxes), self._batch_size):
            end = start + self._batch_size
            batch_outlier_idxes = outlier_idxes[start:end]

            # 提取当前批次的向量 (batch, n)
            bvec_mat = self._vec_mat[batch_outlier_idxes, :]
            if bvec_mat.ndim == 1:
                # keep dim
                bvec_mat = bvec_mat.reshape(1, -1)

            # 广播计算差值: (batch, num_regions, n)
            diffs = pat_mat[None, :, :] - bvec_mat[:, None, :]

            # 忽略 masked 维度
            diffs[:, mask_mat] = 0

            # 统计每个 outlier 与每个 region 的不匹配维度数
            dists = np.count_nonzero(diffs, axis=2)  # (batch, num_regions)

            # 每行取最小值
            min_dists = dists.min(axis=1)

            # 处理本批每个 outlier
            for i, outlier_idx in enumerate(batch_outlier_idxes):
                self._total_transfer_counting += 1
                min_distance = min_dists[i]
                candidate_idxs = np.where(dists[i] == min_distance)[0]
                for ref_idx in candidate_idxs:
                    self._make_region(
                        self._regions[region_idxes[ref_idx]].free_nibbles.copy(),
                        [outlier_idx],
                        TYPE_TRANSFER,
                    )
                bar.update(1)

    def _make_region(
        self,
        free_nibbles: list[int],
        addr_idxes: list[int],
        region_type: str,
    ):
        pat_vec = self._make_pat_vec(addr_idxes, free_nibbles)
        pat_key = tuple(pat_vec)

        if pat_key in self._pat2rid:
            ret_rid = self._pat2rid[pat_key]
            # update existing region: 追加 seg_vec 和 reward
            region = self._regions[ret_rid]
            region.idxes.update(addr_idxes)
        else:
            ret_rid = len(self._regions)
            self._pat2rid[pat_key] = ret_rid
            self._regions.append(
                _Region(
                    set(addr_idxes),
                    free_nibbles,
                    pat_vec,
                    region_type,
                )
            )
        return ret_rid

    def _minmax_split(
        self,
        addr_idxes: list[int],
        alpha: int,
        fixed_nibbles: set[int],
        is_reversed: bool,
    ) -> tuple[list[int], list[int]]:
        r"""
        fixed_nibbles: !shared
        """

        sub_mat = self._vec_mat[addr_idxes, :]  # (k, 32), uint8 — 无额外内存
        counts = np.array(
            [np.bincount(sub_mat[:, d], minlength=16) for d in range(DIM)]
        )  # (32, 16)
        probs = counts / len(addr_idxes)
        entropies = -np.sum(probs * np.log2(np.where(probs > 0, probs, 1.0)), axis=1)

        fixed_nibbles.update(np.where(entropies == 0)[0].tolist())

        if DIM - len(fixed_nibbles) <= alpha:
            return addr_idxes, []

        # min entropy nibble
        entropies[entropies == 0] = 5
        if is_reversed:
            # right -> left
            min_ = DIM - 1 - entropies[::-1].argmin().item()
        else:
            # left -> right
            min_ = entropies.argmin().item()

        nibble_vec = sub_mat[:, min_].flatten()

        # max covering nibble
        max_ = np.bincount(nibble_vec).argmax()

        sel_idxes = []
        rest_idxes = []
        for addr_idx, is_sel in zip(addr_idxes, nibble_vec == max_):
            if is_sel:
                sel_idxes.append(addr_idx)
            else:
                rest_idxes.append(addr_idx)

        return sel_idxes, rest_idxes

    def _minmaxDHC(
        self,
        addr_idxes: list[int],
        alpha: int,
        fixed_nibbles: set[int],
        bar: tqdm,
        is_reversed: bool,
    ) -> tuple[list[int], list[int]]:
        self._total_iter_counting += 1

        if len(addr_idxes) == 1:
            self._total_outlier += 1
            return addr_idxes, []

        if DIM - len(fixed_nibbles) <= alpha:
            bar.update(len(addr_idxes))
            return [], [
                self._make_region(
                    sorted(DIM_SET.difference(fixed_nibbles)),
                    [addr_idx for addr_idx in addr_idxes],
                    TYPE_FORWARD,
                )
            ]

        outlier_idxes = []
        region_idxes = []
        rest_addr_idxes = addr_idxes

        transfer_fixed_nibbles = fixed_nibbles.copy()

        while len(rest_addr_idxes) != 0:
            # fixed nibbles 是每轮当前 rest addr idxes 的
            sel_addr_idxes, rest_addr_idxes = self._minmax_split(
                rest_addr_idxes,
                alpha,
                fixed_nibbles,
                is_reversed,
            )
            _outlier_idxes, _region_idxes = self._minmaxDHC(
                sel_addr_idxes,
                alpha,
                fixed_nibbles.copy(),
                bar,
                is_reversed,
            )
            outlier_idxes.extend(_outlier_idxes)
            region_idxes.extend(_region_idxes)

        if len(region_idxes) != 0 and len(outlier_idxes) != 0:
            self._transfer(
                outlier_idxes, region_idxes, transfer_fixed_nibbles, alpha, bar
            )
            outlier_idxes.clear()

        return outlier_idxes, region_idxes

    def _to_region(self, rid: int, region: _Region):
        # counter
        probe_cnter = {probe: 1 for probe in DEFAULT_PROBERS}
        seg_vecs = []
        rewards = []
        for idx in region.idxes:
            seg_vecs.append(self._vec_mat[idx, region.free_nibbles])
            if self._is_actives[idx]:
                probe_cnter[self._probes[idx]] += 1
                rewards.append(1)
            else:
                rewards.append(0)

        return Region(
            rid,
            region.free_nibbles,
            region.pat_vec,
            region._type,
            np.array(seg_vecs, dtype=np.uint8),
            np.array(rewards, dtype=np.uint8),
            {nibble: idx for idx, nibble in enumerate(region.free_nibbles)},
            probe_cnter,
        )

    def mine(self, alpha: int = 4):
        self._regions = []
        self._pat2rid.clear()

        addr_idxes = list(range(len(self._is_actives)))

        with tqdm(
            total=len(addr_idxes) * 2,
            desc=f"[RegionMiner] Clustering",
            dynamic_ncols=True,
        ) as bar:
            outliers, region_idxes = self._minmaxDHC(
                addr_idxes, alpha, set(), bar, False
            )
            self._transfer(outliers, region_idxes, set(), alpha, bar)
            print("Add current regions Entropy [left->right]:", len(self._regions))

            outliers, region_idxes = self._minmaxDHC(
                addr_idxes, alpha, set(), bar, True
            )
            self._transfer(outliers, region_idxes, set(), alpha, bar)
            print("Add current regions Entropy [right->left]:", len(self._regions))

        print(Counter(map(lambda x: x._type, self._regions)).most_common())

        print("Total transfer counting:", self._total_transfer_counting)
        print("Total iter counting:", self._total_iter_counting)
        print("Total regions:", len(self._regions))

        regions = [
            self._to_region(rid, region)
            for rid, region in tqdm(
                enumerate(self._regions),
                total=len(self._regions),
                desc="[RegionMiner] Converting",
                dynamic_ncols=True,
            )
        ]

        return regions

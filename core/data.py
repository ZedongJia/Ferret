from copy import copy
import sqlite3
import numpy as np
from ipaddress import IPv6Address
from dataclasses import dataclass
import typing

from tqdm import tqdm

DIM = 32
DIM_SET = set(range(DIM))


TYPE_FORWARD = "forward"
TYPE_TRANSFER = "transfer"
TYPE_ALIAS = "alias"
TYPE_SEED = "seed"


def addr_str2vec(addr_str: str) -> list[int]:
    # 直接获取 16 字节的二进制表示
    packed = IPv6Address(addr_str).packed
    vec = [0] * 32
    for i, byte in enumerate(packed):
        vec[2 * i] = (byte >> 4) & 0xF  # 高 4 位
        vec[2 * i + 1] = byte & 0xF  # 低 4 位
    return vec


def vec2addr_str(vec: list[int]) -> str:
    return IPv6Address(
        ":".join(
            [
                "".join(map(lambda val: hex(val)[2:], vec[i : i + 4]))
                for i in range(0, DIM, 4)
            ]
        )
    ).compressed


@dataclass
class Address:
    _id: int  # rowid in SQLite
    _str: str
    probe: str = ""
    is_active: bool = False

    def copy_str(self) -> str:
        return copy(self._str)

    def __repr__(self) -> str:
        return (
            f"<Address: {IPv6Address(self._str).exploded:40}"
            + f", probe: {self.probe:5}"
            + f", is_active: {self.is_active:1}"
            + ">"
        )


class AddrMap:
    def __init__(self) -> None:
        pass

    def setup(self, db_path: str = ":memory:") -> None:
        self._conn = sqlite3.connect(db_path)
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS addresses (
                addr_str TEXT PRIMARY KEY,
                probe TEXT DEFAULT '-',
                type TEXT DEFAULT '-',
                is_active INTEGER DEFAULT 0
            )
            """)
        self._conn.commit()

    def add(
        self,
        addr_str: str,
        probe: str,
        _type: str,
        is_active: bool,
    ) -> int:
        """插入地址，重复插入不报错，返回 ROWID（1-based）"""
        cursor = self._conn.execute(
            """
            INSERT OR IGNORE INTO addresses (addr_str, probe, type, is_active)
            VALUES (?, ?, ?, ?)
            """,
            (addr_str, probe, _type, int(is_active)),
        )
        assert cursor.lastrowid is not None
        if cursor.lastrowid == 0:
            raise Exception("WARNING: duplicated address found!", addr_str)
        return cursor.lastrowid

    def get_addr_by_addr(self, addr_str: str) -> typing.Optional[Address]:
        row = self._conn.execute(
            "SELECT rowid, addr_str, probe, is_active FROM addresses WHERE addr_str = ?",
            (addr_str,),
        ).fetchone()
        if row is None:
            return None
        return Address(
            _id=row[0],
            _str=row[1],
            probe=row[2],
            is_active=bool(row[3]),
        )

    def get_addr_by_idx(self, idx: int) -> Address:
        """根据 ROWID 读取地址信息"""
        row = self._conn.execute(
            "SELECT rowid, addr_str, probe, is_active FROM addresses WHERE rowid = ?",
            (idx,),
        ).fetchone()
        if row is None:
            raise IndexError(f"Address with rowid {idx} not found")
        return Address(
            _id=row[0],
            _str=row[1],
            probe=row[2],
            is_active=bool(row[3]),
        )

    def begin(self) -> None:
        """手动开启一个显式事务，用于批量插入加速"""
        self._conn.execute("BEGIN")

    def commit(self):
        self._conn.commit()

    def get_vec(self, idx: int) -> list[int]:
        """根据 ROWID 返回向量（从 addr_str 实时计算）"""
        row = self._conn.execute(
            "SELECT addr_str FROM addresses WHERE rowid = ?", (idx,)
        ).fetchone()
        if row is None:
            raise IndexError(f"Address with rowid {idx} not found")
        return addr_str2vec(row[0])

    def query(self, sql: str):
        return self._conn.execute(sql).fetchall()

    def dump(self, file_path: str) -> int:
        """导出非种子地址到 CSV，返回活跃地址数量"""
        # 先查询总数，供 tqdm 显示进度条
        total = self._conn.execute("SELECT COUNT(*) FROM addresses").fetchone()[0]

        cursor = self._conn.execute(
            "SELECT addr_str, probe, type, is_active FROM addresses"
        )
        hit = 0
        with open(file_path, "w") as fout:
            fout.write("address,probe,type,is_active\n")
            for addr_str, probe, _type, is_active in tqdm(
                cursor,
                total=total,
                desc="[AddrMap] Dumping",
                dynamic_ncols=True,
            ):
                if is_active and _type != TYPE_SEED:
                    hit += 1
                fout.write(f"{addr_str},{probe},{_type},{is_active}\n")
        return hit


ADDRMAP = AddrMap()


def pattern2str(pattern_vec: list[int]):
    return "".join([hex(x)[2:] if x != 16 else "*" for x in pattern_vec])


@dataclass
class _Region:
    idxes: set[int]
    free_nibbles: list[int]
    pat_vec: list[int]
    _type: str


@dataclass
class Region:
    _id: int
    # fixed part [ordered by left-right]
    free_nibbles: list[int]

    # fixed part
    pat_vec: list[int]

    # fixed part
    _type: str

    # probe history matrices (vectorized storage)
    seg_mat: np.ndarray
    reward_vec: np.ndarray

    # nibble 到矩阵列索引的映射
    nibble_to_col: dict

    # counter
    probe_cnter: dict[str, int]

    # budget beta distribution
    num_hit: int = 0
    num_gen: int = 0
    # alpha / (alpha + beta) default 1/2
    hit_rate: float = 0.5
    max_budget: int = 1

    MASK = 16

    def __repr__(self) -> str:
        return f"Region(size={self.seg_mat.shape[0]}, pattern={pattern2str(self.pat_vec)}, type={self._type})"


@dataclass
class ProbeRequest:
    addr_str: str
    _type: str
    probes: list[str]
    region: Region


Feedback = dict[int, tuple[Region, list[Address]]]


def load_addrs(file_path: str, db_path: str = ":memory:"):
    ADDRMAP.setup(db_path)

    with open(file_path) as f:
        ADDRMAP.begin()
        for idx, line in enumerate(f, 1):
            if idx % 10000 == 0:
                print(f"{idx} addresses loaded", end="\r")
            addr_str = line.rstrip()
            probe = "icmpv6"

            if not addr_str:
                continue
            ADDRMAP.add(
                addr_str,
                probe,
                TYPE_SEED,
                is_active=True,
            )

        ADDRMAP.commit()

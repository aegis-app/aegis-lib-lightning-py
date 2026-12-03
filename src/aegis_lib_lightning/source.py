"""雷活動度 (気象庁 雷ナウキャスト) の取り込み (Python 版)。

Node 版 aegis-lib-lightning の source.ts の移植。気象庁の雷
ナウキャスト (要素 thns) の実況フレームを巡回し、タイルを復号・
集約して都道府県単位の下書きを作る。変換と集約は convert が
担い、本モジュールは巡回と失敗分離を行う。

📌 作法は有効集合型 (停電情報・通信障害情報と同じ):
- スコープは全国を1つ ("jma-nowcast") とする。タイル群は
  1フレームを一体として読むため、部分的な取得・復号の失敗を
  「その地域だけ活動なし」とは読まず、巡回全体を失敗として
  fetched_scopes から外す (ストア側が前回状態を保持し、活動の
  消失と誤読しない)
- 健全に読めた巡回で活動が無い県は、下書きが無いこと自体が
  「活動なし」の確定情報になる

📌 フレームは10分ごとに更新される。対象時刻一覧で前回と同じ
実況フレームなら、タイルの再取得をせず前回の下書きをそのまま返す。

📌 Node 版との表現差: Node 版はタイル取得を同時実行 (既定12)
し、復号済みタイルの並びは完了順で不定だが、集約結果は順序に
依存しない (都道府県・市区町村とも決定的な並びへ整列するため)
ため、本移植のスレッドプールでも出力は同一になる。
"""

from __future__ import annotations

import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

from aegis_lib_core import USER_AGENT

from .convert import (
    LIGHTNING_TARGET_TIMES_URL,
    DecodedLightningTile,
    LightningGeoIndex,
    aggregate_lightning_tiles,
    decode_lightning_tile,
    lightning_tile_coords,
    lightning_tile_url,
    load_lightning_geo_index,
    parse_lightning_target_times,
    to_lightning_drafts,
)
from .types import LightningDraft

# ⚡ スコープ (全国を1つ。store の applyLightningSnapshot と対応)
LIGHTNING_SCOPE = "jma-nowcast"

FetchText = Callable[[str], str]
FetchBinary = Callable[[str], bytes]


def _fetch_text_default(url: str) -> str:
    """取得の既定実装 (User-Agent + 15秒タイムアウト)。"""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            body: bytes = res.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"気象庁が {e.code} を返しました ({url})") from e
    return body.decode("utf-8")


def _fetch_binary_default(url: str) -> bytes:
    """取得の既定実装 (バイナリ。User-Agent + 15秒タイムアウト)。"""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            return res.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"気象庁が {e.code} を返しました ({url})") from e


@dataclass
class LightningFailure:
    """スコープ単位の失敗 (ストアは前回状態を保持する)。"""

    scope: str
    message: str

    def to_dict(self) -> dict:
        return {"scope": self.scope, "message": self.message}


@dataclass
class LightningSnapshots:
    drafts: list[LightningDraft] = field(default_factory=list)
    fetched_scopes: list[str] = field(default_factory=list)
    failures: list[LightningFailure] = field(default_factory=list)


class LightningSource:
    """対象時刻一覧 → 実況フレームのタイル群 → 集約、の巡回を行う。"""

    def __init__(
        self,
        fetch_text: FetchText | None = None,
        fetch_binary: FetchBinary | None = None,
        geo_index: LightningGeoIndex | None = None,
        concurrency: int = 12,
    ):
        self._fetch_text: FetchText = fetch_text if fetch_text is not None else _fetch_text_default
        self._fetch_binary: FetchBinary = (
            fetch_binary if fetch_binary is not None else _fetch_binary_default
        )
        self._concurrency = concurrency
        self._geo_index = geo_index
        # 🕐 前回処理した実況フレームと、その下書き (同じフレーム
        # の再巡回ではタイルを取り直さない)
        self._last_valid_time: str | None = None
        self._last_drafts: list[LightningDraft] = []

    def fetch_snapshots(self) -> LightningSnapshots:
        """1巡回分を取得する。失敗はスコープ全体の失敗として分離する。"""
        try:
            drafts = self._fetch_drafts()
            return LightningSnapshots(
                drafts=drafts, fetched_scopes=[LIGHTNING_SCOPE], failures=[]
            )
        except Exception as err:  # noqa: BLE001 (Node 版も全例外を失敗として分離する)
            return LightningSnapshots(
                drafts=[],
                fetched_scopes=[],
                failures=[LightningFailure(scope=LIGHTNING_SCOPE, message=str(err))],
            )

    def _fetch_drafts(self) -> list[LightningDraft]:
        text = self._fetch_text(LIGHTNING_TARGET_TIMES_URL)
        parsed = parse_lightning_target_times(text)
        if not parsed.ok or parsed.value is None:
            raise RuntimeError(
                f"雷活動度の対象時刻一覧を解釈できませんでした: {parsed.reason}"
            )
        frame = parsed.value
        # 🕐 同じ実況フレームなら前回の下書きを使い回す
        if frame.valid_time == self._last_valid_time:
            return self._last_drafts
        if self._geo_index is None:
            self._geo_index = load_lightning_geo_index()
        geo = self._geo_index
        coords = lightning_tile_coords()

        def work(coord: dict[str, int]) -> DecodedLightningTile:
            url = lightning_tile_url(frame.base_time, frame.valid_time, coord["x"], coord["y"])
            buf = self._fetch_binary(url)
            decoded = decode_lightning_tile(buf, coord["x"], coord["y"])
            if not decoded.ok or decoded.value is None:
                raise RuntimeError(
                    f"雷活動度のタイル ({coord['x']}/{coord['y']}) を復号できませんでした: {decoded.reason}"
                )
            return decoded.value

        workers = max(1, min(self._concurrency, len(coords)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            tiles = list(pool.map(work, coords))
        drafts = to_lightning_drafts(aggregate_lightning_tiles(tiles, geo), frame)
        self._last_valid_time = frame.valid_time
        self._last_drafts = drafts
        return drafts


_default_source: LightningSource | None = None


def fetch_lightning_snapshots() -> LightningSnapshots:
    """既定インスタンスでの取得 (Node 版 fetchLightningSnapshots 相当)。"""
    global _default_source
    if _default_source is None:
        _default_source = LightningSource()
    return _default_source.fetch_snapshots()

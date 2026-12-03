"""テスト: 雷活動度ソース (巡回・失敗分離・フレーム再利用)。
Node 版 aegis-lib-lightning の tests/source.test.ts の鏡像。

📌 取得関数は URL → 応答のスタブに差し替え、実フィクスチャ
(2026-12-03 06:20 JST の実況フレーム) で作法を検証する:
- 活動のある巡回: 実タイル3枚 + 残りは活動なしタイルで、
  5県の下書きが立つ (期待値は convert の集約テストと同一)
- 静穏な巡回: 全タイル活動なしでもスコープは健全 (下書き
  ゼロが「活動なし」の確定情報)
- 失敗分離: 対象時刻・タイルのいずれが壊れてもスコープ
  全体を落とし、前回状態を保持させる (活動の消失と誤読
  させない)
"""

import re
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from aegis_lib_lightning import (
    LIGHTNING_TARGET_TIMES_URL,
    LightningSource,
    load_lightning_geo_index,
)

FIXTURES = Path(__file__).parent / "fixtures" / "lightning"

ACTIVE_TILES = {
    "219/101": "lightning-tile-219-101.png",
    "221/102": "lightning-tile-221-102.png",
    "222/102": "lightning-tile-222-102.png",
}


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def fixture_buf(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class StubState:
    def __init__(self):
        self.target_times: str | Exception = fixture_text("lightning-targettimes-n3.json")
        self.tile_error: Exception | None = None
        self.tile_override: dict[str, bytes] = {}
        # 🌤️ 実タイルの活動を出すかどうか (False は全国静穏の巡回)
        self.active = True
        self.binary_calls = 0


def make_source(state: StubState) -> LightningSource:
    def fetch_text(url: str) -> str:
        assert url == LIGHTNING_TARGET_TIMES_URL
        if isinstance(state.target_times, Exception):
            raise state.target_times
        return state.target_times

    def fetch_binary(url: str) -> bytes:
        state.binary_calls += 1
        if state.tile_error is not None:
            raise state.tile_error
        m = re.search(r"/thns/8/(\d+)/(\d+)\.png$", url)
        assert m, f"unexpected tile url: {url}"
        key = f"{m.group(1)}/{m.group(2)}"
        if key in state.tile_override:
            return state.tile_override[key]
        fixture = ACTIVE_TILES.get(key) if state.active else None
        return fixture_buf(fixture or "lightning-tile-empty.png")

    return LightningSource(
        fetch_text=fetch_text,
        fetch_binary=fetch_binary,
        geo_index=load_lightning_geo_index(),
    )


def patched_tile() -> bytes:
    buf = bytearray(fixture_buf("lightning-tile-219-101.png"))
    plte_at = buf.index(b"PLTE")
    buf[plte_at + 4 + 6] = 1
    buf[plte_at + 4 + 7] = 2
    buf[plte_at + 4 + 8] = 3
    return bytes(buf)


class SourceTest(unittest.TestCase):
    def test_活動のある巡回は5県の下書きとスコープが返る(self):
        state = StubState()
        snap = make_source(state).fetch_snapshots()
        self.assertEqual(snap.fetched_scopes, ["jma-nowcast"])
        self.assertEqual(snap.failures, [])
        self.assertEqual([d.pref_code for d in snap.drafts], ["34", "35", "38", "42", "44"])
        yamaguchi = next(d for d in snap.drafts if d.pref_code == "35")
        self.assertEqual(yamaguchi.key, "lightning:35")
        self.assertEqual(yamaguchi.max_level, 1)
        self.assertEqual(yamaguchi.mesh_count, 19)
        self.assertEqual(yamaguchi.valid_time, "2026-12-02T21:20:00.000Z")
        self.assertGreater(state.binary_calls, 200)  # 対象タイル全域 (245枚) を読む

    def test_静穏な巡回は下書きゼロでもスコープは健全(self):
        state = StubState()
        state.active = False
        snap = make_source(state).fetch_snapshots()
        self.assertEqual(snap.fetched_scopes, ["jma-nowcast"])
        self.assertEqual(snap.failures, [])
        self.assertEqual(snap.drafts, [])

    def test_対象時刻が壊れていればスコープ全体を落とす(self):
        state = StubState()
        state.target_times = "not json"
        snap = make_source(state).fetch_snapshots()
        self.assertEqual(snap.fetched_scopes, [])
        self.assertEqual(len(snap.failures), 1)
        self.assertEqual(snap.failures[0].scope, "jma-nowcast")
        self.assertEqual(snap.drafts, [])

    def test_タイルの取得失敗はスコープ全体を落とす(self):
        state = StubState()
        state.tile_error = RuntimeError("network down")
        snap = make_source(state).fetch_snapshots()
        self.assertEqual(snap.fetched_scopes, [])
        self.assertEqual(len(snap.failures), 1)
        self.assertEqual(snap.drafts, [])

    def test_未知の色のタイルはスコープ全体を落とす(self):
        state = StubState()
        state.tile_override["219/101"] = patched_tile()
        snap = make_source(state).fetch_snapshots()
        self.assertEqual(snap.fetched_scopes, [])
        self.assertEqual(len(snap.failures), 1)

    def test_同じ実況フレームの再巡回ではタイルを取り直さない(self):
        state = StubState()
        source = make_source(state)
        first = source.fetch_snapshots()
        calls_after_first = state.binary_calls
        self.assertGreater(calls_after_first, 0)
        second = source.fetch_snapshots()
        self.assertEqual(state.binary_calls, calls_after_first)
        self.assertEqual(
            [d.to_dict() for d in second.drafts], [d.to_dict() for d in first.drafts]
        )
        self.assertEqual(second.fetched_scopes, ["jma-nowcast"])


if __name__ == "__main__":
    unittest.main()

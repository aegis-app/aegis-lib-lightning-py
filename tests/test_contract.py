"""契約テスト: Node 版 aegis-lib-lightning との出力一致 (言語間契約)。

tests/fixtures/expected/ は Node 版 (dist ビルド) の変換器を実
フィクスチャへ通して得た出力そのもの。Python 版の出力
(to_dict() の辞書) がこれと完全一致することを固定する。
期待値の再生成は Node 版リポジトリで変換器をビルドし、
parseLightningTargetTimes / decodeLightningTile /
aggregateLightningTiles / toLightningDrafts / meshCodeOf の
戻り値を JSON 化する。

📌 表現差の扱い:
- フィールド名は Node 版と同じ camelCase (to_dict が変換する)
- 活動度ごとのメッシュ数 (levelCounts) は辞書として比較する
  (JS の整数様キー順と Python の挿入順の違いは dict の等価に
  影響しない)
"""

import json
import unittest
from collections import Counter
from pathlib import Path

import _bootstrap  # noqa: F401
from aegis_lib_lightning import (
    aggregate_lightning_tiles,
    decode_lightning_tile,
    load_lightning_geo_index,
    mesh_code_of,
    parse_lightning_target_times,
    to_lightning_drafts,
)

FIXTURES = Path(__file__).parent / "fixtures"
LIGHTNING = FIXTURES / "lightning"
EXPECTED = FIXTURES / "expected"


def load(base: Path, name: str):
    return json.loads((base / name).read_text(encoding="utf-8"))


class NodeContractTest(unittest.TestCase):
    def test_対象時刻フレームが_node版と完全一致する(self):
        parsed = parse_lightning_target_times(
            (LIGHTNING / "lightning-targettimes-n3.json").read_text(encoding="utf-8")
        )
        self.assertTrue(parsed.ok)
        expected = load(EXPECTED, "frame.json")
        self.assertEqual({"ok": True, "value": parsed.value.to_dict()}, expected)

    def test_タイル復号の活動度別ピクセル数が_node版と完全一致する(self):
        expected = load(EXPECTED, "tile-level-counts.json")
        for name, x, y in [
            ("lightning-tile-219-101.png", 219, 101),
            ("lightning-tile-221-102.png", 221, 102),
            ("lightning-tile-222-102.png", 222, 102),
            ("lightning-tile-229-99.png", 229, 99),
            ("lightning-tile-empty.png", 231, 107),
        ]:
            decoded = decode_lightning_tile((LIGHTNING / name).read_bytes(), x, y)
            self.assertTrue(decoded.ok, name)
            counts = {str(k): v for k, v in Counter(decoded.value.levels).items()}
            self.assertEqual(counts, expected[name], name)

    def test_集約結果が_node版と完全一致する(self):
        geo = load_lightning_geo_index()
        tiles = []
        for name, x, y in [
            ("lightning-tile-219-101.png", 219, 101),
            ("lightning-tile-221-102.png", 221, 102),
            ("lightning-tile-222-102.png", 222, 102),
        ]:
            decoded = decode_lightning_tile((LIGHTNING / name).read_bytes(), x, y)
            self.assertTrue(decoded.ok)
            tiles.append(decoded.value)
        actual = [a.to_dict() for a in aggregate_lightning_tiles(tiles, geo)]
        self.assertEqual(actual, load(EXPECTED, "activities.json"))

    def test_下書きが_node版と完全一致する(self):
        geo = load_lightning_geo_index()
        frame = parse_lightning_target_times(
            (LIGHTNING / "lightning-targettimes-n3.json").read_text(encoding="utf-8")
        ).value
        tiles = []
        for name, x, y in [
            ("lightning-tile-219-101.png", 219, 101),
            ("lightning-tile-221-102.png", 221, 102),
            ("lightning-tile-222-102.png", 222, 102),
        ]:
            decoded = decode_lightning_tile((LIGHTNING / name).read_bytes(), x, y)
            self.assertTrue(decoded.ok)
            tiles.append(decoded.value)
        drafts = to_lightning_drafts(aggregate_lightning_tiles(tiles, geo), frame)
        self.assertEqual([d.to_dict() for d in drafts], load(EXPECTED, "drafts.json"))

    def test_メッシュコードが_node版と一致する(self):
        expected = load(EXPECTED, "mesh.json")
        self.assertEqual(mesh_code_of(35.6812, 139.7671), expected["tokyoStation"])


if __name__ == "__main__":
    unittest.main()

"""テスト: 雷活動度の変換 (対象時刻・PNG復号・集約)。Node 版
aegis-lib-lightning の tests/convert.test.ts の鏡像。

📌 フィクスチャは 2026-12-03 06:20 JST の実況フレーム
(basetime 20261202212000 UTC) の実物:
- lightning-targettimes-n3.json: 対象時刻一覧そのまま
- lightning-tile-*.png: 実タイル (219-101 は活動度1・2、
  229-99 は活動度1〜3、empty は活動なしタイルの RGBA 形式)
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
from aegis_lib_lightning.convert import DecodedLightningTile, LightningFrame

FIXTURES = Path(__file__).parent / "fixtures" / "lightning"


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def fixture_buf(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def patched_tile() -> bytes:
    """パレットの1色 (活動度1の黄) を未知の色へ差し替えた実タイル。"""
    buf = bytearray(fixture_buf("lightning-tile-219-101.png"))
    plte_at = buf.index(b"PLTE")
    # PLTE の3色目 (index 2 = 活動度1) を (1,2,3) に変える
    buf[plte_at + 4 + 6] = 1
    buf[plte_at + 4 + 7] = 2
    buf[plte_at + 4 + 8] = 3
    return bytes(buf)


class TargetTimesTest(unittest.TestCase):
    def test_実フィクスチャから_thns_の最新実況フレームを選ぶ(self):
        parsed = parse_lightning_target_times(fixture_text("lightning-targettimes-n3.json"))
        self.assertTrue(parsed.ok)
        self.assertEqual(parsed.value.base_time, "20261202212000")
        self.assertEqual(parsed.value.valid_time, "20261202212000")
        self.assertEqual(parsed.value.valid_time_iso, "2026-12-02T21:20:00.000Z")

    def test_形が壊れていれば解釈健全性の失敗にする(self):
        self.assertFalse(parse_lightning_target_times("not json").ok)
        self.assertFalse(parse_lightning_target_times("{}").ok)
        self.assertFalse(parse_lightning_target_times("[]").ok)
        # thns を含まない一覧 (降水系 N1 の形) は実況フレームなしとして失敗
        no_thns = json.dumps(
            [
                {
                    "basetime": "20261202212000",
                    "validtime": "20261202212000",
                    "elements": ["hrpns", "hrpns_nd"],
                }
            ]
        )
        self.assertFalse(parse_lightning_target_times(no_thns).ok)
        # 項目の形が違うものは黙って読み飛ばさない
        broken = json.dumps([{"basetime": "20261202212000", "validtime": "20261202212000"}])
        self.assertFalse(parse_lightning_target_times(broken).ok)
        # 予報フレームだけでは実況にならない
        forecast_only = json.dumps(
            [
                {
                    "basetime": "20261202212000",
                    "validtime": "20261202213000",
                    "elements": ["thns"],
                }
            ]
        )
        self.assertFalse(parse_lightning_target_times(forecast_only).ok)


class PngDecodeTest(unittest.TestCase):
    def test_実タイル_パレット形式_の色が活動度になる(self):
        t219 = decode_lightning_tile(fixture_buf("lightning-tile-219-101.png"), 219, 101)
        self.assertTrue(t219.ok)
        counts = Counter(t219.value.levels)
        self.assertEqual(counts.get(1), 38968)
        self.assertEqual(counts.get(2), 2767)
        self.assertEqual(counts.get(3, 0), 0)
        self.assertEqual(counts.get(4, 0), 0)

        t229 = decode_lightning_tile(fixture_buf("lightning-tile-229-99.png"), 229, 99)
        self.assertTrue(t229.ok)
        counts229 = Counter(t229.value.levels)
        self.assertEqual(counts229.get(1), 18321)
        self.assertEqual(counts229.get(2), 1872)
        self.assertEqual(counts229.get(3), 199)

    def test_活動なしタイル_rgba_全透明_は全て_0(self):
        empty = decode_lightning_tile(fixture_buf("lightning-tile-empty.png"), 231, 107)
        self.assertTrue(empty.ok)
        self.assertTrue(all(lv == 0 for lv in empty.value.levels))

    def test_未知の色と壊れたデータは解釈健全性の失敗にする(self):
        decoded = decode_lightning_tile(patched_tile(), 219, 101)
        self.assertFalse(decoded.ok)
        # PNG でないデータ
        self.assertFalse(decode_lightning_tile(b"not a png", 0, 0).ok)
        self.assertFalse(decode_lightning_tile(b"", 0, 0).ok)


class MeshCodeTest(unittest.TestCase):
    def test_東京駅の三次メッシュは_53394611(self):
        self.assertEqual(mesh_code_of(35.6812, 139.7671), "53394611")


class AggregateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.geo = load_lightning_geo_index()

    def _real_tiles(self) -> list[DecodedLightningTile]:
        tiles = []
        for name, x, y in [
            ("lightning-tile-219-101.png", 219, 101),
            ("lightning-tile-221-102.png", 221, 102),
            ("lightning-tile-222-102.png", 222, 102),
        ]:
            d = decode_lightning_tile(fixture_buf(name), x, y)
            self.assertTrue(d.ok)
            tiles.append(d.value)
        return tiles

    def test_実タイル3枚から都道府県単位の活動が立つ(self):
        acts = aggregate_lightning_tiles(self._real_tiles(), self.geo)
        by_pref = {a.pref_code: a for a in acts}
        self.assertEqual(sorted(by_pref.keys()), ["34", "35", "38", "42", "44"])

        yamaguchi = by_pref["35"]
        self.assertEqual(yamaguchi.pref_name, "山口県")
        self.assertEqual(yamaguchi.max_level, 1)
        self.assertEqual(yamaguchi.mesh_count, 19)
        self.assertEqual(yamaguchi.level_counts, {"1": 19})
        yamaguchi_munis = {m.name: m.mesh_count for m in yamaguchi.municipalities}
        self.assertEqual(yamaguchi_munis.get("宇部市"), 16)
        self.assertEqual(yamaguchi_munis.get("山口市"), 2)
        self.assertEqual(yamaguchi_munis.get("山陽小野田市"), 2)

        self.assertEqual(by_pref["44"].mesh_count, 14)
        hiroshima = by_pref["34"]
        self.assertEqual(hiroshima.mesh_count, 17)
        self.assertEqual(hiroshima.municipalities[0].name, "呉市")
        ehime = by_pref["38"]
        self.assertEqual(ehime.mesh_count, 2)
        self.assertEqual(ehime.municipalities[0].name, "松山市")
        nagasaki = by_pref["42"]
        self.assertEqual(nagasaki.mesh_count, 1)
        self.assertEqual(nagasaki.municipalities[0].name, "対馬市")

    def test_合成タイルの活動度4ブロックが市区町村の最大活動度になる(self):
        # 松山市の中心 (33.839, 132.765) を含むタイルは (222, 102)。
        # そのピクセル付近に活動度4のブロックを置く
        levels = bytearray(256 * 256)
        for row in range(100, 110):
            for col in range(105, 115):
                levels[row * 256 + col] = 4
        tile = DecodedLightningTile(x=222, y=102, width=256, height=256, levels=bytes(levels))
        acts = aggregate_lightning_tiles([tile], self.geo)
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts[0].pref_code, "38")
        self.assertEqual(acts[0].max_level, 4)
        self.assertEqual(acts[0].municipalities[0].name, "松山市")
        self.assertEqual(acts[0].municipalities[0].max_level, 4)
        self.assertGreater(acts[0].mesh_count, 0)
        self.assertEqual(list(acts[0].level_counts.keys()), ["4"])

    def test_活動のないタイル群は空(self):
        empty = decode_lightning_tile(fixture_buf("lightning-tile-empty.png"), 231, 107)
        self.assertTrue(empty.ok)
        self.assertEqual(aggregate_lightning_tiles([empty.value], self.geo), [])


class DraftTest(unittest.TestCase):
    def test_キーと活動度名と時刻がフレームから決まる(self):
        frame = LightningFrame(
            base_time="20261202212000",
            valid_time="20261202212000",
            base_time_iso="2026-12-02T21:20:00.000Z",
            valid_time_iso="2026-12-02T21:20:00.000Z",
        )
        from aegis_lib_lightning import LightningPrefectureActivity
        from aegis_lib_lightning.types import LightningMunicipality

        drafts = to_lightning_drafts(
            [
                LightningPrefectureActivity(
                    pref_code="35",
                    pref_name="山口県",
                    max_level=2,
                    municipalities=[
                        LightningMunicipality(code="35202", name="宇部市", max_level=2, mesh_count=3)
                    ],
                    mesh_count=3,
                    level_counts={"2": 3},
                )
            ],
            frame,
        )
        self.assertEqual(len(drafts), 1)
        self.assertEqual(drafts[0].kind, "lightning")
        self.assertEqual(drafts[0].key, "lightning:35")
        self.assertEqual(drafts[0].max_level_name, "雷あり")
        self.assertEqual(drafts[0].valid_time, "2026-12-02T21:20:00.000Z")
        self.assertEqual(drafts[0].time, "2026-12-02T21:20:00.000Z")
        self.assertFalse(drafts[0].forecast)
        self.assertFalse(drafts[0].released)


if __name__ == "__main__":
    unittest.main()

"""雷活動度 (気象庁 雷ナウキャスト) の変換 (Python 版)。

Node 版 aegis-lib-lightning の convert.ts の移植。公開関数・検証
規則・失敗理由の文面は Node 版と一致させ、同一フィクスチャに
対する出力の一致を tests/test_contract.py で固定している
(言語間契約)。

📌 気象庁の高解像度降水ナウキャストと同基盤 (jmatile) で配信
される雷ナウキャスト (要素 thns) を取り込む (判断記録 36)。
対象時刻一覧は targetTimes_N3.json (雷・竜巻系のセット) で、
実況フレーム (basetime == validtime) が10分ごとに並ぶ。タイルは
nowc/{basetime}/none/{validtime}/surf/thns/{z}/{x}/{y}.png。
📌 活動度そのものは数値データとしては配信されず、タイルの色で
符号化されている。色 → 活動度の対応は気象庁の凡例が正で、タイルの
パレットは昇順にその4色ちょうどを持つ (2026-12-03 の実タイルで確認):
- 黄 (250,245,0)   = 活動度1「雷可能性あり」
- 橙 (255,170,0)   = 活動度2「雷あり」
- 赤 (255,40,0)    = 活動度3「やや激しい雷」
- 紫 (200,0,255)   = 活動度4「激しい雷」
📌 解釈健全性 (parse-health) が要: パレットに未知の色が混ざる・
PNG の形式が想定外・対象時刻一覧の形が変わる等は ok=False / 例外で
失敗させ、呼び出し側はその巡回の更新を見送る。
📌 集約: ズーム8 (1ピクセル約0.5km) のタイルを読み、活動ピクセルの
行ランごとに代表点 (ラン中央) の緯度経度を市区町村ポリゴン
(マスターデータ) へ突き合わせて市区町村単位に集め、都道府県単位の
下書き材料にする。ポリゴンは外形リングのみで判定する。

⚠️ JavaScript との表現差 (契約テストで固定している範囲外):
- nowcast_time_to_iso は年 0000 を受け付けない (Python の datetime
  の範囲外。Node 版の Date は受け付ける)。実データでは発生しない
- マスター読み込みの失敗は ValueError で送出する (Node 版は Error)
"""

from __future__ import annotations

import json
import math
import re
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Generic, TypeVar

from .types import LightningDraft, LightningMunicipality

T = TypeVar("T")


@dataclass
class LightningParse(Generic[T]):
    """パース結果 (Node 版の判別共用体 {ok, value} | {ok, reason} 相当)。"""

    ok: bool
    value: T | None = None
    reason: str | None = None


def _fail(reason: str) -> LightningParse:
    return LightningParse(ok=False, reason=reason)


# 🌐 対象時刻一覧 (雷・竜巻系)。N1 は降水専用、N3 が雷 (thns)
# と竜巻 (trns) を含む (2026-12-03 に実物で確認)
LIGHTNING_TARGET_TIMES_URL = "https://www.jma.go.jp/bosai/jmatile/data/nowc/targetTimes_N3.json"
# 🌐 タイルの基底 URL (要素 thns = 雷活動度)
LIGHTNING_TILE_BASE = "https://www.jma.go.jp/bosai/jmatile/data/nowc"
# 🌐 出典ページ (気象庁 雨雲の動き・雷活動度・竜巻発生確度)
LIGHTNING_SOURCE_URL = "https://www.jma.go.jp/bosai/nowc/#elements:thns"
# 🔍 集約に使うズーム (1ピクセル約0.5km)
LIGHTNING_TILE_ZOOM = 8
# 🖼️ タイルの辺のピクセル数 (気象庁タイルの固定値)
LIGHTNING_TILE_SIZE = 256

# ⚡ 活動度の表示名 (気象庁の区分名)。0 は解除イベント用
LIGHTNING_LEVEL_NAMES: dict[int, str] = {
    0: "活動なし",
    1: "雷可能性あり",
    2: "雷あり",
    3: "やや激しい雷",
    4: "激しい雷",
}

# 🎨 色 (RGB の数値キー) → 活動度。気象庁の凡例どおりの4色
# ちょうどを正とし、これ以外の不透明色は形式変更として失敗させる
_LIGHTNING_COLOR_LEVELS: dict[int, int] = {
    (250 << 16) | (245 << 8) | 0: 1,
    (255 << 16) | (170 << 8) | 0: 2,
    (255 << 16) | (40 << 8) | 0: 3,
    (200 << 16) | (0 << 8) | 255: 4,
}


def lightning_tile_coords() -> list[dict[str, int]]:
    """集約対象のタイル範囲 (ズーム8)。

    本州・九州・四国・北海道の主要部 (x 219〜232 × y 99〜114) と、
    南西諸島 (奄美・沖縄、x 215〜221 × y 115〜117)。
    """
    coords: list[dict[str, int]] = []
    for x in range(219, 233):
        for y in range(99, 115):
            coords.append({"x": x, "y": y})
    for x in range(215, 222):
        for y in range(115, 118):
            coords.append({"x": x, "y": y})
    return coords


def lightning_tile_url(base_time: str, valid_time: str, x: int, y: int) -> str:
    """タイル URL を組み立てる。"""
    return (
        f"{LIGHTNING_TILE_BASE}/{base_time}/none/{valid_time}"
        f"/surf/thns/{LIGHTNING_TILE_ZOOM}/{x}/{y}.png"
    )


# ==========================================
# 🕐 対象時刻一覧 (targetTimes_N3.json)
# ==========================================


@dataclass
class LightningFrame:
    """フレーム時刻 (basetime / validtime は UTC の14桁表記)。"""

    base_time: str
    valid_time: str
    base_time_iso: str
    valid_time_iso: str

    def to_dict(self) -> dict:
        return {
            "baseTime": self.base_time,
            "validTime": self.valid_time,
            "baseTimeIso": self.base_time_iso,
            "validTimeIso": self.valid_time_iso,
        }


_TIME14 = re.compile(r"\d{14}")


def nowcast_time_to_iso(t: str) -> str | None:
    """14桁表記 (UTC) を ISO 8601 へ。実在しない日時は None。"""
    if not _TIME14.fullmatch(t):
        return None
    try:
        d = datetime(
            int(t[0:4]),
            int(t[4:6]),
            int(t[6:8]),
            int(t[8:10]),
            int(t[10:12]),
            int(t[12:14]),
            tzinfo=timezone.utc,
        )
    except ValueError:
        return None
    return (
        f"{d.year:04d}-{d.month:02d}-{d.day:02d}T"
        f"{d.hour:02d}:{d.minute:02d}:{d.second:02d}.000Z"
    )


def parse_lightning_target_times(json_text: str) -> LightningParse[LightningFrame]:
    """対象時刻一覧から thns の最新の実況フレーム (basetime ==
    validtime) を選ぶ。予報フレームは取り込まない。形が想定と
    違う・thns の実況が無い場合は解釈健全性の失敗とする。
    """
    try:
        root = json.loads(json_text)
    except (json.JSONDecodeError, ValueError):
        return _fail("対象時刻一覧 (targetTimes_N3) の JSON を解釈できませんでした")
    if not isinstance(root, list) or len(root) == 0:
        return _fail("対象時刻一覧 (targetTimes_N3) が配列ではありません")
    best: LightningFrame | None = None
    for entry in root:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("basetime"), str)
            or not isinstance(entry.get("validtime"), str)
            or not isinstance(entry.get("elements"), list)
        ):
            return _fail("対象時刻一覧の項目に basetime / validtime / elements がありません")
        elements = entry["elements"]
        if not all(isinstance(el, str) for el in elements):
            return _fail("対象時刻一覧の elements に文字列でない要素があります")
        if "thns" not in elements:
            continue
        if entry["basetime"] != entry["validtime"]:
            continue  # 予報フレームは対象外
        base_iso = nowcast_time_to_iso(entry["basetime"])
        valid_iso = nowcast_time_to_iso(entry["validtime"])
        if not base_iso or not valid_iso:
            return _fail(f"対象時刻一覧の時刻が解釈できません: {entry['basetime']}")
        if best is None or entry["validtime"] > best.valid_time:
            best = LightningFrame(
                base_time=entry["basetime"],
                valid_time=entry["validtime"],
                base_time_iso=base_iso,
                valid_time_iso=valid_iso,
            )
    if best is None:
        return _fail("対象時刻一覧に thns の実況フレームがありません")
    return LightningParse(ok=True, value=best)


# ==========================================
# 🖼️ PNG タイルの復号 (色 → 活動度)
# ==========================================
# 📌 標準ライブラリの zlib だけで読む (Node 版は Node 標準の
# zlib)。気象庁の thns タイルの実形式は2通り:
# - 活動のあるタイル: パレット PNG (色深度 1/2/4/8)
# - 活動の無いタイル: RGBA PNG (全ピクセル透明)
# これ以外の形式は形式変更として失敗させる


@dataclass
class DecodedLightningTile:
    """復号済みタイル (levels は行優先で 0 = 活動なし、1〜4 = 活動度)。"""

    x: int
    y: int
    width: int
    height: int
    levels: bytes


@dataclass
class _PngImage:
    width: int
    height: int
    # 🎨 ピクセルごとの RGBA (4バイト/ピクセル)
    rgba: bytes


def _decode_png_rgba(buf: bytes) -> LightningParse[_PngImage]:
    """PNG を RGBA へ復号する (対応形式のみ。失敗は理由文字列)。"""
    signature = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])
    if len(buf) < 8 or buf[:8] != signature:
        return _fail("PNG のシグネチャがありません")
    width = 0
    height = 0
    bit_depth = 0
    color_type = -1
    interlace = 0
    palette: list[tuple[int, int, int]] = []
    trns: bytes | None = None
    idat_parts: list[bytes] = []
    pos = 8
    saw_iend = False
    while pos + 8 <= len(buf):
        length = int.from_bytes(buf[pos : pos + 4], "big")
        ctype = buf[pos + 4 : pos + 8].decode("ascii", errors="replace")
        data_start = pos + 8
        if data_start + length > len(buf):
            return _fail("PNG のチャンク長が不正です")
        data = buf[data_start : data_start + length]
        if ctype == "IHDR":
            if len(data) < 13:
                return _fail("PNG の構成が不完全です (IHDR / IDAT / IEND がそろいません)")
            width = int.from_bytes(data[0:4], "big")
            height = int.from_bytes(data[4:8], "big")
            bit_depth = data[8]
            color_type = data[9]
            interlace = data[12]
        elif ctype == "PLTE":
            palette = []
            i = 0
            while i + 2 < len(data):
                palette.append((data[i], data[i + 1], data[i + 2]))
                i += 3
        elif ctype == "tRNS":
            trns = bytes(data)
        elif ctype == "IDAT":
            idat_parts.append(bytes(data))
        elif ctype == "IEND":
            saw_iend = True
            break
        pos = data_start + length + 4
    if not saw_iend or width == 0 or height == 0 or color_type < 0:
        return _fail("PNG の構成が不完全です (IHDR / IDAT / IEND がそろいません)")
    if interlace != 0:
        return _fail("インターレース PNG は未対応です")
    is_palette = color_type == 3 and bit_depth in (1, 2, 4, 8)
    is_rgba = color_type == 6 and bit_depth == 8
    if not is_palette and not is_rgba:
        return _fail(f"未対応の PNG 形式です (colorType {color_type} / bitDepth {bit_depth})")
    if is_palette and len(palette) == 0:
        return _fail("パレット PNG に PLTE がありません")
    # 🧮 行バイト数とフィルタ復元 (パレットは bpp=1、RGBA は bpp=4)
    bpp = 1 if is_palette else 4
    row_bytes = math.ceil(width * bit_depth / 8) if is_palette else width * 4
    try:
        raw = zlib.decompress(b"".join(idat_parts))
    except zlib.error:
        return _fail("PNG の IDAT を展開できませんでした")
    if len(raw) < height * (1 + row_bytes):
        return _fail("PNG の画素データが不足しています")
    rows: list[bytearray] = []
    prev = bytearray(row_bytes)
    p = 0
    for _y in range(height):
        filt = raw[p]
        p += 1
        line = bytearray(raw[p : p + row_bytes])
        p += row_bytes
        if filt == 1:
            for i in range(bpp, row_bytes):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif filt == 2:
            for i in range(row_bytes):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif filt == 3:
            for i in range(row_bytes):
                a = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif filt == 4:
            for i in range(row_bytes):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                pa = abs(b - c)
                pb = abs(a - c)
                pc = abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 0xFF
        elif filt != 0:
            return _fail(f"未対応の PNG フィルタです ({filt})")
        rows.append(line)
        prev = line
    # 🎨 RGBA へ展開する
    rgba = bytearray(width * height * 4)
    for y in range(height):
        line = rows[y]
        for x in range(width):
            o = (y * width + x) * 4
            if is_rgba:
                rgba[o] = line[x * 4]
                rgba[o + 1] = line[x * 4 + 1]
                rgba[o + 2] = line[x * 4 + 2]
                rgba[o + 3] = line[x * 4 + 3]
            else:
                if bit_depth == 8:
                    idx = line[x]
                else:
                    per_byte = 8 // bit_depth
                    byte = line[x // per_byte]
                    shift = 8 - bit_depth - (x % per_byte) * bit_depth
                    idx = (byte >> shift) & ((1 << bit_depth) - 1)
                if idx >= len(palette):
                    return _fail(f"パレット範囲外の画素があります (index {idx})")
                r, g, b = palette[idx]
                rgba[o] = r
                rgba[o + 1] = g
                rgba[o + 2] = b
                rgba[o + 3] = trns[idx] if (trns is not None and idx < len(trns)) else 255
    return LightningParse(
        ok=True, value=_PngImage(width=width, height=height, rgba=bytes(rgba))
    )


def decode_lightning_tile(buf: bytes, x: int, y: int) -> LightningParse[DecodedLightningTile]:
    """タイル PNG を活動度の格子へ復号する。透明ピクセルは 0、
    既知の4色は活動度、未知の不透明色・部分透明は形式変更と
    して失敗させる。
    """
    png = _decode_png_rgba(buf)
    if not png.ok or png.value is None:
        return LightningParse(ok=False, reason=png.reason)
    width = png.value.width
    height = png.value.height
    rgba = png.value.rgba
    if width != LIGHTNING_TILE_SIZE or height != LIGHTNING_TILE_SIZE:
        return _fail(f"タイルの寸法が想定と違います ({width}x{height})")
    levels = bytearray(width * height)
    for i in range(width * height):
        a = rgba[i * 4 + 3]
        if a == 0:
            continue
        if a != 255:
            return _fail("部分透明のピクセルがあります (想定外のタイル形式です)")
        key = (rgba[i * 4] << 16) | (rgba[i * 4 + 1] << 8) | rgba[i * 4 + 2]
        level = _LIGHTNING_COLOR_LEVELS.get(key)
        if level is None:
            return _fail(
                f"未知の色のピクセルがあります (rgb {rgba[i * 4]},{rgba[i * 4 + 1]},{rgba[i * 4 + 2]})"
            )
        levels[i] = level
    return LightningParse(
        ok=True,
        value=DecodedLightningTile(x=x, y=y, width=width, height=height, levels=bytes(levels)),
    )


# ==========================================
# 🗾 地理索引 (都道府県・市区町村ポリゴン)
# ==========================================


@dataclass
class _GeoRing:
    ring: list
    bbox: tuple[float, float, float, float]


@dataclass
class _PrefShape:
    code: str
    name: str
    rings: list[_GeoRing]
    bbox: tuple[float, float, float, float]


@dataclass
class _MuniShape:
    code: str
    name: str
    pref_code: str
    pref_name: str
    rings: list[_GeoRing]
    bbox: tuple[float, float, float, float]


def _point_in_ring(lon: float, lat: float, ring: list) -> bool:
    """点がリング内にあるか (レイキャスティング。外形のみ)。"""
    inside = False
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[(i + 1) % n][0], ring[(i + 1) % n][1]
        if (y1 > lat) != (y2 > lat):
            xin = x1 + ((lat - y1) * (x2 - x1)) / (y2 - y1)
            if lon < xin:
                inside = not inside
    return inside


def _ring_of(polygon) -> _GeoRing | None:
    if not isinstance(polygon, list) or len(polygon) == 0:
        return None
    outer = polygon[0]
    if not isinstance(outer, list) or len(outer) < 3:
        return None
    min_lon = math.inf
    min_lat = math.inf
    max_lon = -math.inf
    max_lat = -math.inf
    for pt in outer:
        lon, lat = pt[0], pt[1]
        min_lon = min(min_lon, lon)
        min_lat = min(min_lat, lat)
        max_lon = max(max_lon, lon)
        max_lat = max(max_lat, lat)
    return _GeoRing(ring=outer, bbox=(min_lon, min_lat, max_lon, max_lat))


def _in_bbox(
    lon: float, lat: float, bbox: tuple[float, float, float, float], pad: float = 0.02
) -> bool:
    return (
        lon >= bbox[0] - pad
        and lon <= bbox[2] + pad
        and lat >= bbox[1] - pad
        and lat <= bbox[3] + pad
    )


def _js_object_keys(d: dict) -> list[str]:
    """JavaScript の Object.keys と同じ順序でキーを返す。

    📌 Node 版は Object.entries(マスタ) の順に市区町村を走査する
    ため、バケットへの登録順 (= 重なり時の所在判定の優先順) は
    JS のキー順序規則で決まる: 整数様キー (正規形の10進文字列で
    2^32-1 未満) は数値昇順で前に出て、残りは挿入順になる
    (aegis-lib-tide-py の前例と同じ再現)。
    """
    int_keys: list[tuple[int, str]] = []
    other_keys: list[str] = []
    for k in d.keys():
        ks = str(k)
        if ks.isdigit() and str(int(ks)) == ks and int(ks) < 2**32 - 1:
            int_keys.append((int(ks), ks))
        else:
            other_keys.append(ks)
    int_keys.sort(key=lambda t: t[0])
    return [k for _, k in int_keys] + other_keys


@dataclass
class GeoLocation:
    """所在判定の結果 (市区町村まで決まれば市区町村、決まら
    なければ都道府県だけ。どちらでもなければ None = 海上等)。
    """

    pref_code: str
    pref_name: str
    muni_code: str | None
    muni_name: str | None

    def to_dict(self) -> dict:
        return {
            "prefCode": self.pref_code,
            "prefName": self.pref_name,
            "muniCode": self.muni_code,
            "muniName": self.muni_name,
        }


class LightningGeoIndex:
    """マスターデータの境界ポリゴンから作る所在判定の索引。

    市区町村は 0.5 度格子のバケットで候補を絞り、都道府県は
    47件の線形走査で受ける。
    """

    def __init__(self) -> None:
        self._prefs: list[_PrefShape] = []
        self._muni_buckets: dict[str, list[_MuniShape]] = {}

    @classmethod
    def from_data(cls, data: dict) -> "LightningGeoIndex":
        """パース済みマスターデータ (3ファイル分) から索引を作る。
        形が想定と違えば ValueError (呼び出し側が取得失敗として扱う)。
        """
        index = cls()
        # 🗾 都道府県 (GeoJSON features)
        pref_root = data.get("prefectures")
        features = pref_root.get("features") if isinstance(pref_root, dict) else None
        if not isinstance(features, list) or len(features) != 47:
            raise ValueError("都道府県マスター (prefectures) の形が想定と違います")
        pref_code_by_name: dict[str, str] = {}
        for f in features:
            props = f.get("properties") if isinstance(f, dict) else None
            code = props.get("code") if isinstance(props, dict) else None
            name = props.get("name") if isinstance(props, dict) else None
            geom = f.get("geometry") if isinstance(f, dict) else None
            if not isinstance(code, str) or not isinstance(name, str) or geom is None:
                raise ValueError("都道府県マスターの項目に code / name / geometry がありません")
            gtype = geom.get("type") if isinstance(geom, dict) else None
            coords = geom.get("coordinates") if isinstance(geom, dict) else None
            if gtype == "Polygon":
                polys = [coords]
            elif gtype == "MultiPolygon":
                polys = coords
            else:
                polys = None
            if polys is None:
                raise ValueError(f"都道府県マスターの geometry が想定と違います ({name})")
            rings = [r for r in (_ring_of(p) for p in polys) if r is not None]
            if len(rings) == 0:
                raise ValueError(f"都道府県マスターに有効なポリゴンがありません ({name})")
            bbox = (
                min(r.bbox[0] for r in rings),
                min(r.bbox[1] for r in rings),
                max(r.bbox[2] for r in rings),
                max(r.bbox[3] for r in rings),
            )
            index._prefs.append(_PrefShape(code=code, name=name, rings=rings, bbox=bbox))
            pref_code_by_name[name] = code
        # 🗾 市区町村コード → 都道府県コード (municipalities)
        muni_root = data.get("municipalities")
        municipalities = muni_root.get("municipalities") if isinstance(muni_root, dict) else None
        if not isinstance(municipalities, dict):
            raise ValueError("市区町村マスター (municipalities) の形が想定と違います")
        pref_code_of_muni: dict[str, str] = {}
        for code in _js_object_keys(municipalities):
            m = municipalities[code]
            if isinstance(m, dict) and isinstance(m.get("prefCode"), str):
                pref_code_of_muni[code] = m["prefCode"]
        # 🏙️ 市区町村ポリゴン (municipality-polygons)
        poly_root = data.get("municipalityPolygons")
        poly_munis = poly_root.get("municipalities") if isinstance(poly_root, dict) else None
        if not isinstance(poly_munis, dict):
            raise ValueError("市区町村ポリゴンマスター (municipality-polygons) の形が想定と違います")
        muni_count = 0
        for code in _js_object_keys(poly_munis):
            m = poly_munis[code]
            if (
                not isinstance(m, dict)
                or not isinstance(m.get("name"), str)
                or not isinstance(m.get("pref"), str)
                or not isinstance(m.get("polygons"), list)
            ):
                raise ValueError(f"市区町村ポリゴンの項目の形が想定と違います ({code})")
            pref_code = pref_code_of_muni.get(code) or pref_code_by_name.get(m["pref"])
            if not pref_code:
                raise ValueError(f"市区町村の都道府県が決まりません ({code} {m['name']})")
            rings = [r for r in (_ring_of(p) for p in m["polygons"]) if r is not None]
            if len(rings) == 0:
                continue
            bbox = (
                min(r.bbox[0] for r in rings),
                min(r.bbox[1] for r in rings),
                max(r.bbox[2] for r in rings),
                max(r.bbox[3] for r in rings),
            )
            shape = _MuniShape(
                code=code,
                name=m["name"],
                pref_code=pref_code,
                pref_name=m["pref"],
                rings=rings,
                bbox=bbox,
            )
            gx0 = math.floor(bbox[0] / 0.5)
            gx1 = math.floor(bbox[2] / 0.5)
            gy0 = math.floor(bbox[1] / 0.5)
            gy1 = math.floor(bbox[3] / 0.5)
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    key = f"{gx},{gy}"
                    bucket = index._muni_buckets.get(key)
                    if bucket is not None:
                        bucket.append(shape)
                    else:
                        index._muni_buckets[key] = [shape]
            muni_count += 1
        if muni_count == 0:
            raise ValueError("市区町村ポリゴンが1件も読めませんでした")
        return index

    def locate(self, lon: float, lat: float) -> GeoLocation | None:
        """緯度経度の所在を引く (海上・範囲外は None)。"""
        bucket = self._muni_buckets.get(f"{math.floor(lon / 0.5)},{math.floor(lat / 0.5)}", [])
        for m in bucket:
            if not _in_bbox(lon, lat, m.bbox):
                continue
            if any(_point_in_ring(lon, lat, r.ring) for r in m.rings):
                return GeoLocation(
                    pref_code=m.pref_code,
                    pref_name=m.pref_name,
                    muni_code=m.code,
                    muni_name=m.name,
                )
        for p in self._prefs:
            if not _in_bbox(lon, lat, p.bbox):
                continue
            if any(_point_in_ring(lon, lat, r.ring) for r in p.rings):
                return GeoLocation(
                    pref_code=p.code, pref_name=p.name, muni_code=None, muni_name=None
                )
        return None


def load_lightning_geo_index(dir: str | Path | None = None) -> LightningGeoIndex:
    """マスターデータの置き場所から地理索引を読み込む (既定は
    パッケージ同梱の data/master/)。
    """
    base = (
        Path(dir)
        if dir is not None
        else Path(__file__).resolve().parents[2] / "data" / "master"
    )

    def read(file: str):
        return json.loads((base / file).read_text(encoding="utf-8"))

    return LightningGeoIndex.from_data(
        {
            "prefectures": read("prefectures.json"),
            "municipalityPolygons": read("municipality-polygons.json"),
            "municipalities": read("municipalities.json"),
        }
    )


# ==========================================
# 🗾 集約 (タイル群 → 都道府県単位)
# ==========================================


def mesh_code_of(lat: float, lon: float) -> str:
    """三次メッシュ (1km) コードを緯度経度から数える (標準
    地域メッシュの定義式)。
    """
    p = math.floor(lat * 1.5)
    u = math.floor(lon) - 100
    a = lat * 1.5 - p
    q = math.floor(a * 8)
    b = lon - math.floor(lon)
    v = math.floor(b * 8)
    r = math.floor((a * 8 - q) * 10)
    s = math.floor((b * 8 - v) * 10)
    return f"{p:02d}{u:02d}{q}{v}{r}{s}"


def _pixel_lon(x: int, px: float) -> float:
    n = 2**LIGHTNING_TILE_ZOOM
    return ((x + (px + 0.5) / LIGHTNING_TILE_SIZE) / n) * 360 - 180


def _pixel_lat(y: int, py: float) -> float:
    n = 2**LIGHTNING_TILE_ZOOM
    t = math.pi - (2 * math.pi * (y + (py + 0.5) / LIGHTNING_TILE_SIZE)) / n
    return (math.atan(math.sinh(t)) * 180) / math.pi


@dataclass
class LightningPrefectureActivity:
    """都道府県単位の集約結果 (下書きの材料)。"""

    pref_code: str
    pref_name: str
    max_level: int
    municipalities: list[LightningMunicipality] = field(default_factory=list)
    mesh_count: int = 0
    level_counts: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "prefCode": self.pref_code,
            "prefName": self.pref_name,
            "maxLevel": self.max_level,
            "municipalities": [m.to_dict() for m in self.municipalities],
            "meshCount": self.mesh_count,
            "levelCounts": dict(self.level_counts),
        }


@dataclass
class _MuniAcc:
    code: str
    name: str
    max_level: int = 0
    meshes: dict[str, int] = field(default_factory=dict)


@dataclass
class _PrefAcc:
    pref_code: str
    pref_name: str
    max_level: int = 0
    meshes: dict[str, int] = field(default_factory=dict)
    munis: dict[str, _MuniAcc] = field(default_factory=dict)


def aggregate_lightning_tiles(
    tiles: list[DecodedLightningTile], geo: LightningGeoIndex
) -> list[LightningPrefectureActivity]:
    """復号済みタイル群を都道府県単位へ集約する。活動ピクセルの
    行ランごとに代表点 (ラン中央のピクセル中心) で所在を引き、
    メッシュ単位の最大活動度を数える。所在が決まらないラン
    (海上) は数えない。
    """
    prefs: dict[str, _PrefAcc] = {}

    def acc_for(loc: GeoLocation) -> _PrefAcc:
        acc = prefs.get(loc.pref_code)
        if acc is None:
            acc = _PrefAcc(pref_code=loc.pref_code, pref_name=loc.pref_name)
            prefs[loc.pref_code] = acc
        return acc

    for tile in tiles:
        width = tile.width
        height = tile.height
        levels = tile.levels
        for row in range(height):
            base = row * width
            run_start = 0
            current = levels[base]
            for col in range(1, width + 1):
                v = levels[base + col] if col < width else -1
                if v == current:
                    continue
                if current > 0:
                    mid = (run_start + col - 1) / 2
                    lon = _pixel_lon(tile.x, mid)
                    lat = _pixel_lat(tile.y, row)
                    loc = geo.locate(lon, lat)
                    if loc is not None:
                        acc = acc_for(loc)
                        mesh = mesh_code_of(lat, lon)
                        if current > acc.meshes.get(mesh, 0):
                            acc.meshes[mesh] = current
                        if current > acc.max_level:
                            acc.max_level = current
                        if loc.muni_code and loc.muni_name:
                            muni = acc.munis.get(loc.muni_code)
                            if muni is None:
                                muni = _MuniAcc(code=loc.muni_code, name=loc.muni_name)
                                acc.munis[loc.muni_code] = muni
                            if current > muni.meshes.get(mesh, 0):
                                muni.meshes[mesh] = current
                            if current > muni.max_level:
                                muni.max_level = current
                run_start = col
                current = v

    result: list[LightningPrefectureActivity] = []
    for acc in sorted(prefs.values(), key=lambda a: a.pref_code):
        level_counts: dict[str, int] = {}
        for level in acc.meshes.values():
            key = str(level)
            level_counts[key] = level_counts.get(key, 0) + 1
        munis = sorted(acc.munis.values(), key=lambda m: (-m.max_level, m.code))
        result.append(
            LightningPrefectureActivity(
                pref_code=acc.pref_code,
                pref_name=acc.pref_name,
                max_level=acc.max_level,
                municipalities=[
                    LightningMunicipality(
                        code=m.code, name=m.name, max_level=m.max_level, mesh_count=len(m.meshes)
                    )
                    for m in munis
                ],
                mesh_count=len(acc.meshes),
                level_counts=level_counts,
            )
        )
    return result


def to_lightning_drafts(
    activities: list[LightningPrefectureActivity], frame: LightningFrame
) -> list[LightningDraft]:
    """集約結果とフレーム時刻から下書きを作る。"""
    return [
        LightningDraft(
            kind="lightning",
            key=f"lightning:{a.pref_code}",
            pref_code=a.pref_code,
            pref_name=a.pref_name,
            max_level=a.max_level,
            max_level_name=LIGHTNING_LEVEL_NAMES.get(a.max_level, ""),
            municipalities=a.municipalities,
            mesh_count=a.mesh_count,
            level_counts=a.level_counts,
            base_time=frame.base_time_iso,
            valid_time=frame.valid_time_iso,
            forecast=False,
            released=False,
            time=frame.valid_time_iso,
            source_url=LIGHTNING_SOURCE_URL,
        )
        for a in activities
    ]

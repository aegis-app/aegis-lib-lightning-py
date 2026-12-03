"""aegis-lib-lightning (Python 版): 雷活動度 (気象庁 雷ナウキャスト) の取り込みライブラリ。

Node 版 aegis-lib-lightning の Python 移植。公開 API は Node 版の
index.ts (types / convert / source の全公開) と揃え、同一
フィクスチャに対する出力の一致を契約テストで固定している。
"""

from .convert import (
    LIGHTNING_LEVEL_NAMES,
    LIGHTNING_SOURCE_URL,
    LIGHTNING_TARGET_TIMES_URL,
    LIGHTNING_TILE_BASE,
    LIGHTNING_TILE_SIZE,
    LIGHTNING_TILE_ZOOM,
    DecodedLightningTile,
    GeoLocation,
    LightningFrame,
    LightningGeoIndex,
    LightningParse,
    LightningPrefectureActivity,
    aggregate_lightning_tiles,
    decode_lightning_tile,
    lightning_tile_coords,
    lightning_tile_url,
    load_lightning_geo_index,
    mesh_code_of,
    nowcast_time_to_iso,
    parse_lightning_target_times,
    to_lightning_drafts,
)
from .source import (
    LIGHTNING_SCOPE,
    LightningFailure,
    LightningSnapshots,
    LightningSource,
    fetch_lightning_snapshots,
)
from .types import LightningDraft, LightningEvent, LightningLevel, LightningMunicipality

__all__ = [
    "LIGHTNING_LEVEL_NAMES",
    "LIGHTNING_SCOPE",
    "LIGHTNING_SOURCE_URL",
    "LIGHTNING_TARGET_TIMES_URL",
    "LIGHTNING_TILE_BASE",
    "LIGHTNING_TILE_SIZE",
    "LIGHTNING_TILE_ZOOM",
    "DecodedLightningTile",
    "GeoLocation",
    "LightningDraft",
    "LightningEvent",
    "LightningFailure",
    "LightningFrame",
    "LightningGeoIndex",
    "LightningLevel",
    "LightningMunicipality",
    "LightningParse",
    "LightningPrefectureActivity",
    "LightningSnapshots",
    "LightningSource",
    "aggregate_lightning_tiles",
    "decode_lightning_tile",
    "fetch_lightning_snapshots",
    "lightning_tile_coords",
    "lightning_tile_url",
    "load_lightning_geo_index",
    "mesh_code_of",
    "nowcast_time_to_iso",
    "parse_lightning_target_times",
    "to_lightning_drafts",
]

__version__ = "0.1.1"

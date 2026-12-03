"""雷活動度 (気象庁 雷ナウキャスト) のイベント型。

Node 版 aegis-lib-lightning の types の Python 版。

📌 封筒 (A2sEventBase) を含むフィールド名・規則は Node 版と同一に
保ち、`to_dict()` は Node 版のオブジェクトと同じ camelCase の
フィールド名で辞書を返す (言語間契約。tests/test_contract.py で
Node 版の出力と一致することを固定している)。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

# ⚡ 雷の活動度 (気象庁雷ナウキャストの階級)。0 は活動なし
# (解除イベントでのみ使う)
LightningLevel = Literal[0, 1, 2, 3, 4]


@dataclass
class LightningMunicipality:
    """市区町村単位の内訳 (活動がある市区町村だけ)。"""

    # 🗾 市区町村コード (JIS X 0402 の5桁)
    code: str
    # 🗾 市区町村名
    name: str
    # ⚡ その市区町村の最大活動度 (1〜4)
    max_level: int
    # 🔢 活動のある1kmメッシュの数 (メッシュ代表点の所在判定)
    mesh_count: int

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "name": self.name,
            "maxLevel": self.max_level,
            "meshCount": self.mesh_count,
        }


@dataclass
class LightningDraft:
    """雷活動度イベントの下書き (封筒の id / source / sources /
    received_at / updated_at を除いたもの。Node 版 LightningDraft 相当)。
    """

    kind: Literal["lightning"]
    # 🌍 同一視キー ("lightning:<都道府県コード>")
    key: str
    # 📍 都道府県コード (JIS X 0401 の2桁)
    pref_code: str
    # 📍 都道府県名
    pref_name: str
    # ⚡ 県内の最大活動度 (1〜4。解除イベントでは 0)
    max_level: int
    # ⚡ 最大活動度の表示名 (例「雷あり」。解除イベントでは「活動なし」)
    max_level_name: str
    # 🏙️ 活動のある市区町村 (最大活動度の降順・コード順)
    municipalities: list[LightningMunicipality] = field(default_factory=list)
    # 🔢 県内の活動メッシュ総数 (1kmメッシュ、重複なし)
    mesh_count: int = 0
    # 🔢 活動度ごとのメッシュ数 (キー "1"〜"4"。0件の階級は持たない)
    level_counts: dict[str, int] = field(default_factory=dict)
    # 🕐 解析時刻 (ISO 8601。実況フレームでは base_time と一致)
    base_time: str = ""
    # 🕐 対象時刻 (ISO 8601)
    valid_time: str = ""
    # 🔮 予報フレームかどうか (取り込みは実況のみのため常に False)
    forecast: bool = False
    # ⚡ 解除イベント (配信専用で保存されない) かどうか
    released: bool = False
    # 🕐 代表時刻 (= valid_time)
    time: str = ""
    # 🌐 出典 (気象庁 雷活動度) の URL
    source_url: str = ""

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "key": self.key,
            "prefCode": self.pref_code,
            "prefName": self.pref_name,
            "maxLevel": self.max_level,
            "maxLevelName": self.max_level_name,
            "municipalities": [m.to_dict() for m in self.municipalities],
            "meshCount": self.mesh_count,
            "levelCounts": dict(self.level_counts),
            "baseTime": self.base_time,
            "validTime": self.valid_time,
            "forecast": self.forecast,
            "released": self.released,
            "time": self.time,
            "sourceUrl": self.source_url,
        }


@dataclass
class LightningEvent(LightningDraft):
    """雷活動度イベント (封筒つき。Node 版 LightningEvent 相当)。

    封筒フィールド (id / source / sources / received_at /
    updated_at) はハブのストアが割り当てるため、下書き
    (LightningDraft) には含まれない。
    """

    id: str = ""
    source: str = ""
    sources: list[str] = field(default_factory=list)
    received_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict:
        d = super().to_dict()
        d.update(
            {
                "id": self.id,
                "source": self.source,
                "sources": list(self.sources),
                "receivedAt": self.received_at,
                "updatedAt": self.updated_at,
            }
        )
        return d

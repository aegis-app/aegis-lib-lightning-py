# aegis-lib-lightning (Python 版)

雷活動度 (気象庁 雷ナウキャスト) の取り込みライブラリの Python 版。
Node 版 `aegis-lib-lightning` の移植で、外部の開発者が自分の
プログラムへ解析処理を組み込めるよう、両言語で同じ挙動を提供する
(二言語方針は `https://github.com/aegis-app/aegis-lib-core/blob/main/SPLIT-PLAN.md` 参照)。

- 変換 (`convert`): 対象時刻一覧 (targetTimes_N3.json) から thns の
  最新実況フレームを選び、PNG タイルを標準ライブラリの zlib で
  復号して色 → 活動度 (1〜4) へ変換する。パレットの未知色・想定外の
  形式は解釈健全性の失敗として返す。復号したタイル群は市区町村
  ポリゴン (同梱のマスターデータ `data/master/`) へ突き合わせて
  都道府県単位へ集約する
- 巡回 (`source`): `LightningSource.fetch_snapshots()` が都道府県
  単位の下書き (LightningDraft) を返す。スコープは全国1つ
  ("jma-nowcast") で、タイルの取得・復号が1枚でも失敗すれば巡回
  全体を失敗として分離する。同じ実況フレームの再巡回ではタイルを
  取り直さない
- 型 (`types`): `LightningEvent` / `LightningDraft` / `LightningLevel` /
  `LightningMunicipality` (dataclass。属性は snake_case、`to_dict()` が
  Node 版と同一の camelCase 辞書を返す)

依存: `aegis-lib-core` (Python 版。User-Agent)、Python 標準
ライブラリのみ (Python 3.11+)

📌 Node 版との表現差 (契約テストで固定している範囲外):
- `nowcast_time_to_iso` は年 0000 を受け付けない (Python の
  datetime の範囲外。Node 版の Date は受け付ける)。実データでは
  発生しない
- マスター読み込みの失敗は ValueError で送出する (Node 版は Error)

## 使い方 (Python)

```python
from aegis_lib_lightning import LightningSource

snapshots = LightningSource().fetch_snapshots()
for draft in snapshots.drafts:
    print(draft.pref_name, draft.max_level_name, draft.mesh_count)
```

変換だけを使う場合 (取得は自前で行う組み込み):

```python
from aegis_lib_lightning import decode_lightning_tile, parse_lightning_target_times

frame = parse_lightning_target_times(open("targetTimes_N3.json").read())
tile = decode_lightning_tile(open("219-101.png", "rb").read(), 219, 101)
print(frame.value.valid_time_iso, tile.value.levels.count(1))
```

## テスト

```sh
python -m unittest discover -s tests   # 21件 (鏡像16件 + 契約5件)
```

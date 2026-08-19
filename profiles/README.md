# プロファイル

編集スタイルをいくつでも登録できる。分け方は自由。

- **編集者ごと** — 自分 / 外注Aさん / 外注Bさん
- **チャンネルや案件ごと** — 釣りチャンネル / 商品紹介 / セミナー収録
- **フォーマットごと** — 横長本編 / ショート縦型

```
profiles/
├── _template/          新規作成時の雛形(触らない)
├── .active             いま選ばれているプロファイル名
└── <名前>/
    ├── style-metrics.md    見た目の数値
    └── cut-decisions.md    取捨選択の判断基準
```

## 操作

```bash
python3 scripts/profile.py list          一覧と記入状況
python3 scripts/profile.py new 釣り       新規作成
python3 scripts/profile.py use 釣り       これを使う状態にする
python3 scripts/profile.py copy 釣り 渓流  既存を複製して派生を作る
```

Claude Code から `/learn-style` や `/video-edit` を使うときは、
どのプロファイルを使うか聞かれる。

## 公開したくない場合

このディレクトリはgit管理される。自分のスタイルを公開したくないときは
`.gitignore` に以下を追記する。

```
profiles/*
!profiles/_template/
!profiles/README.md
```

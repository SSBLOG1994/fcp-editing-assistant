# 学習用データの置き場

`/learn-style` が読む素材をここに置く。案件ごとに1ディレクトリ。

```
learn/
└── <案件名>/
    ├── project.fcpxml     完成プロジェクト(CapCutなら draft_info.json)
    └── source/            元素材の動画ファイル
```

元素材が大きい場合はコピーせずシンボリックリンクでよい。

```bash
ln -s /path/to/素材.mov learn/<案件名>/source/
```

CapCutのプロジェクトは以下からコピーする。

```bash
cp ~/Movies/CapCut/User\ Data/Projects/com.lveditor.draft/<名前>/draft_info.json learn/<案件名>/
```

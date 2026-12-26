# srt-to-broll

トーク動画の字幕（SRT）を読み、図にすると伝わる発言を見つけて、語りに同期した図解アニメーションにする Claude Code 用のスキルです。Premiere Pro に置ける XML まで作ります。

- 候補は、静止画のドラフトをつけて提案します。動画にするのは、人が採用したものだけです。
- ワイプと字幕の位置を調べ、図を描いてよい範囲を画像で確かめてから描きます。
- 発言に無い数字や因果、比較の片側を補いません。見送った箇所も、理由をつけて示します。
- 元の XML・prproj・素材・SRT は読むだけで、書き換えません。
- 描画と動画の書き出しは手元で行います。字幕の内容は、候補を選ぶために Claude が読みます。

作れる図は、因果・時系列・内訳・対比・手順・波及などです。それぞれの見本が [examples/plan.json](examples/plan.json) にあります（内容は架空）。

## 必要なもの

- Python 3.9 以降（標準ライブラリだけで動きます）
- Node.js 22 以降（追加のパッケージは要りません）
- Google Chrome（Chromium、Microsoft Edge、Brave でも可）
- ffmpeg（ffprobe と、ProRes を書ける `prores_ks` を含むもの）
- Premiere Pro（XML の書き出しと読み込みに使います）
- 日本語のゴシック体（Noto Sans CJK JP、ヒラギノ角ゴなど）

Mac での利用を基本にしています。Chrome が標準の場所に無いときは、環境変数 `ZUKAI_CHROME` に実行ファイルの場所を入れます。

字幕がまだ無いときは、音声の組み立てまでをこのスキルが行い、文字起こしは [jp-srt](https://github.com/analekt/claude-jp-srt-skill) などに任せます。

## インストール

このリポジトリは、フォルダ全体が1つのスキルです。`srt-to-broll` という名前で置きます。

```sh
git clone https://github.com/analekt/claude-srt-to-broll-skill.git ~/.claude/skills/srt-to-broll
```

準備ができているかを確かめます。足りないものがあれば、`next_steps` に入れ方が出ます。

```sh
python3 ~/.claude/skills/srt-to-broll/scripts/zukai.py doctor
```

## 使い方

Premiere Pro でシーケンスを選び、「ファイル > 書き出し > Final Cut Pro XML」で XML を書き出します。その XML と、編集後のシーケンスに時刻が合った SRT の場所を伝えて頼みます。

- 「この動画に図解を入れたい。XML は seq.xml、字幕は talk.srt」
- 「talk.srt から図解の候補を出して」

prproj は XML の近くから自動で探します。マルチカムとワイプの情報は XML に出ないため、prproj から補います。

| 順番 | スキルがすること | 人がすること |
| --- | --- | --- |
| 1 | XML と prproj を調べる | |
| 2 | 描画エリアの案を画像で見せる | 描いてよい範囲を確かめる |
| 3 | 字幕を最後まで読み、候補とドラフトのページを作る | |
| 4 | 返事を待つ | 「採用・直す・不採用」を選び、「結果をコピー」でチャットに貼る |
| 5 | 採用分を語りに同期した動画（ProRes 422）にする | |
| 6 | 図解を置いた XML と、音声つきの確認用動画を作る | Premiere に読み込み、元のシーケンスに貼って保存する |
| 7 | 保存された prproj を読み、予定の時刻にあるかを照合する | ずれがあれば、直すかどうかを決める |

マルチカムのクリップは XML で運べません。マルチカムを使ったシーケンスでは、読み込んだ XML をそのまま本番に使わず、図解のクリップだけを元のシーケンスにコピーします。

## 出力

XML の隣に `図解/` を作ります。

| ファイル | 中身 |
| --- | --- |
| `図解/図解候補.html` | 候補のドラフトと、採否を選ぶページ |
| `図解/<図の名前>.mov` | 採用した図解の動画（ProRes 422、BT.709、背景つき） |
| `図解/確認用.mp4` | 図解に音声をつけてつないだ確認用の動画 |
| `図解/作業/` | 途中の JSON と画像 |
| `<元の名前>_図解追加.xml` | 図解を置いたシーケンス |

## スクリプトを直接使う

素材が無くても、見本からドラフトを描けます。

```sh
node scripts/render.mjs draft examples/plan.json --out /tmp/drafts
```

`/tmp/drafts/sheet1.png` に、6つの見本が並んだ一覧ができます。

**scripts/zukai.py**：素材の読み取りと、Premiere とのやりとり

| コマンド | すること |
| --- | --- |
| `doctor` | 必要な道具がそろっているか確かめる |
| `inspect` | XML と prproj を読み、`project.json` を作る |
| `audio` | 編集後と同じ並びの音声を組み立てる |
| `cues` | 字幕を時刻つきで一覧にする |
| `area` | ワイプと字幕を避けた描画エリアの案を作る |
| `stills` | 候補の時刻のワイプ画像を取り出す |
| `page` | 採否を選ぶ候補ページを作る |
| `place` | 採用した図解を置いた XML を作る |
| `preview` | 音声つきの確認用動画を作る |
| `verify` | 貼った後の位置を予定と照合する |
| `prores` | 可逆圧縮の mkv を ProRes の mov に変える |

**scripts/render.mjs**：Chrome での描画

| コマンド | すること |
| --- | --- |
| `doctor` | Node・Chrome・ffmpeg・書体を確かめる |
| `draft` | 完成形の静止画と一覧を描く |
| `at` | 途中のコマを並べて、動きを確かめる |
| `film` | 採用した図解を動画にする |
| `area` | 描画エリアの案を画像にする |

結果は JSON で出ます（`cues` は文字の一覧）。引数は `python3 scripts/zukai.py <コマンド> --help` と、`scripts/render.mjs` の冒頭で確かめられます。

## フォルダ構成

```text
├── SKILL.md                   Claude が読む手順書
├── scripts/
│   ├── zukai.py               素材の読み取り、音声、XML、照合
│   └── render.mjs             静止画と動画の描画
├── assets/
│   ├── engine.js              plan.json の図を SVG に組み立てて動かす部品
│   └── review.html            候補ページのひな形
├── references/
│   ├── selection.md           どの発言を図にするかの基準
│   ├── figures.md             plan.json の書き方と、時刻のそろえ方
│   ├── premiere.md            XML と prproj の扱い
│   └── environments.md        クラウドのチャットから使うときの分担
└── examples/
    └── plan.json              6つの型の見本
```

候補の選び方を変えたいときは [selection.md](references/selection.md) を、図の書式や色を変えたいときは [figures.md](references/figures.md) を見てください。

## 制限

- prproj の書式は公開されていないため、Premiere の版が変わると読めなくなることがあります。そのときは、画面のスクリーンショットか座標で描画エリアを決められます。
- キーフレームで動くワイプは、最初の位置しか読めません。
- Premiere で保存していない編集は読めません。照合の前に保存してください。
- XML を書き出した後に編集を変えたら、書き出し直しが必要です。古い XML のままだと、図解の時刻がずれます。
- 図解の動画は背景つきで、透過ではありません。ワイプは、図解より上のトラックに載せます。

## ライセンス

[MIT](LICENSE)

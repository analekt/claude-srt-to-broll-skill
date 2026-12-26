# どこで動かすか

## Mac の Claude Code（基本）

すべて Mac の中で完結する。素材が外付けディスクにあっても、そのままのパスで渡す。

## クラウドのチャットから、つないだ Mac のフォルダを扱う

Mac 側のシェル（`device_bash`）には Chrome が無いことが多い。素材は大きくて送れない。そこで分担する。

| 場所 | やること |
|---|---|
| Mac 側のシェル | `inspect` `audio` `stills` `area` `place` `verify` `preview` `prores` |
| クラウド | `RENDER` の全部、`page` |

1. スキルの `scripts/zukai.py` を、つないだフォルダの `図解/作業/` に写して使う。
2. `project.json`、`area/`、`stills/` をクラウドへ送り、ドラフトと候補ページを作る。
3. 採用後は `RENDER film --codec lossless` で描く。画質を落とさず、30秒で数MBになる。できた mkv を `図解/` に送り、Mac 側で `ZUKAI prores 図解` を実行して mov にする。mkv は用が済んだら不要。
4. `place` には、Premiere から見えるパスを `--media-root "/Volumes/…/図解"` で渡す。Mac 側のシェルから見えるパスは、Premiere のものと違う。

つないだフォルダでは、書いた直後のファイルが1秒ほど見えないことがある。続けて読むときに「ありません」と出たら、少し待ってやり直す。

jp-srt の道具（`transcribe_start` など）は Mac の中のパスで動くので、`/Volumes/…` のパスを渡す。

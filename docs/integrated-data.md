# Integrated-dataと音源・ZIP配布

2026-10-29の現行契約。

```text
jp/Local/<versionCode>/<9群・assets>/  本家の原本（版名は数字だけ）
jp/server/                          本家サーバー素材
jp/Integrated-data/<分類>/           最新版の統合実体、直下を更新ごとに置換
jp/Integrated-data/music/            全OGG・CAF等、BGMとSEの両方
overrides/jp/music/                  初回音源と新規音源の再生成可能な正本
overrides/jp/music-sources.json      コピー元repo/commit/path、size/SHA256
generated/jp/datasets/<versionCode>/ キャラ・素材索引とmanifest
metadata/jp/versions/<versionCode>.* 元APK proof / inventory
metadata/jp/integrated.json          最新統合物の全件size/SHA256・採用元
metadata/jp/current.json             検証済み最新版
```

## 生成と上書き

datasetId/buildIdのhashは内容と原APKの識別子としてJSON内に保持する。フォルダ名と版台帳名はversionCodeだけ。storageVersion=2がこの配置を示す。同じversionCodeの再取得・再生成は候補checkout内で作り直し、検証した1コミットで上書きする。Git履歴と元APKのprivate Releaseは保護する。旧commitの読み取りは当時のパスを使う。

Rust generate::selectはLocal、Server、手動補完の採用元を決め、音声にはmusic/<name>の論理パスも作る。scripts/integrated-data.mjsがその索引から実体をコピーし、全件hashを照合してjp/Integrated-data直下を置換する。索引と統合物を別々の版で生成しない。generated、Integrated-data、metadataは手編集しない。

初回はKBC-rakv0-testのOGG 187本と、公開済みAPK内の不足音源をコピーした。正本はOGG 190本・CAF 9本。旧000.ogg等はsnd000.oggへ統一した。同じ名前・形式では最新APK側を優先し、異なる形式は両方残す。BGMだけに限定せずSEも含む。更新時に新しい音声を見つけたらoverrides/jp/musicにも追加し、次のAPKから消えても保持する。変換・再圧縮は行わない。

scripts/platform-client.mjsのdatasetPaths()は旧commitとstorageVersion=2のパスを解決する。openDataset()/readAsset('music/snd000.ogg')は固定commitでsize/SHA256を検証する。sourceKind=musicは保全した音源、localは署名検証済みAPK原本。詳しいコピー元はmusic-sources.json、原APKの出所はproofを参照する。

## アプリからのZIP取得

固定の入口:

- https://github.com/sinsuirakv0/KBC-rakv0-assets/releases/latest/download/manifest.json
- https://github.com/sinsuirakv0/KBC-rakv0-assets/releases/latest/download/music.zip
- 同じ形式でData.zip / Image.zip / ImageData.zip / Number.zip / Unit.zip等

manifest.jsonのheaderにversionCode/versionName/datasetId/buildId、revisionに生成元Git commit、archivesに各ZIPのfileCount/size/SHA256と版固定URLを持つ。ZIP内にはmusic/等の分類フォルダを含む。

アプリはmanifest.jsonを一度取得し、その中の版固定URLで必要なZIPだけを取得する。size/SHA256を確認し、一時領域へ展開してから利用中データを切り替える。複数ZIPを取得するときは同じmanifestを使い、個別にlatestを解決し直さない。

### フォルダ別の差分ZIP

同じReleaseに `Data.zip` などのフルZIPと `delta-Data.zip` などの差分ZIPを置く。前回の公開版から追加されたファイルと、同じパスで内容が変わったファイルについて、ファイル全体を収録する。変更がなければ空の差分ZIPを生成し、manifestの `fileCount` は `0` になる。

`delta-Data.zip` の中のパス例

```text
Data/new-file.csv
Data/subfolder/changed-file.csv
```

ZIPを手元の `Integrated-data/` に展開すると、既存の `Data/` に新規ファイルが追加され、同じパスのファイルが置き換わる。ZIPに版番号や `Integrated-data/` の階層は含めない。削除対象は別途manifestを参照する。

`manifest.json` の `archives` はフルZIP、`delta.archives` は差分ZIP。`delta.base` は比較元のReleaseタグ、Gitコミット、ヘッダーを示す。更新先のbuildIdはmanifest直下の `header.buildId` にある。削除パスは `delta.removedPaths` にまとめる。比較元の公開版がない場合は `delta` が `null` になる。

アプリは取得済みのフォルダのbuildIdが `delta.base.header.buildId` と一致する場合に差分を使える。すべての差分ZIPのsizeとSHA256を検証し、一時領域で該当する `removedPaths` を取り除いてから、フォルダを保持したまま差分ZIPを展開して切り替える。比較元と一致しないフォルダは `archives` のフルZIPで置換する。

## GitHub Actions

### 消失アセットの補完

`overrides/jp/historical/<分類>/<ファイル>` が補完元で、`metadata/jp/historical-sources.json` に署名検証した元APKの版、取得元、packまたはassetのパス、size、SHA-256、公開根拠を記録する。最新版更新時の保全には、直前の検証済み統合物のコミットと採用元パスを記録する。

Rustの `historical::select` は現行採用元に存在しないパスを `indexes/historical.json` に出力する。サーバー素材を含む現行パスが再登場した場合は現行側が優先される。補完元は保管を続ける。`integrated-data.mjs` は両索引から統合実体を作り、`metadata/jp/integrated.json` に `sourceKind: "historical"` と `provenance` を記録する。復元ワークフローでは `build --additions-only` を使い、既存ファイルのハッシュと最新版の識別情報を維持する。

配布マニフェストの `historical.index` は出典を含む `historical-index.json` のURL、サイズ、SHA-256を持つ。`historical.archives` は `historical-Data.zip` 等のフルZIP、`historical.delta` は `delta-historical-Data.zip` 等の差分と削除パスを持つ。ZIPの中のパスは `Data/example.csv` 等の分類付き相対パス。復元した素材を扱う機能でこの索引とZIPを使用する。現行取込が参照する `archives`、`delta`、`indexes/assets.json` には現行データが入る。

### 現行の生成と配布

1. battlecats-apkの通常Publish: 取得・署名・復号・旧フォルダ移行・索引生成・再生成一致・障害境界検証。
2. 同じワークフローでIntegrated-dataの生成、元APK Release保全、候補コミット作成、フル・差分ZIP生成と検証までを行う。ZIPの検証に成功してから候補コミットをpushする。
3. `publish-integrated.yml` はmainへのpushを受け、配布済みbuildIdを確認する。更新時は同じコードでZIPを作り直して公開する。両方のワークフローが `scripts/integrated-zip-ci.sh` を使い、`resolve_integrated_zip_base()` が公開済みmanifestから比較元を決め、`package_integrated_zips()` がその固定コミットの台帳を取得してPythonの生成処理を呼ぶ。大規模な差分でも起動できるように、GitHubのパスフィルターは使わずジョブ内で判定する。
4. `scripts/package-integrated.py` の `verify_files()` が原本を検証し、`build_delta()` が旧版・現行版のパスとsize/SHA256で追加・変更・削除を判定する。`package_folders()` がフル・差分の両方を同じパス規則でZIP化して内容とCRCを検証する。
5. draft Releaseへ全ZIPとmanifestをuploadし、GitHub上のsize/digestも確認。全て揃った後だけReleaseを公開してlatestを切り替える。

同一versionCodeに新しいReleaseを重複作成しない。公開済みなら既存のtag、commit、manifest、全ZIPのsizeとSHA256を検証して再利用する。手動再実行・Botのテストは元の差分比較元を使用して再生成し、既存のZIP・manifestと完全一致した時だけ成功とする。別のbuildIdや実体台帳、異なるファイルは同じ版として公開しない。新版は固定tag `integrated-jp-<versionCode>-1-1` を用い、中断時のdraftは同じcommitで再開する。旧来の重複Releaseは版固定URLや差分参照を保護するため自動削除しない。生成やアップロードに失敗した場合や、実行中にさらに新しいデータが公開された場合は従来のlatestを維持する。

手動再生成はsource側のPublishをforce_download=trueで実行する。ZIPのみの再生成は本repoのPublish Integrated-data ZIP downloadsを手動実行する。別称編集の既存build/publishも同じIntegrated-data生成処理を使う。
実環境での検証結果・障害原因と修正は [2026-10-29検証記録](integrated-data-validation-20261029.md) を参照する。

2026-12-02の初回差分対応公開では、配布済み16.0.0と16.0.3の統合実体54,861ファイルが同一だった。フルZIP 10本と差分0件のmanifestを公開し、フルZIP全10本のSHA256が旧公開版と一致した。別途、15.7.4と比較した追加・変更623件のうち、Unitの22件を現行Git上の実ファイルでZIP化し、全件を照合した。 [公開Action](https://github.com/sinsuirakv0/KBC-rakv0-assets/actions/runs/46708192359)


### Botによる並行配布

Bot起動時は `parallel_pipeline=true` と共通の `update_id` を指定してAPK、ZIP、Webを同時起動する。手動・従来の起動方法は従来の順序を維持する。

- APK: 生成・署名・データ整合性・元APK保管を検証して候補commitを作り、`jp-pipeline-candidate` にreceiptを送る。
- ZIP: 候補commitを固定して取得し、フル・差分を一度だけ生成・検証、`jp-pipeline-zip-verified` を更新する。APKはこのreceiptを受けて候補をmainへ昇格する。
- ZIP: mainが同じ候補commitになったことを確認してからReleaseを公開（同版なら既存Releaseを検証・再利用）。`jp-pipeline-zip-published` でWebへ通知する。
- Web: CLI/依存準備は起動直後に実施。ZIP公開receiptを確認して同一buildIdのみを生成・独立検証する。

receiptは各固定ブランチの `ready.json` に保存する。実行ID・版・buildId・commit・テスト区分を照合し、古い版や同版の別テストで待機を解除しない。mainの上書きやReleaseの重複作成は行わない。候補commitは公開用の検証済みデータだが、ZIP検証を通るまでmainに昇格しない。

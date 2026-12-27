# 本機工具與交付

首次從一張立繪建模時，請先走 [單圖建模](single-image.md)。預設啟動器會自行準備下列 Python 工具的環境，無須手動安裝 SDK、Python 或 See-through。以下指令供獨立盤點、精修及進階檢查使用。

工具只讀來源，寫到新檔案或新目錄。先選目標專案的 QA 目錄，輸出放在匯出包之外。路徑含空格或中文時整段傳參數。以下為 PowerShell 範例，`$skill` 指向這份 SKILL.md 所在資料夾，`$model`、`$old` 分別是本版和前版的 model3.json 完整路徑。`$qa` 是這一輪獨立的檢查目錄，`$delivery` 是尚不存在的交付目錄。路徑可由現有專案解析，不要照抄別的角色。

## 選工具

- 若指定深度學習拆件，參閱 [See-through 本機流程](see-through.md)。`scripts/see_through.py` 使用另行安裝的 Windows 專用環境。PSD 盤點、播放包檢查與離線預覽都可獨立使用。

- Python 3.10+。PSD 盤點使用 `psd-tools` 和 Pillow。播放包檢查使用 Pillow，對比貼圖與渲染另需 NumPy。先使用已有環境。僅需 PSD 盤點時讀 [原畫指南](artwork.md)。
- 離線渲染另需 Node.js 和相容的 Cubism Core for Web。此技能不附 SDK、不下載素材。僅使用已確認可信的本機官方 `live2dcubismcore.min.js`，它會在 Node 內執行。不要把收到的模型包裡任意 JS 當作 SDK，也不要靠 VM 隔離執行未知程式。
- `preview.py` 優先使用顯式 `--core`，其次為已有的 `CUBISM_CORE_JS` 環境變數，最後才用本機選配的 `local-tools.json`。本機檔位於技能根目錄，可存 `python`、`core` 兩個絕對路徑及 `core_sha256`。預設 SDK 變動時停止，確認版本來源再換。下方指令會以 `python` 欄指定的程式執行工具，僅使用自己建立、已核對路徑的設定檔。若工具不存在，先做還能做的靜態檢查。
- 指令中的 `$python` 用可用環境。`-B` 避免寫入快取。每條指令檢查結束碼，失敗時先診斷再換新輸出名重試。不要把殘留的部分輸出當成成功。

```powershell
$scripts = Join-Path $skill 'scripts'
$python = 'python'
$config = Join-Path $skill 'local-tools.json'
if (Test-Path -LiteralPath $config) {
    $localTools = Get-Content -LiteralPath $config -Raw -Encoding utf8 | ConvertFrom-Json
    if ($localTools.python -and (Test-Path -LiteralPath $localTools.python)) { $python = $localTools.python }
}
& $python -B -c 'import PIL'
if ($LASTEXITCODE -ne 0) { throw '請在使用中的 Python 環境安裝 Pillow。' }
New-Item -ItemType Directory -Path $qa -Force | Out-Null
& $python -B "$scripts/runtime.py" $model --report "$qa/files.json"
```

`runtime.py` 掃描本地相對引用、非空檔案、MOC3 檔頭、JSON 可讀性、貼圖解碼、表情名稱與資產 SHA-256。讀取貼圖、顯示資料、表情、物理、Pose、UserData、動作及其聲音引用。記錄不明欄位、大小寫和 alpha 警示。使用標準正斜線的自包含播放包。引用跳出包、外部 URL 或成品缺檔時先整理合法來源。即使檔頭通過，也要實際用 Core 載入。

## 離線看靜止姿勢、動作與表情

```powershell
& $python -B "$scripts/preview.py" $model --out "$qa/rest"
& $python -B "$scripts/preview.py" $model --preset turn --out "$qa/turn"
& $python -B "$scripts/preview.py" $model --preset expressions --out "$qa/faces"
& $python -B "$scripts/preview.py" $model --preset eyes --dark --out "$qa/eyes"
& $python -B "$scripts/preview.py" $model --preset sweep --frames 24 --fps 12 --out "$qa/head-loop"
```

若未設定預設 SDK，為各指令加 `--core $corePath`。只跑需要且有對應參數的組合。

先看 `files.json` 的 `groups`、`expressions` 與警示。EyeBlink 或 LipSync 群組為空可能影響使用該群組的播放器，先確認是否另有程式驅動。同目錄有多個模型描述檔時，依播放器實際載入的入口判斷。若該入口未列出表情，跳過 `--preset expressions`，依 `rest/manifest.json` 內的 ID 和預設值用 `--poses` 測單眼、笑眼、嘴型與情緒。分清自訂姿勢和作者實際定義的表情。

| 模式 | 內容與適用限制 |
| --- | --- |
| `rest` | 預設姿勢。先看 `manifest.json` 內實際參數 ID、範圍、預設值和畫布。`dump.json` 另含網格、UV、遮罩、頂點、繪製順序和本機路徑。只供內部檢查。 |
| `turn`、`sweep` | 依 ParamAngleX/Y 實際範圍做 11 姿勢或橢圓掃描。sweep 另有 GIF，不含物理。角色只綁一軸時改用自訂姿勢。 |
| `eyes` | 單圖睜眼版測試居中和四向視線。已有眼皮開合參數的模型會交叉測試開度與視線。 |
| `eyelids` | [閉眼製作與驗收](closed-eyes.md) 用的 15 個定格。測開度與笑意、近閉切換、半瞇和左右單眼。需要標準 `ParamEyeLOpen`、`ParamEyeROpen`、`ParamEyeLSmile`、`ParamEyeRSmile`，開度預設 1、笑意預設 0，皆能取 0 到 1。特殊模型改用 `--poses`。 |
| `expressions` | 按 FileReferences.Expressions 讀到的名稱，從預設值套單一表情的 Add、Multiply、Overwrite。未綁定 ID 和超界截限逐項記在 warnings。對照 `poses.json` 請求值與 `manifest.json` 實際值。無淡入、眨眼或說話疊加。 |
| `--poses $path` | 取代預設組合。UTF-8 JSON 陣列，每項有唯一名稱與參數，例 `[{"name":"half","params":{"ParamEyeLOpen":0.5,"ParamEyeROpen":0.5}}]`。實際 ID 不合時先改輸入。 |

- 深色總覽用 `--dark`。局部定位可加 `--crop x0,y0,x1,y1 --scale 1 --supersample 2`，座標為模型畫布像素，原點在左上。大圖先降低倍率。只需要頂點資料可加 `--dump-only`。PNG 依編號配對名稱，原始名稱含 Unicode 時看 manifest。
- `dump_pose.cjs` 和 `raster.py` 是預覽內部工具。頂點與參數由 Core 求值，軟體光柵化近似一般混合與遮罩。進階混合、離屏群組、取樣及不同遮罩解析度可能與播放器有差異。沒有模擬時間軸、物理或音訊。檢查所有警示，再依 [動作與驗收](performance.md) 實測。

## 閉眼量測

限已綁定閉眼的模型。單圖預設不建立 `EyeBlink` 群組、眼皮參數或閉眼圖層。保留 `LipSync` 與視線即可，跳過 `eyelids` 和閉眼量測。

先從 `rest/dump.json` 查圖層 ID、定位兩眼。以模型畫布座標設定 `$eyeCrop`，範圍需包含兩眼、眉毛、髮絲與眼下。用同一顆鏡頭核對 [普通閉眼、閉眼笑與單眼](closed-eyes.md)。

```powershell
& $python -B "$scripts/preview.py" $model --preset eyelids --crop $eyeCrop --scale 1 --out "$qa/lids"
if ($LASTEXITCODE -ne 0) { throw '請核對參數、Core 及輸出路徑' }
& $python -B "$scripts/measure_lids.py" "$qa/lids/dump.json" --eye left $leftStrip @leftIDs --eye right $rightStrip @rightIDs --watch $wingID --out "$qa/lid-heights.json"
```

- 總覽每列五格。前兩列分別固定笑意 0 和 1，開度依序為 1、0.5、0.1、0.05、0。末列依序為 0.35 半瞇、開度／笑意 0.5／0.5 與 0.1／0.9、角色 L 和 R 單眼笑。其餘參數採預設。若預設不在正面、開度方向不同或有額外表情切換，改用自訂姿勢，選 `--reference` 指定睜眼姿勢名稱，預設 `open`。
- 需要數值對照時再執行 `measure_lids.py`。每個 `--eye` 後依序給標籤、眼中央的垂直窄窗及該側睜眼與兩種閉眼的主線 ID。上例以畫面左右命名。將 `$leftStrip` 與 `$rightStrip` 設為各眼的 `'x0,y0,x1,y1'` 字串，取約眼寬一成並完整包住線條上下行程。用原畫布座標，勿減去預覽裁切偏移。將 `$leftIDs` 及 `$rightIDs` 設為字串陣列，例如 `@('UpperR','ClosedR','SmileR')`，按實際名稱及圖層取捨。額外觀察眼尾或眼褶時重複 `--watch`，不需要可省略。單眼可只給一個 `--eye`。
- 讀取本機產生的 `dump.json` 時保留該版原貼圖路徑與內容。工具按實際顯隱、遮罩和不透明度單獨渲染主線，取垂直方向的 alpha 加權中心，再取各直欄的中位數。輸出 `y` 和相對基準的 `dy` 均為原畫布像素，正值向下。另列 `layers` 供核對圖層顯隱。裁切碰邊、取樣不足或基準缺失時 `dy` 會是 null。調整取樣區或改用目視。
- `split_columns` 記錄有多段 alpha 大於 0.2 的直欄數，可能是細睫毛或重疊雙線。多段時中心可能落在兩線之間，要回看原圖。非一般混合、無獨立主線或使用離屏群組時以實際播放器畫面複查。統計量不含前景遮擋，不能替代美術判斷。

## 貼圖版與一般版本的差異

```powershell
& $python -B "$scripts/runtime.py" $model --compare $old --texture-only --dump "$qa/rest/dump.json" --report "$qa/texture-diff.json"
```

- 僅修貼圖才用 `--texture-only`。其他版次移掉此選項並審閱預期的變更。檔名可換版，依引用角色和排序比較內容。模型、表情、物理、其他引用檔案內容或去除路徑後的設定改變、圖集張數及尺寸變動會阻擋純貼圖檢查。無差異也會通過，須另外確認預期修正真的出現。
- `rgba_changed` 是解碼 RGBA 不同的像素數，包含全透明區隱藏色。`visible_delta_gt_threshold` 用預乘色與 alpha 逐像素取最大差，預設嚴格大於 2，可用 `--threshold 0` 調整。此指標未計算實際遮擋。
- `--dump` 可省。提供時必須來自本版同雜湊的 moc3。`approximate_uv_hits` 以 UV 三角形估算差異所屬，重疊可重複計數。另檢查 `outside_uv`，可能來自留邊或抗鋸齒。對照新舊同姿勢判斷，不能只核對數字。細節見 [貼圖修復](texture-repairs.md)。
- 模型形狀改動時，先按 ID 比較兩份 dump 的畫布、遮罩、繪製順序、頂點、靜止和端點。用同一組姿勢看前後幀，避免把眼口、臉底或衣縫的非預期位移漏掉。

## 交付

```powershell
& $python -B "$scripts/runtime.py" $model --package $delivery --report "$qa/final.json"
```

在來源樹外建立全新目錄，原樣複製模型描述及其標準引用檔，重讀核對後寫 `asset-checksums.json`。不明引用會阻擋打包。這個包供本機播放驗證，保留原編碼，不含工程、SDK、平台專屬設定或未引用的附檔。另查接收端需要的設定與可用素材，避免漏交或夾帶無關檔案。

Web 需要 WebP、低解析度圖集或快取檔名時，使用該專案的交付流程，在新目錄處理並更新引用。無損版比對解碼後 RGBA，低解析版檢查實際顯示和接縫。確認播放器實際請求的是新模型與成套貼圖。保留可回復版本。交付包檢查和線上部署分開處理。

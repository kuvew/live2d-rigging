# Live2D Rigging v3.1

在 Codex 附上一張立繪，就能製作可在 Cubism Editor 繼續編輯、可匯入播放器的 Live2D 基礎模型。Codex 負責看圖、標記五官、準備工具和檢查成品。你不需要先拆 PSD、填座標或安裝 Python。

**閉眼需另行製作。** 單圖建模保留原畫的睜眼造型，支援移動視線。預設沒有眨眼、單眼閉合、閉眼笑或半瞇。需要這些動作時，請提供角色的眼型參考，依 [閉眼製作與驗收](references/closed-eyes.md) 個別處理。更新技能不會改動既有模型。

A Codex skill for turning one illustration into an editable Live2D project, a runtime bundle and an interactive offline preview. Automatic setup targets Windows x64 with Cubism Editor 5.3. Eyes stay open by default. Blinks and closed-eye expressions require separate rigging. Guides are in Traditional Chinese.

[下載最新版 ZIP](https://github.com/kuvew/live2d-rigging/releases/latest/download/live2d-rigging.zip) · [版本紀錄](https://github.com/kuvew/live2d-rigging/releases) · [單圖建模指南](references/single-image.md)

## 第一次使用

1. 在 **Windows x64** 安裝並啟用 [Live2D Cubism Editor](https://www.live2d.com/cubism/download/editor/)。本版以 5.3 為目標，實測版本為 5.3.05 PRO。使用能讀圖、讀寫本機檔案和執行 PowerShell 的 Codex。
2. 在 Codex 貼上以下安裝指令。若已裝過同名技能，先備份舊版和自己的設定。

   ```text
   請用 $skill-installer 安裝 https://github.com/kuvew/live2d-rigging，SKILL.md 在根目錄，使用 --repo kuvew/live2d-rigging --path . --name live2d-rigging。
   ```

   也可解壓縮上方的 ZIP，把裡面的 `live2d-rigging` 資料夾放進 `$CODEX_HOME/skills/`。預設位置為 `~/.codex/skills/live2d-rigging/SKILL.md`。重新啟動 Codex 讓它載入技能。
3. 附上原圖或給出原圖路徑，再傳這句話。

   > 請用 $live2d-rigging 把這張立繪做成能轉頭、移動視線和說話的 Live2D 模型。請自行安裝缺少的工具，檢查並修正成品，交付編輯工程、播放包和預覽。

第一次需要連網，Codex 可能會請你核准下載或寫入快取。工具備妥後就能重用。**一般建模不需要獨立顯卡、Node.js、Cubism SDK 或額外的 AI 權重。**

## 哪些圖適合

優先使用單人、接近正面、雙眼睜開、嘴巴閉合的半身立繪，臉部要清楚。透明背景 PNG 最方便，也接受純色背景、WebP 和 JPEG。原圖會保留，建模時長邊最多 1800 像素，必要時會縮小以容納單張 2048 像素以內的圖集。

預設綁定涵蓋頭部轉動與傾斜、身體擺動、呼吸、視線、口型和擺動物理。眉毛、髮束與衣物會依原圖可分離的範圍處理。另附待機、點頭和說話 3 段動作。

**16 種睜眼表情**包含平靜、微笑、欣喜、得意、別過視線、警戒、不滿、訝異、淡漠、害羞、思索、好奇、雀躍、低落、乾笑和緊張。表情透過眉形、視線、虹膜大小、嘴型與頭部姿勢呈現。個別角色的特殊瞳紋或裝飾需要獨立素材。

從 v3.0 更新後，新建模型的表情 ID 和眼部參數會改變。若播放器有綁定舊版快捷鍵或自動眨眼，請以新模型的 `model3.json` 更新對應設定。

側臉、遮住五官的手或頭髮、張口露齒、複雜背景可能需要補畫或調整遮罩。單張圖只能提供一個視角，轉頭採用網格變形。大角度側轉、手腳獨立綁定、換裝和精細音素口型需要另外製作。即時臉部追蹤與麥克風輸入由目標播放器提供。

## 會拿到哪些檔案

| 成品 | 用法 |
| --- | --- |
| `Source/*.cmo3`、`*.can3`、`*.psd` | 在 Editor 開啟模型工程與動畫工程，保留分層原稿供精修。 |
| `Runtime/*.model3.json` | 用相容的播放器載入。保持同目錄的 MOC3、貼圖、表情、動作和物理檔案完整。 |
| `*-Runtime.zip` | 只包含模型入口及其引用的檔案，已逐一比對內容。 |
| `Preview.html` | 在支援 WebGL 2 的瀏覽器離線操作視線、口型、表情和時間軸，或匯出透明 PNG。 |
| `QA/poses.png`、`QA/report.json` | 檢查 24 個姿勢（16 個表情與 8 個動作取樣）、參數、網格、播放包雜湊與匯出提示。`neutral.png` 和 `difference.png` 用來比較中立臉和原畫。 |
| `Source/landmarks.json`、`Build/` | Codex 為該張圖製作的位置資料與建模中間檔，方便調整和重建。 |

每次建模都要使用新的輸出目錄。要分享播放包，只需交付 `*-Runtime.zip`。工程、預覽頁和 QA 都含角色資料，分享前請確認範圍。

## 工具如何安裝

[啟動器](scripts/bootstrap.ps1) 先找 Editor 和相容的 64 位元 Python 3.11 至 3.13。缺少 Python 時，它會透過 uv 在專用快取準備 Python 3.12。接著建立虛擬環境，安裝 Pillow、NumPy、psd-tools、attrs 和 OpenCV，並準備 [PSD2Live 4.1.3](https://github.com/tsunehimatoi/psd2live/releases/tag/v4.1.3)、Temurin JDK 25 和 Kotlin 編譯器。

初次下載約 310 至 360 MB，依現有環境而異。來源包括 PyPI、GitHub 和 Maven Central。腳本會驗證指定套件和[匯出工具](scripts/exporter/sources.json)的 SHA-256。預設快取位於 `%LOCALAPPDATA%\live2d-rigging\v3`，不修改系統 PATH。建模與匯出腳本在本機執行，不會將立繪送給套件下載站或第三方拆圖服務。

<details>
<summary>進階選項與自行測試</summary>

日常使用由 Codex 執行。要單獨準備工具或重跑既有工程，可在技能根目錄執行以下 PowerShell 指令。

```powershell
.\scripts\bootstrap.ps1 -Prepare
.\scripts\bootstrap.ps1 -Offline -Image '..\art\avatar.png' -Plan '..\art\v1\Source\landmarks.json' -Out '..\art\v2'
```

- 非標準安裝位置可傳 `-EditorPath` 指向 Editor 主程式或安裝目錄。`-Cache` 可改用自己的工具快取，請放在 Git 專案外。
- `-Offline` 限制啟動器和匯出器只用已準備的快取。首次準備若受網路或寫入限制，請依 Codex 的核准提示處理。
- 有可信的本機 Cubism Core for Web 與 Node.js 時，可用 `CUBISM_CORE_JS` 指向官方 `live2dcubismcore.min.js`，讓 QA 讀取實際 MOC3。它會執行 JavaScript，請勿指定來源不明的檔案。

以下測試從程式產生一張獨立圖樣，會使用準備好的預設快取，無須提供私人立繪。

```powershell
$env:LIVE2D_TEST_CACHE = Join-Path $env:LOCALAPPDATA 'live2d-rigging\v3'
& "$env:LIVE2D_TEST_CACHE\venv\Scripts\python.exe" -B -m unittest discover -s tests -v
```

</details>

## 如何判斷模型可以交付

- **工程**由第三方工具 PSD2Live 產生。Editor 開啟時可能提示工程來自 FREE 版。`AtlasPageNotRecomposed` 表示匯出器未重新合成圖集，腳本會比對輸出貼圖，仍需在 Editor 查看圖集與參數。若要透過官方 Editor 重存或匯出，請另外驗收該版本。
- **預覽**使用製作資料模擬變形。QA 預設也使用製作資料，有設定 Core 時才會檢查 MOC3 的參數與網格。`QA/report.json` 的 `evidence`、`warnings` 和 `export_notices` 會記錄本次實際檢查方式與提醒。
- **播放**請在目標播放器測試動作銜接、物理、追蹤和對嘴。靜態姿勢檢查無法涵蓋這些情況。

## 已有 PSD 或模型

可直接附上現有檔案，請 Codex [盤點圖層](references/artwork.md)、[修改綁定](references/cubism-editor.md)、[處理閉眼](references/closed-eyes.md)、[修補貼圖](references/texture-repairs.md)、[檢查表情](references/expression-review.md) 或 [驗收播放包](references/tools.md)。如指定 [See-through 深度學習拆件](references/see-through.md)，另需相容的 GPU 環境與模型權重。

## 授權

本專案的程式與文件採 [MIT License](LICENSE)。請使用有權製作和分享的立繪。Cubism Editor、SDK、第三方工具、權重與角色素材均未隨技能散布，各自適用其授權條款。

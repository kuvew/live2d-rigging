# Live2D Rigging

A Codex skill for Live2D Cubism artwork preparation, rigging, expression review and offline model checks. The guides are written in Traditional Chinese.

從一張立繪、一份分層 PSD，或一個已匯出的模型開始。這個 skill 會依現有素材協助規劃拆件、調整綁定、找出表情與貼圖問題，並用附帶的工具檢查播放包。

**原生綁定與匯出需要可操作的 Cubism Editor。** 如果手上只有播放包，可以先檢查引用和渲染姿勢。要調整原始變形器與鍵形，請提供可編輯的 `.cmo3` 工程或可供重新製作的原畫。

## 安裝

在 Codex 中輸入以下要求。

```text
請用 $skill-installer 從 kuvew/live2d-rigging 安裝技能。SKILL.md 在 repo 根目錄，請用 --path . --name live2d-rigging。
```

也可以下載 [最新版本](https://github.com/kuvew/live2d-rigging/releases/latest) 的 `live2d-rigging.zip`，將裡面的 `live2d-rigging` 資料夾放入 `$CODEX_HOME/skills/`。預設安裝後應能找到 `~/.codex/skills/live2d-rigging/SKILL.md`。若已裝過同名技能，先備份舊版和本機設定。

## 從手邊的素材開始

在 Codex 附上素材或提供專案路徑，選一個接近你需求的範例。

**只有一張立繪**

> 請用 $live2d-rigging 幫這張立繪做半身模型。角色要能轉頭、眨眼和說話。先列出要拆開的部件與轉頭後會露出的區域，再試做一側眼睛，和原圖對位。

**已有分層 PSD**

> 請用 $live2d-rigging 檢查這份 PSD。找出眨眼、張嘴和甩髮時可能露底的地方，按部件列出需要補畫的範圍，保留原稿。

**已有模型，笑起來不自然**

> 請用 $live2d-rigging 檢查這個播放包。普通眨眼正常，但閉眼笑太高。固定正臉，並排比較睜眼、普通閉眼、笑眼和左右單眼，標出可能共用的問題。先只診斷。

## 依工作準備工具

| 要做的事 | 需要準備 | 參考 |
| --- | --- | --- |
| 規劃拆件、檢查可動範圍 | 角色原畫、預期動作與目標播放器 | [原畫與拆件](references/artwork.md) |
| 盤點 PSD 或比較兩版圖層 | Python 3.10+、Pillow、psd-tools | [圖層檢查](scripts/layers.py) |
| 檢查播放包、建立交付副本 | Python 3.10+、Pillow。比較貼圖另需 NumPy | [播放包工具](references/tools.md) |
| 渲染靜態姿勢、測量眼線高度 | Python 3.10+、Pillow、NumPy、Node.js、可信的 Cubism Core for Web | [閉眼定位](references/closed-eyes.md) · [逐一審查表情](references/expression-review.md) |
| 編輯網格、變形器、物理及匯出模型 | 可操作的 Cubism Editor。操作示例使用 Windows 版 5.3 PRO | [編輯器](references/cubism-editor.md) · [動作與驗收](references/performance.md) |
| 修復髮尾缺口或眼白遮罩 | 原畫、圖集與能重現問題的姿勢 | [貼圖修復](references/texture-repairs.md) |
| 自動粗拆單張立繪，選用 | Windows、相容的 See-through v0.0.2 環境、GPU 與本機權重。也可手動拆件 | [See-through](references/see-through.md) |

### 直接執行離線工具

在技能根目錄使用 Python 虛擬環境。將範例中的檔案路徑換成自己的素材，各行可依需求單獨執行。

```sh
python -m pip install Pillow numpy psd-tools
python -B scripts/layers.py "art/character.psd"
python -B scripts/runtime.py "runtime/character.model3.json"
python -B scripts/preview.py "runtime/character.model3.json" --core "sdk/live2dcubismcore.min.js" --preset expressions --out "qa/faces"
```

表情預覽需要模型入口列出 `Expressions`。未定義表情時，先使用 `--preset rest`，再依 [工具指南](references/tools.md) 自訂姿勢。輸出請使用播放包以外的新目錄。靜態預覽能協助查看形狀與遮罩，物理、語音和表情切換仍需在目標播放器中驗收。

## 素材與授權

本專案的程式與文件採用 [MIT License](LICENSE)。請自行準備有權使用的角色素材、Cubism Editor、SDK 或模型權重，這些項目均未隨附。只從可信來源指定 Core JS，預覽工具會在 Node.js 中執行它。

分享檢查結果前，請先查看是否含有本機路徑或模型資料。特別留意 `local-tools.json`、`dump.json`、原稿和預覽輸出。

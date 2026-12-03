---
name: pyjianyingdraft
description: 用 GuanYixuan 的 pyJianYingDraft 建立、檢查和更新 Windows 剪映專業版的可編輯草稿，適用於訪談、素材與原聲剪點、原生文字以及剪映模板交付。
---

# 剪映可編輯草稿工作流

這份 Skill 提供剪輯草稿的製作與查驗流程。Python 函式庫由 GuanYixuan 維護，可在專案環境安裝。先核對剪映版本和所需功能，再選擇對應版本的接口文件。 [上游專案](https://github.com/GuanYixuan/pyJianYingDraft) · [0.3.1 版](https://pypi.org/project/pyjianyingdraft/0.3.1/)

## 檢查 Python 環境

在專案自己的 Python 虛擬環境執行下列命令。第一行以本流程使用過的 0.3.1 為例。已有專案時沿用其相依版本，檢查 `draft.__file__` 是否指向預期的安裝來源。

```powershell
python -m pip install pyJianYingDraft==0.3.1
python -c "import pyJianYingDraft as draft; print(draft.__file__)"
```

## 草稿製作與驗收

1. 到剪映「全域設定」核對草稿位置，記錄來源專案、素材實際路徑、畫布、幀率和保留的原聲。需保留回退版本時用新草稿名或版本號。已有使用者精修就從其最新保存的時間線開始。
2. 新建草稿時用 `DraftFolder.create_draft` 與 `ScriptFile` 的影片、音訊與文字接口。擇定時間基準，連續剪點共用時間邊界以避免整數微秒舍入產生間隙或重疊。文字、字幕與素材均可使用原生圖層，便於回到剪映修改。
3. 延續精修時核對原聲、軌道疊放、關鍵幀及去背結果。需要套用模板時先查閱現有版本的模板支援。若依賴的草稿格式無法讀取，可使用剪映本身的複製或子草稿功能，再確認匯入後的原生時間線與圖層。
4. 保存後核對草稿總長度、素材連結、軌道及受影響的片段。可打開剪映時，在編輯器抽查重點片段的同步、素材可讀性與文字可編輯性。需要交付影片時再依當前剪映版本執行匯出。

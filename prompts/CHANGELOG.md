# Prompt 版本紀錄
系統以所有 prompt 檔案內容計算 SHA-256 前 12 碼作為 promptVersion，每次 AI 回覆與執行紀錄都會記錄。修改任一檔案、重新部署後版本就會改變。

- 2026-12-04 v3.0：建立 base／orchestrator 與 10 個專業模組；工具定義移到 prompts/tools.json。
- 2026-12-04 v3.1：selectProducts 新增 mode（add/replace）與 heldInTrust（避免信託與基金重複計算），purpose 改為列舉；商品媒合模組補充長照險缺貨的處理方式。

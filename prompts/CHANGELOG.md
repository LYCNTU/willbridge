# Prompt 版本紀錄
系統以所有 prompt 檔案內容計算 SHA-256 前 12 碼作為 promptVersion，每次 AI 回覆與執行紀錄都會記錄。修改任一檔案、重新部署後版本就會改變。

- 2026-12-04 v3.0：建立 base／orchestrator 與 10 個專業模組；工具定義移到 prompts/tools.json。
- 2026-12-04 v3.1：selectProducts 新增 mode（add/replace）與 heldInTrust（避免信託與基金重複計算），purpose 改為列舉；商品媒合模組補充長照險缺貨的處理方式。
- 2026-12-04 v6.0：base.md 新增身分（多模態建檔＋臺灣總經）、經濟資料只能來自工具並區分 actual／forecast／assumption／unverified、Safety 段落；新增 health-document-vision（影像辨識，recordHealthDocument）、intake（自然語言補充，recordIntake）、macroeconomic-analysis、replanning 模組；tools.json 新增 13 個工具（共 40）；orchestrator 加入缺漏檢查、趨勢、總經與壓力測試步驟。
- 2026-12-04 v6.1：線上實測發現模型不支援強制 toolChoice → /api/assist 改 auto＋明確指示＋重試一次；分頁辨識告知總頁數；影像模組說明血壓會由系統拆分、功能評估寫入 functional。
- 2026-12-04 v6.2：新增 health-document-semantic 模組（/api/assist task=health_semantic，recordHealthSemantics）：文字型 PDF 的病史、家族史、用藥、ICOPE、ADL／IADL、跌倒、影像、追蹤建議與歷年數據；每筆附頁碼與原文，前端回查原文後才採用。health-document-parser 補充家族史、認知篩檢與歷年數據的使用限制。

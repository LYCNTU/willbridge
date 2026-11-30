"""2026 年（民國 115 年）遺產稅、贈與稅參數與法規對照。

財政部公告：115 年發生之繼承或贈與案件，因 CPI 累計漲幅未達 10%，
各項金額維持與 114 年相同。提交前請再以財政部公告核對一次。
金額單位：新臺幣元。
"""

ESTATE_TAX_EXEMPTION = 13_330_000          # 遺產稅免稅額
SPOUSE_DEDUCTION = 5_530_000               # 配偶扣除額
LINEAL_DESCENDANT_DEDUCTION = 560_000      # 直系血親卑親屬扣除額（每人）
PARENT_DEDUCTION = 1_380_000               # 父母扣除額（每人）
FUNERAL_DEDUCTION = 1_380_000              # 喪葬費扣除額
DISABILITY_DEDUCTION = 6_930_000           # 重度以上身心障礙特別扣除額（每人）

# 遺產稅累進級距：(級距上限, 稅率)，None 代表以上
ESTATE_TAX_BRACKETS = [
    (56_210_000, 0.10),
    (112_420_000, 0.15),
    (None, 0.20),
]

GIFT_TAX_ANNUAL_EXEMPTION = 2_440_000      # 贈與稅每年免稅額（每位贈與人）

# 遺產及贈與稅法第 15 條：死亡前 2 年內贈與配偶、各順序繼承人及其配偶，視為遺產
DEEMED_ESTATE_LOOKBACK_YEARS = 2

# 遺產稅申報期限：死亡之日起 6 個月內（遺產及贈與稅法第 23 條）
ESTATE_TAX_FILING_MONTHS = 6

# 輔助／監護宣告實務上常需 3–6 個月以上（依新聞與協會說明，非法定期限）
GUARDIANSHIP_MONTHS_RANGE = (3, 6)

# 民法第 1101 條第 3 項但書：監護人得以受監護人財產購買之標的
GUARDIAN_PERMITTED_INVESTMENTS = {
    "government_bond", "treasury_bill", "cbc_savings_bond",
    "financial_debenture", "ncd", "bankers_acceptance", "guaranteed_cp",
}

LEGAL_REFS = {
    "civil_1101": "民法第 1101 條（第 1113 條準用於成年監護）",
    "civil_1099": "民法第 1099 條、第 1099 條之 1（監護開始時開具財產清冊）",
    "estate_15": "遺產及贈與稅法第 15 條（死亡前 2 年內贈與視為遺產）",
    "insurance_8": "財政部 109 年 7 月 1 日 死亡人壽保險金依實質課稅原則核課遺產稅案例及參考特徵（八大態樣）",
    "trust": "信託契約約定（委託人清醒時簽訂）",
    "voluntary_guardian": "民法意定監護（2019 年施行）",
}

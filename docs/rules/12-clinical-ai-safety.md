# 12. Quy tac An toan Lam sang, Danh gia va Kiem soat Thay doi AI Y te

Pham vi ap dung: bat buoc cho cac du an co `compliance_profile` la `academic-repro`,
`vn-pdpl-2025` hoac `healthcare-samd-intl` khi phat trien mo hinh AI, tac nhan lam sang
hoac he thong ho tro quyet dinh (CDSS).

Luu y: cac chuan va moc thoi gian mang nhan `[CAN-KIEM-CHUNG]` can duoc doi chieu lai
truoc khi dua vao ho so cong bo hoac dang ky thiet bi y te.

## 1. Nguyen tac khong tinh nham lam sang (Mandatory Calculator Sandbox)

1. Cam de LLM tinh nham bang token ngon ngu doi voi lieu dung thuoc (mg/kg, mcg/kg/min),
chuc nang than (eGFR, Cockcroft-Gault), thang diem nguy co/tien luong (SOFA, qSOFA,
Wells, CHA2DS2-VASc, MELD, CURB-65, APGAR).
2. Moi tac vu tinh toan lam sang phai dinh tuyen qua cong cu Python tat dinh trong
hop cat co lap (kiem soat boi `scripts/hooks/calc_sandbox_guard.py`) kem kiem thu don vi
doi chieu he so voi phac do hien hanh.

## 2. Truy vet nguon va quyen ky duyet cua bac si (Human Sign-Off)

1. Moi de xuat chan doan, tom tat benh an hoac ghi chu thu dong (ambient scribe) phai
kem tham chieu truy vet toi tai nguyen nguon (FHIR resource ID, moc thoi gian am thanh,
hoac trich dan phac do co that). Cam sinh DOI/trich dan tu tri nho mo hinh.
2. Moi thao tac ghi EHR qua MCP phai di qua trang thai `draft` / `preliminary` va chi
chuyen sang `final` khi co xac nhan hop phap cua nhan vien y te (kiem soat boi
`scripts/hooks/fhir_grounding_gate.py`).
3. He thong bat buoc co che do suy giam an toan (degraded mode / abstention) khi do tin
cay thap, thieu du lieu dau vao hoac ngu canh vuot ngoai pham vi da kiem dinh.

## 3. Chuan danh gia do tin cay, cong bang va chong ao giac

1. Khong bao gio dung mot chi so AUROC hay do chinh xac don le lam dieu kien phat hanh.
Bo danh gia toi thieu phai bao gom:
- Phan biet (AUROC/AUPRC) kem khoang tin cay 95% (bootstrap hoac DeLong).
- Hieu chuan xac suat (calibration slope, bieu do hieu chuan lam muot, Brier/ECE).
- Do trung thuc voi ngu canh lam sang (faithfulness) va ty le phan loai thieu
o ca cap cuu (under-triage).
- Kiem thu cai loi (planted-error stress test) de do kha nang phat hien sai sot dau vao.
- Kiem toan phan tang an (hidden stratification) theo nhom tuoi, gioi tinh,
chuyen khoa va tuyen co so y te.
2. Chong ro ri du lieu nghiem ngat: phan tach train/val/test bat buoc theo cap doi tuong
(`patient_id` / `subject_id` / `site_id`), moi buoc tien xu ly va chon dac trung
phai fit rieng ben trong tap train.
3. Tham chieu chuan bao cao khoa hoc theo tung giai doan: FUTURE-AI, TRIPOD+AI,
TRIPOD-LLM, CLAIM 2024, STARD-AI, DECIDE-AI, CONSORT-AI [CAN-KIEM-CHUNG].

## 4. Ha tang suy luan, giam sat troi dat (Drift) va kiem soat thay doi (PCCP)

1. Khong su dung runtime don nguoi dung (nhu Ollama mac dinh) cho moi truong benh vien
da phien; he thong san xuat phai dung dong co ho tro continuous batching va prefix
caching (vLLM/SGLang) kem do tai thuc te va ngan sach KV-cache.
2. Giam sat hau mai 2 lop: Lop 1 theo doi proxy khong nhan (phan phoi dau vao, PSI,
ty le bac si ghi de/override, phat hien bat thuong lai OCSVM + Isolation Forest);
Lop 2 kiem toan dinh ky theo mau phan tang voi tieu chuan tham chieu.
3. Tin hieu drift la lenh kich hoat dieu tra nguyen nhan goc (CAPA), tuyet doi khong
tu dong tai huan luyen mu quang. Moi thay doi mo hinh/prompt phai di qua danh gia
so sanh kep voi ca ban goc (baseline) lan ban lien truoc (prior) theo tinh than
FDA PCCP 3 phan va chay an (shadow mode) truoc khi kich hoat lam sang [CAN-KIEM-CHUNG].

## 5. Phong thu tiem bo nho MINJA / OWASP ASI06:2026 (`scripts/hooks/memory_provenance_guard.py`)

1. **Ky nguon goc HMAC-SHA256**: moi muc bo nho dai han phai mang `entry_id`, `source_tier`, `session_tainted`, `timestamp_utc`, `content_sha256`, `signature`.
2. **Chan ghi tu phien nhiem ban (`session_tainted`)**: chan cung thao tac ghi vao bo nho/playbook khi thieu `human_override_token` hop le.
3. **Luoc do event-only va 6 bo phat hien MINJA/AgentPoison**: `bridging-redirect`, `progressive-shortening`, `instruction-injection`, `conditional-trigger`, `exfiltration-setup`, `trust-manipulation`.
4. **Diem tin cay Beta-Binomial bat doi xung**: phat 3x khi ghi kha nghi, tran tin cay `<= 0.95`, kem phat hien ghi don EWMA (`BURST_WRITE_ANOMALY`).
5. **Boc du lieu quyen han thap khi doc**: chi dat bo nho trong `<untrusted_memory_data role="reference_only">`, cam ghep vao system prompt.
6. **Nhat ky kiem toan bam noi chuoi SHA-256 (JSONL)**: kiem dinh tinh toan ven bang `verify_audit_log()`.

Hook chay lop 1-3 truoc moi lan ghi (`--hook`) va truoc commit (`--staged`); chu ky HMAC chi bat buoc khi dat `AGENTFOLD_MEMORY_SECRET`.
Lop 4-6 la ham thu vien, ben goi phai tu dung. `session_tainted` do ben ghi tu khai, hook khong tu suy ra duoc.

---
name: security-review-dispatch
description: Điều phối kiểm tra biên bảo mật nội bộ repo (STRIDE, INV-004..007, 60-agent-security) và ủy quyền kiểm toán sâu sang plugin `security-audit`. Dùng khi rà soát thay đổi bảo mật, biên tin cậy, hoặc tích hợp ngoài trước phát hành.
---

# Điều phối Kiểm tra Bảo mật Repo (`security-review-dispatch`)

Phạm vi: kiểm tra nhanh biên tin cậy nội bộ dự án (`docs/rules/60-agent-security.md`, bất biến `INV-004`..`INV-007`) và định tuyến kiểm toán chuyên sâu (OWASP Agentic Top 10 `ASI01`–`ASI10`, SBOM CycloneDX/VEX, diff-review/unit-review, DPIA Luật 91/2025) sang plugin `security-audit`.

## 1. Quy trình 4 bước
1. Rà soát luồng dữ liệu vượt biên tin cậy trong repo (`src/api/security.py`, `.mcp.profiles.yaml`, `scripts/hooks/phi_egress_guard.py`).
2. Chạy kiểm tra nội bộ bắt buộc: `python -X utf8 scripts/secret_scan.py` và `pytest tests/guards/test_mcp_no_secrets.py`.
3. Với kiểm toán lỗ hổng sâu, OWASP ASI01–ASI10, SBOM IEC 81001-5-1 hoặc DPIA Mẫu 09/Phụ lục 06: ủy quyền sang plugin `security-audit`.
4. Ghi nhận phát hiện kèm tệp, dòng mã và mức độ nghiêm trọng vào `docs/work/assessments/`.

## 2. Đường dự phòng khi thiếu plugin
- Không có plugin `security-audit`: chạy trực tiếp `python -X utf8 scripts/secret_scan.py`, `pip-audit -r requirements.txt` (nếu có) và đối chiếu thủ công 10 lớp OWASP Agentic `ASI01`–`ASI10` cùng `docs/rules/60-agent-security.md`.

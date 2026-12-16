---
name: ambient-voice-to-fhir
description: Thiết kế và kiểm định đường ống ghi bệnh án giọng nói Ambient Voice-to-FHIR theo kiến trúc đảo ngược Auris (ASR + pyannote 3.x -> FHIR R4 có ràng buộc JSON-Schema -> SOAP + edit-delta). Dùng khi xây trợ lý ghi chép lâm sàng tự động.
---

# Ambient Voice-to-FHIR (Kiến trúc Đảo ngược Auris)

## 1. Kiến trúc đảo ngược bắt buộc (chống lệch SOAP <-> FHIR)
Thay vì sinh ghi chú SOAP tự do rồi trích xuất lại FHIR (dễ ảo giác thăm khám chưa làm, sai bên giải phẫu laterality và gán nhầm người nói), thực hiện 4 bước có kiểm chứng:
1. **ASR y khoa + Diarization tại chỗ:** chạy ASR y khoa nội bộ kết hợp `pyannote 3.x` (hàm mất mát powerset xử lý chồng lời bác sĩ/bệnh nhân); cấm gửi âm thanh chứa PHI ra API ngoài lãnh thổ (Luật 91/2025).
2. **Giải mã có ràng buộc ngữ pháp JSON-Schema trực tiếp ra FHIR R4:** sinh `Encounter`, `Condition`, `Observation`, `MedicationRequest`, `CarePlan` tuân thủ VN Core FHIR IG v0.10.0 và xác thực bằng `packs/healthcare-interop/skills/vn-core-fhir-conformance/scripts/validate_vncore_ci.py`.
3. **Suy dẫn ghi chú SOAP từ tài nguyên FHIR đã xác thực:** mọi phát biểu trong SOAP phải trỏ ngược được về resource ID trong FHIR Bundle; đánh dấu cảnh báo nếu phát hiện sai khác bên giải phẫu (left/right) hoặc chưa xác nhận tiền sử.
4. **Theo dõi biên độ chỉnh sửa của bác sĩ (`clinician edit-delta`):** ghi nhật ký chỉnh sửa đã khử PHI theo từng chuyên khoa để đẩy vào `hwngkm-skill-os/scripts/otel_telemetry_bridge.py` giám sát chất lượng hậu mãi.

## 2. Bảng phục hồi lỗi
| Lỗi gặp phải | Hành động phục hồi cụ thể |
| :--- | :--- |
| FHIR Bundle trượt `validate_vncore_ci.py` | Giữ trạng thái `draft`, yêu cầu bác sĩ xác nhận thủ công, không tự động ghi vào EHR |
| Chồng lời nặng (tỷ lệ không rõ người nói > 15%) | Gắn cờ `speaker_ambiguous`, buộc tách đoạn và xác nhận người phát ngôn trước khi sinh `MedicationRequest` |

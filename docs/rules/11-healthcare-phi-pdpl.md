# 11. Quy tac Bao ve Du lieu Y te, PHI va Chuyen Du lieu Xuyen Bien gioi

Pham vi ap dung: bat buoc khi `docs/design/project-profile.yaml` dat
`compliance_profile` la `vn-pdpl-2025` hoac `healthcare-samd-intl`.
Khi `compliance_profile` la `none`, chi ap dung lop chong ro ri PHI co ban trong git/CI.

Luu y: moi so hieu van ban phap luat va chuan ky thuat mang nhan `[CAN-KIEM-CHUNG]`
phai duoc doi chieu nguyen van truoc khi su dung trong ho so phap ly chinh thuc.

## 1. Phan loai du lieu nhay cam va nguyen tac Zero-PHI Egress

1. Thong tin suc khoe, ho so benh an, ket qua can lam sang, anh y khoa va sinh trac hoc
la du lieu ca nhan nhay cam theo Luat Bao ve du lieu ca nhan 91/2025/QH15 (ban hanh 26/06/2025, hieu luc 01/01/2026) va
Nghi dinh 356/2025/ND-CP (ban hanh 31/12/2025, hieu luc 01/01/2026).
2. Tuyet doi khong luu du lieu benh nhan that (CCCD 12 so, ma the BHYT 10/15 ky tu,
so dien thoai, dia chi chi tiet, MRN, tep DICOM/NIfTI chua khu nhan dang) trong
kho ma nguon, log, ticket, hay tap tin mau kiem thu.
3. Khong gui du lieu y te chua khu nhan dang ra API mo hinh AI dat ngoai lanh tho
Viet Nam (hanh vi chuyen du lieu ca nhan xuyen bien gioi theo Dieu 20
Luat 91/2025/QH15 [CAN-KIEM-CHUNG]). Bat buoc dinh tuyen qua cum suy luan noi bo
(vLLM/SGLang) hoac ha tang trong nuoc co co so phap ly va DPIA hop le.
4. Du lieu chi duoc xem la da khu nhan dang khi khong con kha nang xac dinh mot
ca nhan cu the (Khoan 1 Dieu 2 Luat 91/2025/QH15 [CAN-KIEM-CHUNG]).

## 2. Khu nhan dang kep cho hinh anh y khoa (DICOM / NIfTI)

1. Xoa/thay the header khong du de bao dam an toan PHI. Moi quy trinh chuan bi
anh cho nghien cuu hoac AI phai ap dung 2 nhanh theo DICOM PS3.15 Annex E
[CAN-KIEM-CHUNG]:
- Nhanh header: ap dung Basic Application Level Confidentiality Profile, thay
Study/Series/SOP UID nhat quan de giu lien ket ca chup, dich ngay theo do lech
co dinh tung benh nhan, xoa cac the rieng tu (private tags) ngoai danh sach trang,
ghi `(0012,0064)` va dat `(0012,0062) Patient Identity Removed = YES`.
- Nhanh pixel: quet chu dot tren anh (burned-in PHI, dac biet tren sieu am va
anh chup man hinh) bang OCR + phan loai ngu nghia de chi boi den dinh danh ma
giu nguyen chi so do dac lam sang; sua truc tiep gia tri pixel goc (khong dung
overlay) va dat `(0028,0301) Burned In Annotation = NO`.
2. Kiem chung duong ong khu nhan dang tren bo mau co cay dinh danh gia lap
(seeded PHI corpus) truoc khi xuat du lieu ra khoi vung benh vien.

## 3. Phan tang may chu MCP va kiem toan truy cap

1. Moi may chu MCP khai bao trong `.mcp.json` phai duoc phan loai trong
`.mcp.profiles.yaml` thanh `local-phi-safe` hoac `public-research-only`.
2. Duoi ho so `vn-pdpl-2025`, cam may chu chua phan loai; may chu `local-phi-safe`
chi duoc phep tro toi `localhost`, `127.0.0.1`, `::1`, `*.internal` hoac `*.local`.
3. Duoi ho so `healthcare-samd-intl`, chi cho phep may chu `local-phi-safe`.
4. Moi thao tac doc/ghi du lieu lam sang phai ghi nhat ky kiem toan bat bien
(append-only) theo dinh huong IHE BALP/ATNA [CAN-KIEM-CHUNG] va dap ung yeu cau
xac nhan dien tu/sinh trac hoc theo Dieu 3 Thong tu 13/2025/TT-BYT [CAN-KIEM-CHUNG].

## 4. Thuc thi 3 tang (Khong phu thuoc duy nhat vao hook)

- Tang 1 (Canh bao som, fail-open): `scripts/hooks/phi_egress_guard.py --hook`.
- Tang 2 (Chan truoc commit): `scripts/githooks/pre-commit` goi `--staged`.
- Tang 3 (Chot chan cung CI): `tests/guards/healthcare/test_phi_egress.py` va
`tests/guards/healthcare/test_mcp_profiles.py`.

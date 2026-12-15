# Gắn `agentfold` vào dự án có sẵn (Brownfield Adoption)

Hướng dẫn ngắn để đưa 5 lớp điều phối của `agentfold` vào một repository đã có sẵn `src/` hoặc `web/` mà không ghi đè mã nguồn hiện hữu.

## 1. Các thành phần cần chép sang repo đích

- Luật chung: `AGENTS.md` và các adapter trỏ về nó (`CLAUDE.md`, `GEMINI.md`, `.cursor/`, `.agents/`).
- Điều phối công việc: `docs/work/` (thư mục `tickets/`, `handoffs/`, `bugs/`), `coordination/policy.yaml`, `coordination/team.yaml`, `tools/agentctl/`.
- Ràng buộc và lưới canh: `contracts/boundaries.yaml`, `docs/design/invariants.yaml`, `tests/guards/`, `scripts/ci_local.py`, `.github/workflows/scope-guard.yml`.

## 2. Trình tự gắn vào dự án có sẵn

1. Tạo nhánh riêng trên repo đích (`git checkout -b chore/adopt-agentfold`).
2. Chép các thư mục điều phối ở Mục 1 vào repo đích; giữ nguyên `src/`, `web/`, `alembic/` hiện tại của bạn.
3. Cập nhật `contracts/boundaries.yaml` và `docs/design/invariants.yaml` theo cấu trúc thư mục thật của dự án.
4. Điền `github_handles` thật trong `docs/design/team-profile.yaml` rồi chạy `python scripts/generate_team_docs.py`.
5. Cài git hooks (`git config core.hooksPath scripts/githooks`) và chạy `python scripts/ci_local.py --fast` để kiểm tra lưới canh trước khi merge.

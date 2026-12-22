# scripts/hooks/AGENTS.md - Luoi hook 3 tang va cong bang chung

- Cac hook trong `scripts/hooks/` phai chay bang thu vien chuan Python (`stdlib-only`), fail-open khi thieu stdin hoac `AGENTCTL_HOOKS=off` (ma thoat 0), chan thao tac vi pham bang ma 2 ra stderr.
- Muc tieu dung chung mot loi ham thuan giua 3 tang: `PreToolUse` (`.claude/settings.json`, `.agents/hooks.json`), `scripts/githooks/pre-commit`, va CI (`tests/guards/`).
- Hook y te/lam sang: `scripts/hooks/phi_egress_guard.py`, `scripts/hooks/calc_sandbox_guard.py`, `scripts/hooks/fhir_grounding_gate.py`.
- Hook bo nho: `scripts/hooks/memory_provenance_guard.py` (`--hook`, `--staged`) chan cau tan cong, dong `session_tainted` va noi dung sai bam khi ghi vao `MEMORY.md`, `memory/`, `*playbook*.jsonl`; dat `AGENTFOLD_MEMORY_SECRET` thi moi dong JSONL moi phai co chu ky HMAC dung.
- `scripts/hooks/evidence_gate.py` la wrapper goi `tools/agentctl/evidence.py` de xac minh dau van tay chay test truoc khi ket thuc phien (`Stop`).

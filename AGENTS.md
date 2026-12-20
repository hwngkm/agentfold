# AGENTS.md - Luat chung cho MOI AI agent

> Nguon luat DUY NHAT. Adapter cac cong cu (`CLAUDE.md`, `GEMINI.md`, `.github/copilot-instructions.md`,
> `.cursor/rules/agents.mdc`) chi tro ve day (`tests/guards/test_agent_instructions.py`).
> Ban lam viec **thay mat mot vai tro con nguoi** (`docs/GOVERNANCE.md`) trong pham vi ticket da duyet.

## 1. Doc truoc khi lam

1. File nay, `docs/design/invariants.yaml`, va `docs/design/PRD.md` + `docs/design/ARCHITECTURE.md`.
2. Ticket duoc giao `docs/work/tickets/` va moi file trong `design_refs` cua no.
3. Chay `python -m tools.agentctl prime` va `python -m tools.agentctl mail inbox` (`docs/AGENT-LOG.md`).
4. Ky nang: `SKILLS.md` liet ke skill dang bat (`.claude/skills/` va `.agents/skills/`); thieu MCP/plugin thi dung cot "Khong co thi".

## 2. Tam luat toi cao

1. **Thiet ke do nguoi chot la luat:** `docs/design/`, `contracts/boundaries.yaml`, `docs/rules/` chi doi qua PR co nguoi duyet.
2. **Mot ticket, mot claim, mot nhanh, mot worktree:** bat dau bang `python -m tools.agentctl start <ID> --role <Rn>`.
3. **Chi sua trong pham vi ticket** (`scope.allow` + lan/vung ticket khai); thieu pham vi thi mo cau hoi (`new question`).
4. **Khong doan - hoi:** nguong nghiep vu, so lieu thieu nguon, mau thuan tai lieu -> `python -m tools.agentctl new question ...`.
5. **Luoi canh la luat:** cam sua, noi, xoa, `skip` hay `xfail` test trong `tests/guards/` de CI xanh.
6. **Bang chung thang tu khai:** "Xong" = lenh da chay + ket qua (`python scripts/ci_local.py --fast` dat tren cay hien tai).
7. **Khong bi mat, khong PHI** trong code, commit, log, prompt hay file cau hinh (`.mcp.json` chi dung `${TEN_BIEN}`).
8. **Git an toan:** cam `push --force`, `--no-verify`, day thang `main`, `alembic stamp` de chua head; merge bang nut Merge.

## 3. Bat bien do cot loi (`docs/design/invariants.yaml`)

| Ma | Bat bien |
|---|---|
| INV-001 | Agent khong sua vung nguoi so huu khi chua co nguoi duyet |
| INV-002 | Khong hai claim con han chong pham vi hay giu cung lan doc quyen |
| INV-004 | `src/domain` khong import LLM/web/ORM; SDK LLM chi o `src/llm` |
| INV-005 | LLM chi chon (id, so luong); moi con so do code tinh va co nguon |
| INV-006 | Hanh dong rui ro cao can vai tro nguoi duyet |
| INV-008 | Schema chi doi qua migration; do thi migration dung mot head |
| INV-010 | Deploy chi sau khi moi check CI qua |

Luat mien va an toan y te/AI: `docs/rules/10-domain-safety.md`, `docs/rules/11-healthcare-phi-pdpl.md`, `docs/rules/12-clinical-ai-safety.md`.

## 4. Quy trinh ticket & khi nao DUNG

```bash
python -m tools.agentctl board
python -m tools.agentctl start ABC-01 --role R3
cd .worktrees/ABC-01
make check-fast
git commit -m "feat(api): mo ta ngan (ABC-01)"
python scripts/ci_local.py && python -m tools.agentctl check-scope
git push -u origin HEAD
python -m tools.agentctl release ABC-01
```

**Dung ngay va mo cau hoi** khi: can sua file ngoai pham vi; thieu nguon con so nghiep vu; tai lieu mau thuan; luoi canh do; hoac yeu cau trai bat bien.

### Bo dinh tuyen 3 lan (3-Lane Task Complexity Router)

| Lan | Dieu kien | Quy trinh (khong tao `_bmad/` hay `.planning/`) |
|---|---|---|
| Lane 0 (Direct) | Sua `<= 2` tep, yeu cau ro | Di thang vao code + pytest; khong tao tai lieu trung gian. |
| Lane 1 (GSD-Atomic) | Yeu cau ro, `>= 3` tep hoac nhieu buoc | Ghi `locked_decisions`, `deferred_ideas`, `wave`, `state_checkpoint` (<= 400 token); cat 2-3 buoc nguyen tu (`--chunked`), moi buoc tren ngu canh sach (<= 35% cua so 16K) va commit rieng. |
| Lane 2 (BMAD-Lite) | Yeu cau mo ho / da phan he | Goi toi da 2-3 vai tro san co de chot kien truc va `locked_decisions`, sau do ha ngay ve Lane 1. |

## 5. Ranh gioi kien truc & Lenh hay dung

- Ranh gioi (`contracts/boundaries.yaml`): `api -> agents -> llm` (SDK LLM chi o `src/llm`); `agents/db -> domain` (tat dinh, khong I/O); `core` doc lap.
- Them endpoint tai `src/api/routes/`; them model tai `src/db/models/` + migration trong lan `db-migrations`.
- Du lieu ngoai vao prompt qua `sanitize_untrusted` + `fence`; van ban ra mo hinh qua `assert_no_egress`.

| Viec | Lenh |
|---|---|
| Cai moi truong + hooks | `make setup` |
| Kiem nhanh truoc commit | `make check-fast` |
| Chay dung nhu CI | `python scripts/ci_local.py` |
| Chay luoi canh + cong cu | `python -m pytest tests/guards tests/tools -q` |
| Cap nhat OpenAPI | `python scripts/export_openapi.py` |
| Kiem tra eval skill | `python scripts/skill_evals.py --check` |
| Kiem tra dac ta song | `python -m tools.agentctl spec check` |
| Nhat ky / ban giao | `python -m tools.agentctl new log\|handoff --role Rn --title "..."` |

## 6. Ban do repo, Ban giao & Thu bac tai lieu

- Luat phan he: `packs/AGENTS.md`, `scripts/hooks/AGENTS.md`, `coordination/AGENTS.md`, `web/AGENTS.md`.
- Quy tac chi tiet: `docs/rules/00-core.md`, `docs/rules/20-backend.md`, `docs/rules/30-frontend.md`, `docs/rules/40-data.md`, `docs/rules/50-workflow.md`, `docs/rules/60-agent-security.md`, `docs/rules/70-multi-agent-coordination.md`, `docs/rules/80-guard-nets.md`.
- Vai tro & doi: `coordination/roles/`, `coordination/team.yaml`, `docs/GOVERNANCE.md`, `docs/work/`.
- Ket thuc phien: ghi `new log` (da lam, bang chung, con do, cau hoi mo, ban giao `new handoff`). Khong ghi ten AI lam tac gia commit/PR.
- Thu bac mau thuan: `docs/design/invariants.yaml` > `docs/design/` > `AGENTS.md` > `docs/rules/` > ticket > comment code.

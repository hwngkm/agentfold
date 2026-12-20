# coordination/AGENTS.md - Dieu phoi da agent va vai tro

- Chinh sach vung bao ve va lan doc quyen: `coordination/policy.yaml` (doc tu `origin/main` trong `scope-guard`).
- Co cau doi va tuyen giao viec: `coordination/team.yaml`, tai lieu huong dan `coordination/README.md`.
- Moi vai tro agent trung lap nha cung cap dat tai `coordination/roles/` va dong bo 1-1 voi `.claude/agents/` (`tests/guards/test_agent_instructions.py`).
- Khong sua tay cot `owners:` trong `coordination/policy.yaml`; sinh tu `docs/design/team-profile.yaml` bang `python scripts/generate_team_docs.py`.
- Tuan thu `3-Lane Task Complexity Router` trong `AGENTS.md` (Lane 0 Direct / Lane 1 GSD-Atomic / Lane 2 BMAD-Lite).
- Khong tao thu muc `_bmad/` hay `.planning/`; ghi `locked_decisions`, `deferred_ideas`, `wave`, `state_checkpoint` truc tiep vao phieu/handoff khi dung Lane 1.

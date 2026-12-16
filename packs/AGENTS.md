# packs/AGENTS.md - Quy tac quan ly pack ky nang

- Nguon dang ky duy nhat: `packs/registry.yaml`. Tai lieu day du: `packs/README.md`.
- Chi bat pack khi du an that can (`python scripts/packs.py --install <pack>`), khong cai dai tra de giu gon ngu canh.
- Moi skill trong `packs/<pack>/skills/<skill>/SKILL.md` phai co `description` chua `"Dung khi ..."` va dung tham chieu that (`tests/guards/test_pack_sources.py`).
- Moi tich hop `mcp` / `claude-plugin` bat buoc co `fallback` trung lap cong cu (`tests/guards/test_tool_agnostic.py`).
- Sau khi sua pack `ready`, chay: `python scripts/packs.py --check`, `python scripts/packs.py --sync-marketplace`, `python scripts/setup_project.py --write-wizard`.

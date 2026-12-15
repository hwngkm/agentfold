"""Kiem dinh .mcp.profiles.yaml va doi chieu cheo voi .mcp.json hien hanh."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

from scripts.hooks.phi_egress_guard import load_compliance_profile

REPO_ROOT = Path(__file__).resolve().parents[3]
PROFILES_PATH = REPO_ROOT / ".mcp.profiles.yaml"
MCP_JSON_PATH = REPO_ROOT / ".mcp.json"

SECRET_PATTERN = re.compile(
    r"(sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z\-_]{30,}|xox[baprs]-[A-Za-z0-9-]{10,})"
)


def validate_mcp_against_profiles(
    mcp_data: dict[str, Any],
    profiles_data: dict[str, Any],
    compliance_profile: str,
) -> list[str]:
    """Kiem tra tung may chu trong .mcp.json theo .mcp.profiles.yaml va compliance_profile."""
    errors: list[str] = []
    mapping = profiles_data.get("compliance_mapping", {}).get(compliance_profile)
    if not isinstance(mapping, dict):
        return [f"UNKNOWN_COMPLIANCE_PROFILE:{compliance_profile}"]

    allowed_profiles = set(mapping.get("allowed_profiles", []))
    allow_unclassified = bool(mapping.get("allow_unclassified_servers", True))
    catalog = profiles_data.get("server_catalog", {})
    profiles = profiles_data.get("profiles", {})
    servers = mcp_data.get("mcpServers", {})
    if not isinstance(servers, dict):
        return ["INVALID_MCP_JSON:mcpServers phai la mot object"]

    for name, cfg in servers.items():
        entry = catalog.get(name)
        if entry is None:
            if not allow_unclassified:
                errors.append(f"UNCLASSIFIED_MCP_SERVER:{name} (bi cam duoi {compliance_profile})")
            continue
        prof_name = entry.get("profile")
        if prof_name not in allowed_profiles:
            errors.append(f"DISALLOWED_MCP_PROFILE:{name} dung '{prof_name}' (bi cam duoi {compliance_profile})")
            continue
        prof_def = profiles.get(prof_name, {})
        if not prof_def.get("allow_external_egress", True):
            blob = json.dumps(cfg)
            for match in re.finditer(r"https?://([^/:\"'\s]+)", blob):
                host = match.group(1).split(":")[0].lower()
                if host not in ("localhost", "127.0.0.1", "::1") and not host.endswith((".internal", ".local")):
                    errors.append(f"LOCAL_PHI_SERVER_EXTERNAL_HOST:{name} -> {host}")
    return errors


def test_mcp_profiles_file_schema_and_no_secrets() -> None:
    assert PROFILES_PATH.is_file(), "Thieu tep .mcp.profiles.yaml tai thu muc goc."
    raw = PROFILES_PATH.read_text(encoding="utf-8")
    assert SECRET_PATTERN.search(raw) is None, "Phat hien chuoi giong secret trong .mcp.profiles.yaml."
    data = yaml.safe_load(raw)
    assert data["version"] == 1
    assert {"local-phi-safe", "public-research-only"}.issubset(data["profiles"].keys())
    assert {"none", "academic-repro", "vn-pdpl-2025", "healthcare-samd-intl"}.issubset(
        data["compliance_mapping"].keys()
    )


def test_active_mcp_json_complies_with_project_profile() -> None:
    profiles_data = yaml.safe_load(PROFILES_PATH.read_text(encoding="utf-8"))
    mcp_data = json.loads(MCP_JSON_PATH.read_text(encoding="utf-8"))
    compliance_profile = load_compliance_profile(REPO_ROOT)
    errors = validate_mcp_against_profiles(mcp_data, profiles_data, compliance_profile)
    assert errors == [], "\n".join(errors)


def test_policy_enforcement_rules() -> None:
    profiles_data = yaml.safe_load(PROFILES_PATH.read_text(encoding="utf-8"))

    for prof in ("none", "academic-repro", "vn-pdpl-2025", "healthcare-samd-intl"):
        assert validate_mcp_against_profiles({"mcpServers": {}}, profiles_data, prof) == []

    ok_local = {
        "mcpServers": {
            "langcare-mcp-fhir": {
                "command": "langcare-mcp-fhir",
                "args": ["--url", "http://localhost:8103/fhir/R4"],
            }
        }
    }
    assert validate_mcp_against_profiles(ok_local, profiles_data, "healthcare-samd-intl") == []

    bad_local = {
        "mcpServers": {
            "langcare-mcp-fhir": {
                "command": "langcare-mcp-fhir",
                "args": ["--url", "https://external.example.org/fhir"],
            }
        }
    }
    assert any(
        "LOCAL_PHI_SERVER_EXTERNAL_HOST" in err
        for err in validate_mcp_against_profiles(bad_local, profiles_data, "vn-pdpl-2025")
    )

    unknown = {"mcpServers": {"untrusted-mcp": {"url": "https://example.com/mcp"}}}
    assert any(
        "UNCLASSIFIED_MCP_SERVER" in err
        for err in validate_mcp_against_profiles(unknown, profiles_data, "vn-pdpl-2025")
    )

    pub = {"mcpServers": {"pubmed-mcp": {"url": "https://pubmed.example/mcp"}}}
    assert any(
        "DISALLOWED_MCP_PROFILE" in err
        for err in validate_mcp_against_profiles(pub, profiles_data, "healthcare-samd-intl")
    )

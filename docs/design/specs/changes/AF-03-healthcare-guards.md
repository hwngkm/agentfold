# Delta: AF-03-healthcare-guards

## ADDED Requirements

### Requirement: Zero-PHI Egress and Redaction
The repository and hook layer SHALL block unredacted Vietnamese personal health identifiers (12-digit CCCD with identity context, 10/15-character BHYT, patient phone numbers, MRNs), un-deidentified DICOM Part 10 files missing `(0012,0062)=YES` or `(0028,0301)=NO`, and external cloud LLM endpoints under `vn-pdpl-2025` or `healthcare-samd-intl`, while masking detected values in diagnostic output (`xx***yy`) and allowing localhost/VPC inference endpoints or lines marked `# phi-guard: allow-fixture`.

#### Scenario: Block and mask Vietnamese PHI and external LLM egress
- **WHEN** a staged file, PreToolUse payload, or repo scan contains a contextual 12-digit CCCD, BHYT card, un-deidentified DICOM header, or an external LLM URL under `vn-pdpl-2025`
- **THEN** `phi_egress_guard.py` returns exit code 2 (PreToolUse) or 1 (staged/CI), masks the sensitive token in stderr output, and allows localhost/VPC URLs or `# phi-guard: allow-fixture`
- **Test:** planned:AF-03

### Requirement: Mandatory Clinical Calculator Sandbox
Under `vn-pdpl-2025` or `healthcare-samd-intl`, the guard layer SHALL block agent or prompt source files under `src/agents/`, `src/llm/`, `agents/`, or `prompts/` that reference clinical dosing or scoring formulas without declaring a deterministic Python sandbox marker, while allowing files under `none`/`academic-repro` or files with a verified sandbox marker.

#### Scenario: Enforce Python sandbox for clinical formulas
- **WHEN** an agent or prompt file references clinical formulas (`egfr`, `mg/kg`, `cha2ds2-vasc`, `sofa score`) without a sandbox marker (`medcalc_sandbox`, `python_sandbox`, `deterministic_calc`, or `# calc-guard: ignore`) under `vn-pdpl-2025`
- **THEN** `calc_sandbox_guard.py` blocks the write (exit 2) or CI scan (exit 1), and allows the file when a sandbox marker is present or `compliance_profile` is `none`
- **Test:** planned:AF-03

### Requirement: FHIR Write Provenance and Clinician Sign-Off
Under `compliance_profile != none`, the FHIR grounding gate SHALL block MCP write tools (`fhir_create`, `fhir_update`, `ehr_write`) targeting clinical resources when source provenance is missing or when status is `final`, `completed`, or `active` without clinician `authenticator`/signature, while allowing `draft`/`preliminary` writes with provenance and all read tools.

#### Scenario: Block ungrounded or unsigned final FHIR writes
- **WHEN** a FHIR MCP write tool submits a clinical resource without `meta.source`/`derivedFrom`/`basedOn`/`supportingInfo`/`provenance` or sets `status: final` without clinician `authenticator`/signature under `compliance_profile != none`
- **THEN** `fhir_grounding_gate.py` blocks the call with exit code 2, while allowing `draft`/`preliminary` writes with provenance and all read/search calls
- **Test:** planned:AF-03

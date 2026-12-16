#!/usr/bin/env python3
"""On-Premise Clinical LLM VRAM/KV-Cache Estimator & Serving Config Auditor (pure-stdlib).

Cung cap 2 chuc nang tat dinh:
1. Tinh ngan sach VRAM (trong so + KV-cache FP16/FP8 + 15% runtime overhead) de tranh
   OOM khi phuc vu benh an dai (8K-128K token) duoi tai da bac si.
2. Kiem toan tep cau hinh trien khai (Docker Compose, K8s, shell) de chan dung Ollama
   cho moi truong san xuat da phien va canh bao thieu FP8 KV-cache / prefix caching.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

SINGLE_USER_ALLOW_MARKER = "infer-guard: single-user-dev"

OLLAMA_PROD_RE = re.compile(r"(?i)(?:image\s*:\s*[\"']?ollama/ollama|ollama\s+(?:serve|run)\b|:11434\b)")
VLLM_CMD_RE = re.compile(r"(?i)\b(?:vllm\s+serve|vllm\.entrypoints\.openai\.api_server)\b")
SGLANG_CMD_RE = re.compile(r"(?i)\b(?:sglang\.launch_server|python3?\s+-m\s+sglang)\b")
LONG_CTX_RE = re.compile(r"(?i)(?:--max-model-len|--context-length)[\s=]+(?P<val>[0-9]+)")
FP8_KV_RE = re.compile(r"(?i)--kv-cache-dtype[\s=]+fp8(?:_e5m2|_e4m3)?\b")
PREFIX_CACHE_RE = re.compile(r"(?i)--enable-prefix-caching\b")


@dataclass(frozen=True)
class ModelPreset:
    name: str
    bf16_gb: float
    fp8_gb: float
    int4_gb: float
    layers: int | None
    kv_heads: int | None
    head_dim: int | None
    license_note: str


MODEL_PRESETS: dict[str, ModelPreset] = {
    "baichuan-m2-32b": ModelPreset(
        name="Baichuan-M2-32B (Qwen2.5-32B base)",
        bf16_gb=66.0,
        fp8_gb=35.0,
        int4_gb=20.5,
        layers=64,
        kv_heads=8,
        head_dim=128,
        license_note="Apache-2.0",
    ),
    "medgemma-2-e4b": ModelPreset(
        name="MedGemma 2 E4B (~8B total / 4.5B effective)",
        bf16_gb=18.0,
        fp8_gb=9.5,
        int4_gb=5.1,
        layers=42,
        kv_heads=None,
        head_dim=None,
        license_note="HAI-DEF Terms [CAN-KIEM-CHUNG]",
    ),
    "medgemma-2-26b-a4b": ModelPreset(
        name="MedGemma 2 26B MoE (25.2B total / 3.8B active)",
        bf16_gb=58.0,
        fp8_gb=29.0,
        int4_gb=18.5,
        layers=30,
        kv_heads=None,
        head_dim=None,
        license_note="HAI-DEF Terms [CAN-KIEM-CHUNG]",
    ),
    "baichuan-m3-235b": ModelPreset(
        name="Baichuan-M3-235B (235B total / 22B active MoE)",
        bf16_gb=470.0,
        fp8_gb=235.0,
        int4_gb=144.0,
        layers=None,
        kv_heads=None,
        head_dim=None,
        license_note="Apache-2.0",
    ),
}


@dataclass(frozen=True)
class VramBudgetResult:
    weights_gb: float
    kv_cache_gib: float
    overhead_gb: float
    total_required_gb: float
    available_vram_gb: float
    fits: bool
    utilization_pct: float


@dataclass(frozen=True)
class InferenceAuditFinding:
    severity: str  # "ERROR" | "WARNING"
    rule_id: str
    location: str
    message: str

    def format_line(self) -> str:
        return f"[{self.severity}][{self.rule_id}] {self.location} - {self.message}"


def calculate_kv_cache_gib(
    layers: int,
    kv_heads: int,
    head_dim: int,
    context_length: int,
    concurrency: int,
    kv_dtype: str = "fp16",
) -> float:
    """Tinh dung luong KV-cache theo GiB cho Transformer GQA chuan."""
    if layers <= 0 or kv_heads <= 0 or head_dim <= 0 or context_length <= 0 or concurrency <= 0:
        raise ValueError("Cac tham so kien truc, context_length va concurrency phai > 0.")
    dtype_norm = kv_dtype.strip().lower()
    if dtype_norm in ("fp16", "bf16"):
        bytes_per_elem = 2
    elif dtype_norm in ("fp8", "fp8_e5m2", "fp8_e4m3"):
        bytes_per_elem = 1
    else:
        raise ValueError(f"kv_dtype khong hop le: {kv_dtype}")

    bytes_per_token = layers * kv_heads * head_dim * 2 * bytes_per_elem
    total_bytes = bytes_per_token * context_length * concurrency
    return total_bytes / float(1024**3)


def evaluate_vram_budget(
    weights_gb: float,
    kv_cache_gib: float,
    gpu_vram_gb: float,
    gpu_count: int = 1,
    overhead_ratio: float = 0.15,
) -> VramBudgetResult:
    """Danh gia tong VRAM yeu cau so voi cum GPU muc tieu (mac dinh them 15% overhead)."""
    if weights_gb <= 0 or gpu_vram_gb <= 0 or gpu_count <= 0:
        raise ValueError("weights_gb, gpu_vram_gb va gpu_count phai > 0.")
    if kv_cache_gib < 0 or overhead_ratio < 0:
        raise ValueError("kv_cache_gib va overhead_ratio khong duoc am.")

    subtotal = weights_gb + kv_cache_gib
    overhead = subtotal * overhead_ratio
    total_req = subtotal + overhead
    available = gpu_vram_gb * gpu_count
    util = (total_req / available) * 100.0
    return VramBudgetResult(
        weights_gb=round(weights_gb, 2),
        kv_cache_gib=round(kv_cache_gib, 2),
        overhead_gb=round(overhead, 2),
        total_required_gb=round(total_req, 2),
        available_vram_gb=round(available, 2),
        fits=(total_req <= available),
        utilization_pct=round(util, 1),
    )


def audit_inference_config(
    text: str,
    path_hint: str = "<config>",
    production: bool = True,
) -> list[InferenceAuditFinding]:
    """Kiem toan tep cau hinh suy luan y te de chan Ollama da phien va nhac toi uu KV-cache."""
    findings: list[InferenceAuditFinding] = []
    if not text:
        return findings

    if SINGLE_USER_ALLOW_MARKER in text:
        return findings

    for line_no, line in enumerate(text.splitlines(), start=1):
        loc = f"{path_hint}:{line_no}"
        if production and OLLAMA_PROD_RE.search(line):
            findings.append(
                InferenceAuditFinding(
                    severity="ERROR",
                    rule_id="INFER_OLLAMA_IN_PROD",
                    location=loc,
                    message=(
                        "Khong dung Ollama cho ha tang san xuat da nguoi dung (thong luong thap "
                        "duoi tai dong thoi). Hay chuyen sang SGLang/vLLM hoac gan "
                        "`# infer-guard: single-user-dev` neu chi dung cuc bo 1 nguoi."
                    ),
                )
            )

    has_vllm = bool(VLLM_CMD_RE.search(text))
    has_sglang = bool(SGLANG_CMD_RE.search(text))
    if has_vllm and not PREFIX_CACHE_RE.search(text):
        findings.append(
            InferenceAuditFinding(
                severity="WARNING",
                rule_id="INFER_VLLM_NO_PREFIX_CACHE",
                location=path_hint,
                message="Cau hinh vLLM chua bat `--enable-prefix-caching` cho prompt benh an lap lai.",
            )
        )

    if has_vllm or has_sglang:
        for match in LONG_CTX_RE.finditer(text):
            ctx_val = int(match.group("val"))
            if ctx_val >= 32768 and not FP8_KV_RE.search(text):
                findings.append(
                    InferenceAuditFinding(
                        severity="WARNING",
                        rule_id="INFER_LONG_CTX_NO_FP8_KV",
                        location=path_hint,
                        message=(
                            f"Ngu canh dai ({ctx_val} token) nhung chua bat `--kv-cache-dtype fp8` "
                            "(hoac `fp8_e5m2` voi SGLang) de giam mot nua VRAM KV-cache."
                        ),
                    )
                )
                break

    return findings


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Clinical LLM VRAM Estimator & Config Auditor")
    parser.add_argument("--preset", choices=sorted(MODEL_PRESETS.keys()), default=None)
    parser.add_argument("--quant", choices=("bf16", "fp8", "int4"), default="int4")
    parser.add_argument("--weights-gb", type=float, default=None)
    parser.add_argument("--layers", type=int, default=None)
    parser.add_argument("--kv-heads", type=int, default=None)
    parser.add_argument("--head-dim", type=int, default=None)
    parser.add_argument("--kv-dtype", choices=("fp16", "bf16", "fp8", "fp8_e5m2"), default="fp8")
    parser.add_argument("--context-length", type=int, default=32768)
    parser.add_argument("--concurrency", type=int, default=16)
    parser.add_argument("--gpu-vram-gb", type=float, default=80.0)
    parser.add_argument("--gpu-count", type=int, default=1)
    parser.add_argument("--check-config", action="append", default=[])
    parser.add_argument("--dev-mode", action="store_true", help="Cho phep Ollama o che do dev.")
    args = parser.parse_args(argv)

    exit_code = 0

    if args.check_config:
        for cfg in args.check_config:
            p = Path(cfg)
            if not p.is_file():
                sys.stderr.write(f"[ERROR][CONFIG_NOT_FOUND] {cfg}\n")
                exit_code = 1
                continue
            findings = audit_inference_config(
                p.read_text(encoding="utf-8"),
                path_hint=p.as_posix(),
                production=(not args.dev_mode),
            )
            for item in findings:
                sys.stderr.write(item.format_line() + "\n")
                if item.severity == "ERROR":
                    exit_code = 1

    if args.preset or args.weights_gb is not None:
        preset = MODEL_PRESETS.get(args.preset) if args.preset else None
        if args.weights_gb is not None:
            weights = args.weights_gb
        elif preset is not None:
            weights = getattr(preset, f"{args.quant}_gb")
        else:
            sys.stderr.write("Can cung cap --preset hoac --weights-gb.\n")
            return 1

        layers = args.layers if args.layers is not None else (preset.layers if preset else None)
        kv_heads = args.kv_heads if args.kv_heads is not None else (preset.kv_heads if preset else None)
        head_dim = args.head_dim if args.head_dim is not None else (preset.head_dim if preset else None)

        if layers and kv_heads and head_dim:
            kv_gib = calculate_kv_cache_gib(
                layers=layers,
                kv_heads=kv_heads,
                head_dim=head_dim,
                context_length=args.context_length,
                concurrency=args.concurrency,
                kv_dtype=args.kv_dtype,
            )
        else:
            kv_gib = 0.0
            sys.stderr.write(
                "[WARNING] Khong du thong so GQA (--layers/--kv-heads/--head-dim) de tinh "
                "KV-cache chinh xac; ket qua chi tinh trong so + 15% overhead.\n"
            )

        res = evaluate_vram_budget(
            weights_gb=weights,
            kv_cache_gib=kv_gib,
            gpu_vram_gb=args.gpu_vram_gb,
            gpu_count=args.gpu_count,
        )
        sys.stdout.write(json.dumps(asdict(res), indent=2) + "\n")
        if not res.fits:
            exit_code = 1

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())


def recommend_inference_topology(
    *,
    prefix_overlap_ratio: float,
    gpu_vram_gb: float,
    modality: str = "clinical-llm",
    has_local_nvme: bool = True,
) -> dict[str, object]:
    """Khuyến nghị động cơ suy luận (SGLang vs vLLM) và kiểm tra hạ tầng Pathology WSI (12/2026)."""
    if prefix_overlap_ratio > 0.60:
        engine = "SGLang (RadixAttention)"
        rationale = "Tỷ lệ trùng lặp tiền tố > 60%: SGLang tối ưu tái dùng KV-cache (giảm 37-41% TTFT và tăng gấp đôi đồng thời)."
    elif prefix_overlap_ratio < 0.40:
        engine = "vLLM (PagedAttention + Chunked Prefill)"
        rationale = "Tỷ lệ trùng lặp tiền tố < 40%: vLLM ổn định cho xử lý lô độc lập, hỗ trợ Eagle3/Blackwell và >200 kiến trúc."
    else:
        engine = "Benchmark SGLang & vLLM"
        rationale = "Vùng trung gian 40-60%: chạy đo tải thực tế trên GPU đích trước khi chốt."

    warnings: list[str] = []
    if modality == "pathology-wsi":
        if gpu_vram_gb < 80:
            warnings.append(
                "WSI_VRAM_TOO_LOW: Giải phẫu bệnh số WSI (40x) yêu cầu >= 80 GB VRAM/GPU (khuyến nghị H200/B200)."
            )
        if not has_local_nvme:
            warnings.append(
                "WSI_MISSING_LOCAL_NVME: Cần lưu trữ NVMe song song sát nút tính toán cho lam kính ~30 GB giải nén."
            )

    return {
        "modality": modality,
        "prefix_overlap_ratio": prefix_overlap_ratio,
        "gpu_vram_gb": gpu_vram_gb,
        "recommended_engine": engine,
        "rationale": rationale,
        "warnings": warnings,
        "ok": len(warnings) == 0,
    }

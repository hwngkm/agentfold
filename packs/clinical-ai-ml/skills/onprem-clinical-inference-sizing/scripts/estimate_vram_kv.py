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
import math
import re
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

SINGLE_USER_ALLOW_MARKER = "infer-guard: single-user-dev"
WDDM_4GB_CEILING_GIB = 3.30

OLLAMA_PROD_RE = re.compile(r"(?i)(?:image\s*:\s*[\"']?ollama/ollama|ollama\s+(?:serve|run)\b|:11434\b)")
VLLM_CMD_RE = re.compile(r"(?i)\b(?:vllm\s+serve|vllm\.entrypoints\.openai\.api_server)\b")
SGLANG_CMD_RE = re.compile(r"(?i)\b(?:sglang\.launch_server|python3?\s+-m\s+sglang)\b")
LONG_CTX_RE = re.compile(r"(?i)(?:--max-model-len|--context-length)[\s=]+(?P<val>[0-9]+)")
FP8_KV_RE = re.compile(r"(?i)--kv-cache-dtype[\s=]+fp8(?:_e5m2|_e4m3)?\b")
PREFIX_CACHE_RE = re.compile(r"(?i)--enable-prefix-caching\b")
LLAMA_CONNECT_RE = re.compile(r"(?i)(?:^|\s)--connect(?:\s|$|=)")
LEGACY_PORT_8080_RE = re.compile(r"(?i)(?:--port[\s=]+8080\b|:8080\b)")
SYMMETRIC_Q4_KV_RE = re.compile(
    r"(?i)(?:-ctk|--cache-type-k)[\s=]+q4_0\b.*?(?:-ctv|--cache-type-v)[\s=]+q4_0\b"
    r"|(?:-ctv|--cache-type-v)[\s=]+q4_0\b.*?(?:-ctk|--cache-type-k)[\s=]+q4_0\b"
)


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
    ple_gb: float = 0.0
    hybrid_deltanet_ratio: float = 0.0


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
        int4_gb=3.74,
        layers=42,
        kv_heads=None,
        head_dim=None,
        license_note="HAI-DEF Terms",
        ple_gb=1.35,
    ),
    "gemma-4-e2b": ModelPreset(
        name="Gemma 4 E2B (Edge PLE-enabled)",
        bf16_gb=9.0,
        fp8_gb=4.8,
        int4_gb=1.65,
        layers=35,
        kv_heads=4,
        head_dim=256,
        license_note="Apache-2.0 / Gemma Terms",
        ple_gb=0.95,
    ),
    "qwen3.5-0.8b": ModelPreset(
        name="Qwen3.5 0.8B (Hybrid DeltaNet 3:1)",
        bf16_gb=1.6,
        fp8_gb=1.0,
        int4_gb=0.75,
        layers=24,
        kv_heads=2,
        head_dim=128,
        license_note="Apache-2.0",
        hybrid_deltanet_ratio=0.75,
    ),
    "qwen3.5-2b": ModelPreset(
        name="Qwen3.5 2B (Hybrid DeltaNet 3:1)",
        bf16_gb=4.0,
        fp8_gb=2.2,
        int4_gb=1.35,
        layers=28,
        kv_heads=4,
        head_dim=128,
        license_note="Apache-2.0",
        hybrid_deltanet_ratio=0.75,
    ),
    "qwen3.5-4b": ModelPreset(
        name="Qwen3.5 4B (Hybrid DeltaNet 3:1)",
        bf16_gb=8.2,
        fp8_gb=4.4,
        int4_gb=2.85,
        layers=36,
        kv_heads=4,
        head_dim=128,
        license_note="Apache-2.0",
        hybrid_deltanet_ratio=0.75,
    ),
    "medgemma-2-26b-a4b": ModelPreset(
        name="MedGemma 2 26B MoE (25.2B total / 3.8B active)",
        bf16_gb=58.0,
        fp8_gb=29.0,
        int4_gb=18.5,
        layers=30,
        kv_heads=None,
        head_dim=None,
        license_note="HAI-DEF Terms",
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

    if "llama-server" in text.lower():
        if LLAMA_CONNECT_RE.search(text):
            findings.append(
                InferenceAuditFinding(
                    severity="ERROR",
                    rule_id="INFER_LLAMA_CONNECT_P2P_BLOCKED",
                    location=path_hint,
                    message="Cam bat co P2P `--connect` tren du lieu y te de ngan ro ri qua mang ngoai.",
                )
            )
        if LEGACY_PORT_8080_RE.search(text):
            findings.append(
                InferenceAuditFinding(
                    severity="WARNING",
                    rule_id="INFER_LLAMA_LEGACY_PORT_8080",
                    location=path_hint,
                    message="Ban dung llama-server cuoi 2026 (>= b11521) dung cong mac dinh 9931 thay vi 8080.",
                )
            )
        if SYMMETRIC_Q4_KV_RE.search(text):
            findings.append(
                InferenceAuditFinding(
                    severity="ERROR",
                    rule_id="SYMMETRIC_Q4_KV_BLOCKED",
                    location=path_hint,
                    message=(
                        "Chan cung cau hinh KV-cache doi xung `-ctk q4_0 -ctv q4_0` (Mean KLD 5.51). "
                        "Dung `f16` hoac cap bat doi xung `-ctk q8_0 -ctv q4_0` (KLD 0.0048)."
                    ),
                )
            )

    return findings


def estimate_edge_4gb_wddm(
    *,
    preset_key: str,
    context_length: int = 8192,
    ple_cpu_offload: bool = False,
    kv_k_type: str = "q8_0",
    kv_v_type: str = "q4_0",
    reasoning_budget: int | None = None,
) -> dict[str, object]:
    """Uoc tinh ngan sach VRAM Windows WDDM 4GB (tran 3.30 GiB) va sinh lenh llama-server >= b11521."""
    k_norm = kv_k_type.strip().lower()
    v_norm = kv_v_type.strip().lower()
    if k_norm == "q4_0" and v_norm == "q4_0":
        return {
            "ok": False,
            "error": "SYMMETRIC_Q4_KV_BLOCKED",
            "message": (
                "Chan cung cap KV-cache `-ctk q4_0 -ctv q4_0` (Mean KLD 5.51 lam vo phan phoi). "
                "Khuyen nghi giu `f16` neu con du tran 3.30 GiB, hoac bat doi xung `-ctk q8_0 -ctv q4_0` (KLD 0.0048)."
            ),
        }

    preset = MODEL_PRESETS[preset_key]
    elem_bytes = {"f16": 2.0, "q8_0": 1.0, "q4_0": 0.5}
    if k_norm not in elem_bytes or v_norm not in elem_bytes:
        raise ValueError(f"kv type khong hop le: k={kv_k_type}, v={kv_v_type}")

    effective_weights = preset.int4_gb
    offload_flags: list[str] = []
    if ple_cpu_offload and preset.ple_gb > 0.0:
        effective_weights = max(0.5, preset.int4_gb - min(preset.ple_gb * 0.45, preset.int4_gb * 0.35))
        offload_flags.append('-ot "per_layer_token_embd\\.weight=CPU"')

    # Hybrid DeltaNet only caches full attention layers (~25% of layers).
    attn_factor = 1.0 - preset.hybrid_deltanet_ratio
    layers = preset.layers or 32
    kv_heads = preset.kv_heads or 4
    head_dim = preset.head_dim or 128
    avg_kv_bytes = elem_bytes[k_norm] + elem_bytes[v_norm]
    kv_gib = (layers * attn_factor * kv_heads * head_dim * avg_kv_bytes * context_length) / float(1024**3)
    runtime_overhead = 0.45
    total_gib = round(effective_weights + kv_gib + runtime_overhead, 2)
    fits = total_gib <= WDDM_4GB_CEILING_GIB

    cmd_parts = [
        "llama-server",
        f"-m models/{preset_key}.gguf",
        "--host 127.0.0.1 --port 9931",
        f"--jinja -c {context_length} -fa auto",
        *offload_flags,
        f"-ctk {k_norm} -ctv {v_norm}",
        "--reasoning-format deepseek --reasoning off",
    ]
    if reasoning_budget is not None:
        cmd_parts.append(f"--reasoning-budget {reasoning_budget}")

    notes: list[str] = []
    if preset_key == "medgemma-2-e4b":
        notes.append(
            "MedGemma 2 E4B: chen prefill rong `<|channel>thought\\n` khi goi cong cu; "
            "goi y offload 6-8 lop CPU neu vuot tran 3.30 GiB."
        )
    if preset_key == "qwen3.5-4b" and not fits:
        notes.append("Qwen3.5-4B @8K vuot nhe 3.30 GiB WDDM: goi y offload 2-4 lop CPU (-ngl 32).")
    notes.append(
        "Grammar decoder: dung `llguidance` cho schema JSON dong; chi dung `XGrammar` cho schema lap co dinh "
        "(khong chen enum dong pha FSM cache)."
    )

    return {
        "ok": True,
        "preset": preset_key,
        "ceiling_gib": WDDM_4GB_CEILING_GIB,
        "weights_gib": round(effective_weights, 2),
        "kv_cache_gib": round(kv_gib, 3),
        "runtime_overhead_gib": runtime_overhead,
        "total_required_gib": total_gib,
        "fits_wddm_4gb": fits,
        "kv_pair": f"{k_norm}/{v_norm}",
        "ple_cpu_offload": ple_cpu_offload,
        "recommended_command": " ".join(cmd_parts),
        "notes": notes,
    }


def estimate_train_vram(
    *,
    preset_key: str,
    method: str = "qlora-4bit",
    gpu_arch: str = "sm_89",
    lr: float = 2e-4,
    lora_alpha: float = 16.0,
    lora_r: int = 16,
) -> dict[str, object]:
    """Uoc tinh VRAM tinh chinh (QLoRA/BAdam/APOLLO-Mini/GradCache) va canh bao T4 sm_75."""
    preset = MODEL_PRESETS[preset_key]
    method_norm = method.strip().lower()
    method_multipliers = {
        "qlora-4bit": (1.0, 2.4),
        "badam": (1.05, 2.0),
        "apollo-mini": (1.05, 1.8),
        "gradcache": (1.0, 1.6),
    }
    if method_norm not in method_multipliers:
        raise ValueError(f"method khong hop le: {method}")
    w_mult, act_gb = method_multipliers[method_norm]
    total_gb = round(preset.int4_gb * w_mult + act_gb, 2)
    route = "local-4gb" if total_gb <= WDDM_4GB_CEILING_GIB else ("kaggle-t4x2" if total_gb <= 15.0 else "modal-l4")

    warnings: list[str] = []
    precision = "bf16=True, fp16=False"
    if gpu_arch.strip().lower() == "sm_75":
        precision = "fp16=True, bf16=False"
        warnings.append(
            "GPU_SM75_T4_NO_BF16: Tesla T4 (sm_75) bat buoc dung `fp16=True, bf16=False` (tranh crash TRL v1.15+)."
        )
    lr_eff = round(lr * (lora_alpha / math.sqrt(max(1, lora_r))), 8)
    return {
        "mode": "train",
        "preset": preset_key,
        "method": method_norm,
        "estimated_vram_gb": total_gb,
        "recommended_target": route,
        "gpu_arch": gpu_arch,
        "recommended_precision": precision,
        "lr_eff": lr_eff,
        "warnings": warnings,
    }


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
    parser.add_argument("--edge-4gb-wddm", action="store_true", help="Che do bien 4 GB Windows WDDM (tran 3.30 GiB).")
    parser.add_argument("--ple-cpu-offload", action="store_true", help="Offload per_layer_token_embd ra CPU.")
    parser.add_argument("--kv-k-type", choices=("f16", "q8_0", "q4_0"), default="q8_0")
    parser.add_argument("--kv-v-type", choices=("f16", "q8_0", "q4_0"), default="q4_0")
    parser.add_argument("--reasoning-budget", type=int, default=None)
    parser.add_argument("--mode", choices=("infer", "train"), default="infer")
    parser.add_argument(
        "--train-method", choices=("qlora-4bit", "badam", "apollo-mini", "gradcache"), default="qlora-4bit"
    )
    parser.add_argument("--gpu-arch", default="sm_89")
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--lora-alpha", type=float, default=16.0)
    parser.add_argument("--lora-r", type=int, default=16)
    args = parser.parse_args(argv)

    exit_code = 0

    if args.edge_4gb_wddm:
        preset_key = args.preset or "gemma-4-e2b"
        res_edge = estimate_edge_4gb_wddm(
            preset_key=preset_key,
            context_length=args.context_length,
            ple_cpu_offload=args.ple_cpu_offload,
            kv_k_type=args.kv_k_type,
            kv_v_type=args.kv_v_type,
            reasoning_budget=args.reasoning_budget,
        )
        sys.stdout.write(json.dumps(res_edge, indent=2, ensure_ascii=False) + "\n")
        return 0 if res_edge.get("ok") else 2

    if args.mode == "train" and args.preset:
        res_train = estimate_train_vram(
            preset_key=args.preset,
            method=args.train_method,
            gpu_arch=args.gpu_arch,
            lr=args.lr,
            lora_alpha=args.lora_alpha,
            lora_r=args.lora_r,
        )
        sys.stdout.write(json.dumps(res_train, indent=2, ensure_ascii=False) + "\n")
        return 0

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

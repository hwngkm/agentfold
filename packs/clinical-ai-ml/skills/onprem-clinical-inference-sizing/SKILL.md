---
name: onprem-clinical-inference-sizing
description: >-
  Select open-weight medical AI models, budget GPU VRAM and FP8 KV-cache, and configure on-premise SGLang or vLLM inference servers. Dùng khi chọn mô hình AI y tế trọng số mở, ước tính dung lượng VRAM và KV-cache FP8, hoặc cấu hình máy chủ suy luận nội bộ (SGLang/vLLM) tại bệnh viện.
---

# On-Premise Clinical AI Model Selection & Inference Sizing

## When to use

- Selecting open-weight medical models for on-premise or VPC deployments under Zero-PHI Egress rules (`docs/rules/11-healthcare-phi-pdpl.md`).
- Budgeting GPU VRAM, FP8 KV-cache, and concurrency for long clinical notes (8K to 128K tokens).
- Reviewing Docker Compose, Kubernetes, or launch scripts for clinical LLM/VLM serving.

## Model selection matrix (License & Hardware boundaries)

| Model | Modality | Total / Active Params | BF16 / INT4 VRAM | License & Guardrail |
| --- | --- | --- | --- | --- |
| MedGemma 2 E4B | Text, 2D/3D Image, Audio (<=30s) | ~8B / 4.5B eff. | ~18 GB / ~5.1 GB | HAI-DEF Terms [CAN-KIEM-CHUNG]; edge/workstation (24 GB GPU BF16 or 4.7 GB LiteRT-LM) |
| MedGemma 2 26B-A4B | Text, 2D/3D Image, Video (no audio) | 25.2B / 3.8B active MoE | ~58 GB / ~18.5 GB | HAI-DEF Terms [CAN-KIEM-CHUNG]; native FHIR/SQL tool calling; 1x 80 GB GPU BF16 or 1x 24 GB INT4 |
| MedGemma 1.5 4B | Text, 3D CT/MRI, WSI Pathology | 4.4B dense (400M MedSigLIP) | ~9.5 GB / ~3.3 GB | HAI-DEF Terms [CAN-KIEM-CHUNG]; retain when specialized 2D/3D MedSigLIP vision beats general encoder |
| Baichuan-M2-32B | Clinical Text Reasoning | 32.8B dense (Qwen2.5-32B) | ~66 GB / ~20.5 GB | Apache 2.0; INT4 fits 1x RTX 4090 (24 GB); self-reported HealthBench scores require local validation |
| Baichuan-M3-235B | Proactive Clinical Inquiry | 235B / 22B active MoE | ~470 GB / ~144 GB (FP8 ~235 GB) | Apache 2.0; multi-GPU node (2-4x 80 GB INT4/FP8 or 8x H20/H100 BF16) |
| Lingshu-32B | Medical Multimodal VQA | 32.5B dense VLM | ~65 GB / ~20 GB | Open weights; verify license tag before commercial packaging |

Note on generalization: Do not assume a medical-tagged model always outperforms a generalist baseline. Always benchmark candidates against a strong general open model (with lightweight LoRA or RAG grounding) on local de-identified clinical cases, especially for Vietnamese terminology and diacritic robustness.

## Hard production serving rules

1. **Never use Ollama in multi-user hospital production**: Ollama defaults to single-request concurrency and can drop over 50x behind GPU servers under 50 concurrent requests (median TTFT exceeding 6 minutes on hybrid 27B models). Restrict Ollama and llama.cpp to single-user laptops or local dev testing.
2. **Standardize production GPU serving on SGLang or vLLM**:
- Prefer `SGLang` (RadixAttention) for prefix-heavy clinical agents, repeated EHR context, and structured outputs (`--kv-cache-dtype fp8_e5m2`, `--mem-fraction-static 0.88`).
- Prefer `vLLM` (PagedAttention) for broad ecosystem support (`--enable-prefix-caching`, `--kv-cache-dtype fp8`).
- Remember: active parameters in MoE models do NOT reduce weight memory in VRAM; all total parameters must still reside in GPU memory.
3. **Separate Radiology and Pathology GPU infrastructure**:
- Radiology AI is latency-bound: deploy dedicated PACS-adjacent nodes with NVIDIA Triton Inference Server and TensorRT.
- Digital Pathology WSI is memory- and storage-bound: require at least 80 GB VRAM per GPU at 40x magnification (e.g., H100/H200/B200) and plan archival storage (~100 TB/year for 30,000 slides/year). Smaller patch encoders (22M-86M) often match giant encoders on WSI-level classification/survival while avoiding MIL overfitting and running 8-16x faster.

## Deterministic sizing and config audit script

Run the pure-stdlib estimator and config auditor before approving any clinical inference deployment:

```sh
python packs/clinical-ai-ml/skills/onprem-clinical-inference-sizing/scripts/estimate_vram_kv.py \
  --preset baichuan-m2-32b --quant int4 --kv-dtype fp8 \
  --context-length 32768 --concurrency 16 --gpu-vram-gb 80 --gpu-count 2

python packs/clinical-ai-ml/skills/onprem-clinical-inference-sizing/scripts/estimate_vram_kv.py \
  --check-config path/to/docker-compose.yml

# Edge 4 GB VRAM (Windows WDDM 3.30 GiB ceiling, llama-server port 9931)
python packs/clinical-ai-ml/skills/onprem-clinical-inference-sizing/scripts/estimate_vram_kv.py \
  --edge-4gb-wddm --preset gemma-4-e2b --ple-cpu-offload --kv-k-type q8_0 --kv-v-type q4_0
```

---
name: monai-deploy-map-pipeline
description: >-
  Package 3D medical imaging models (Merlin, MedSAM 2, VISTA-3D, Auto3DSeg) into MONAI Application Packages (MAP) with PACS integration and DICOM-SEG/DICOM-SR outputs. Dùng khi đóng gói mô hình chẩn đoán hình ảnh 3D thành MONAI Application Package (MAP) tích hợp PACS và xuất DICOM-SEG/DICOM-SR.
---

# MONAI Deploy App SDK & Clinical Imaging MAP Pipeline

## When to use

- Turning a trained PyTorch/MONAI imaging model into a reproducible clinical container (MAP).
- Wiring DICOM input studies from PACS/Orthanc/mercure into automated segmentation or structured reporting outputs.
- Recording algorithm provenance inside DICOM outputs per IHE AI Results (AIR) Rev 1.1 [CAN-KIEM-CHUNG].

## Reference 3D imaging foundation backbones

- **Merlin (3D Abdominal CT VLM)**: I3D ResNet-152 (224x224x160 resampled volume) + Clinical Longformer (4,096 tokens); MIT code/weights (dataset under non-commercial AIMI DUA).
- **MedSAM 2**: SAM2.1-Tiny + memory attention for 3D NIfTI volumes and medical video (ultrasound, endoscopy); open-source weights and 3D Slicer plugin.
- **VISTA-3D & Auto3DSeg (MONAI Core, Apache 2.0)**: Unified 127-class automatic 3D CT segmentation plus interactive zero-shot point editing; supports TensorRT export (`trt_compile`).
- **Digital Pathology (Prov-GigaPath + Flash, TITAN + CONCH v1.5)**: Tile encoder + slide aggregator; verify license tag before commercial use (TITAN removes public caption decoder to prevent PHI leakage).

## Standard 5-operator MAP graph

Compose every clinical imaging app around explicit MONAI Deploy App SDK operators:

1. `DICOMDataLoaderOperator`: ingests study folder into `List[DICOMStudy]`.
2. `DICOMSeriesSelectorOperator`: applies declarative JSON selection rules (Modality, SeriesDescription, SliceThickness) to pick target series cleanly.
3. `DICOMSeriesToVolumeOperator`: converts selected DICOM series into 3D `Image` volume with spatial affine metadata intact.
4. `MonaiBundleInferenceOperator` (or custom `InferenceOperator` calling Triton): executes sliding-window inference under pinned pre/post transforms.
5. Output writers (never write burned-in pixel overlays as the only output):
- `DICOMSegmentationWriterOperator` for volumetric masks (`DICOM-SEG`, setting `omit_empty_frames=True` and explicit `SegmentDescription` codes).
- `DICOMTextSRWriterOperator` for quantitative measurements and structured findings (`DICOM-SR`).

## Mandatory IHE AIR Rev 1.1 provenance (`ModelInfo`)

Populate `ModelInfo(creator, name, version, uid)` on every writer operator so outputs populate DICOM Contributing Equipment Sequence `(0018,A001)`:

- `Manufacturer (0008,0070)`
- `Manufacturer's Model Name (0008,1090)`
- `Software Versions (0018,1020)`
- `Device UID (0018,1002)` - must be updated every time model weights are retrained or modified.

## Packaging and hospital integration workflow

1. Pin runtime resources and IHE AIR metadata in `assets/map_manifest.yaml` (bundled with this skill).
2. Package deterministically via CLI:
`monai-deploy package my_app -m ./models -c my_app/app.yaml -t org/my-map:1.0.0 --platform x86_64`
3. Smoke-test locally with `monai-deploy run -i ./input -o ./output <image>` on de-identified DICOM studies (e.g., TCIA via Orthanc TCIA plugin).
4. Route production studies asynchronously via `mercure` or MONAI Informatics Gateway into Kubernetes/Triton; push `DICOM-SEG` and `DICOM-SR` back via `STOW-RS` (handling HTTP 202 partial success) for radiologist review in OHIF v3.
5. Run in shadow mode first to establish local baseline before enabling clinical display (`docs/rules/12-clinical-ai-safety.md`).

6. Validate manifests before packaging with `python packs/clinical-ai-ml/skills/monai-deploy-map-pipeline/scripts/validate_map_manifest.py assets/map_manifest.yaml`.

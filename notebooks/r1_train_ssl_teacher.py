"""
notebooks/r1_train_ssl_teacher.py — Hahlou v2 R1 GPU Training, Distillation & Export.

Run on Kaggle (T4/P100 GPU) or Google Colab (T4/L4/A100 GPU):

    python notebooks/r1_train_ssl_teacher.py \\
        --train-dir /kaggle/input/hahlou-r1/train \\
        --val-dir eval_audio_val \\
        --test-dir eval_audio \\
        --model-id facebook/wav2vec2-xls-r-300m \\
        --head nes2net \\
        --use-grl \\
        --distill \\
        --export-onnx \\
        --out-dir artifacts/r1_xlsr_nes2net

Features matching docs/v2/R1_MODEL_RESEARCH_PLAN.md:
  1. Hard CUDA check (refuses silent CPU runs unless --allow-cpu-smoke is passed).
  2. Learnable softmax weighted sum across ALL SSL transformer hidden layers.
  3. Pluggable anti-spoofing heads: ``aasist2``, ``nes2net``, ``conformer_tcm``.
  4. Optional Gradient Reversal Layer (GRL) auxiliary regime-invariance head.
  5. Online RawBoost + G.711 mu-law/A-law + PLC + reverb + lead-in + optional ffmpeg codecs.
  6. Two-stage training (head warmup -> last-K layer fine-tuning w/ AMP & differential LR).
  7. Held-out validation 3-regime L2-regularized Platt calibration (calibration_v2.json).
  8. Optional teacher -> compact (<25M) causal streaming student distillation (MSE + KL).
  9. FP32 + INT8 ONNX export, latency/RTF benchmark, and automatic Go/No-Go gate report.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
from pathlib import Path
from typing import Any, Optional, Sequence

import numpy as np
import soundfile as sf

# Allow importing src.* when launched from repo root or Kaggle clone.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.autograd import Function
from torch.utils.data import DataLoader, Dataset

from src.benchmark import compute_exact_eer
from src.prepare_eval_v2 import ManifestV2Row, read_manifest, verify_disjoint_manifests
from src.r1_augment import (
    DEFAULT_SAMPLE_RATE,
    add_white_noise_snr,
    augment_waveform,
    prepend_lead_in,
    resample_audio,
    simulate_g711,
    simulate_telephony_8k,
)
from src.r1_eval_gate import (
    PredictionRecord,
    evaluate_r1_gates,
    fit_condition_aware_calibrator,
)
from src.scoring import detect_regime, estimate_highband_ratio, estimate_snr_db

REGIME_TO_ID: dict[str, int] = {
    "wideband_clean": 0,
    "narrowband_8k": 1,
    "noisy_lt18db": 2,
}


def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def resolve_device(allow_cpu_smoke: bool) -> tuple[torch.device, dict[str, Any]]:
    """Fail loudly if CUDA is unavailable unless explicitly running a CPU smoke test."""
    if torch.cuda.is_available():
        idx = torch.cuda.current_device()
        props = torch.cuda.get_device_properties(idx)
        use_bf16 = hasattr(torch.cuda, "is_bf16_supported") and torch.cuda.is_bf16_supported()
        info = {
            "device": f"cuda:{idx}",
            "gpu_name": props.name,
            "vram_gb": round(props.total_memory / (1024 ** 3), 2),
            "amp_dtype": "bfloat16" if use_bf16 else "float16",
            "torch_version": torch.__version__,
        }
        return torch.device(f"cuda:{idx}"), info
    if not allow_cpu_smoke:
        raise RuntimeError(
            "CUDA GPU not detected! On Kaggle/Colab enable a T4/P100/L4 GPU accelerator, "
            "or pass --allow-cpu-smoke strictly for tiny dry-run debugging."
        )
    return torch.device("cpu"), {
        "device": "cpu",
        "gpu_name": None,
        "vram_gb": 0.0,
        "amp_dtype": "float32",
        "torch_version": torch.__version__,
    }


# ── Dataset ───────────────────────────────────────────────────────────────


def load_wav_16k(path: Path, sr: int = DEFAULT_SAMPLE_RATE) -> np.ndarray:
    y, native_sr = sf.read(str(path), dtype="float32")
    if y.ndim > 1:
        y = y.mean(axis=1)
    if int(native_sr) != sr:
        y = resample_audio(y, int(native_sr), sr)
    return np.asarray(y, dtype=np.float32)


def crop_or_pad(y: np.ndarray, target_len: int, random_crop: bool, rng: np.random.Generator) -> np.ndarray:
    if len(y) == target_len:
        return y.astype(np.float32, copy=False)
    if len(y) > target_len:
        start = int(rng.integers(0, len(y) - target_len + 1)) if random_crop else 0
        return y[start:start + target_len].astype(np.float32, copy=False)
    out = np.zeros(target_len, dtype=np.float32)
    out[:len(y)] = y
    return out


class SpoofWaveformDataset(Dataset):
    """Manifest-driven waveform dataset with online RawBoost + telephony augmentation."""

    def __init__(
        self,
        root_dir: Path,
        rows: Sequence[ManifestV2Row],
        max_duration_s: float = 4.0,
        augment: bool = False,
        condition: str = "clean",
        p_ffmpeg_codec: float = 0.0,
        seed: int = 42,
    ) -> None:
        self.root_dir = root_dir
        self.rows = list(rows)
        self.max_len = int(DEFAULT_SAMPLE_RATE * max_duration_s)
        self.augment = augment
        self.condition = condition
        self.p_ffmpeg_codec = p_ffmpeg_codec
        self.base_seed = seed

    def __len__(self) -> int:
        return len(self.rows)

    def _apply_eval_condition(self, y: np.ndarray, rng: np.random.Generator) -> tuple[np.ndarray, int]:
        if self.condition == "telephony_8k":
            return simulate_telephony_8k(y), self.max_len
        if self.condition == "g711_mulaw_8k":
            return simulate_g711(y, variant="mulaw"), self.max_len
        if self.condition == "noise_15db":
            return add_white_noise_snr(y, snr_db=15.0, rng=rng), self.max_len
        if self.condition == "delayed_3s":
            delay_s = 3.5
            padded = prepend_lead_in(y, lead_s=delay_s, rng=rng)
            return padded, self.max_len + int(DEFAULT_SAMPLE_RATE * delay_s)
        return y, self.max_len

    def __getitem__(self, idx: int) -> dict[str, Any]:
        row = self.rows[idx]
        rng = np.random.default_rng(self.base_seed + idx * 997 + (random.randint(0, 999_999) if self.augment else 0))
        wav = load_wav_16k(self.root_dir / row.path)
        label = 1.0 if row.label.lower() in ("ai", "1", "fake", "spoof") else 0.0

        target_len = self.max_len
        if self.augment:
            wav, regime = augment_waveform(wav, rng=rng, p_ffmpeg_codec=self.p_ffmpeg_codec)
            wav = crop_or_pad(wav, self.max_len, random_crop=True, rng=rng)
            regime_id = REGIME_TO_ID.get(regime, 0)
        else:
            wav, target_len = self._apply_eval_condition(wav, rng)
            wav = crop_or_pad(wav, target_len, random_crop=False, rng=rng)
            snr_db = estimate_snr_db(wav, sr=DEFAULT_SAMPLE_RATE)
            hb = estimate_highband_ratio(wav, sr=DEFAULT_SAMPLE_RATE)
            regime_id = REGIME_TO_ID.get(detect_regime(snr_db, hb), 0)

        # Utterance-level zero-mean unit-variance normalization (replaces min-max mel).
        mean = float(np.mean(wav))
        std = float(np.std(wav))
        wav = (wav - mean) / max(std, 1e-5)

        return {
            "wav": torch.from_numpy(wav.astype(np.float32)),
            "label": torch.tensor(label, dtype=torch.float32),
            "regime_id": torch.tensor(regime_id, dtype=torch.long),
            "path": row.path,
            "language": row.language,
            "source": row.source,
            "generator": row.generator,
            "condition": self.condition,
            "regime": [k for k, v in REGIME_TO_ID.items() if v == regime_id][0],
            "is_copy_synth": "copy_synth" in row.source.lower(),
        }


def collate_waveforms(batch: list[dict[str, Any]]) -> dict[str, Any]:
    max_t = max(item["wav"].shape[0] for item in batch)
    wavs = torch.stack([
        F.pad(item["wav"], (0, max_t - item["wav"].shape[0])) for item in batch
    ])
    return {
        "wav": wavs,
        "label": torch.stack([item["label"] for item in batch]),
        "regime_id": torch.stack([item["regime_id"] for item in batch]),
        "meta": [
            {k: item[k] for k in ("path", "language", "source", "generator", "condition", "regime", "is_copy_synth")}
            for item in batch
        ],
    }


# ── Gradient Reversal & Anti-Spoofing Back-End Heads ─────────────────────


class _GradReverseFn(Function):
    @staticmethod
    def forward(ctx: Any, x: torch.Tensor, alpha: float) -> torch.Tensor:
        ctx.alpha = alpha
        return x.view_as(x)

    @staticmethod
    def backward(ctx: Any, grad_output: torch.Tensor) -> tuple[torch.Tensor, None]:
        return -ctx.alpha * grad_output, None


def grad_reverse(x: torch.Tensor, alpha: float) -> torch.Tensor:
    return _GradReverseFn.apply(x, alpha)


class AttentiveStatsPool(nn.Module):
    """Attention-weighted mean + std pooling over frame sequences ``[B, T, D]``."""

    def __init__(self, dim: int, hidden: int = 128) -> None:
        super().__init__()
        self.attn = nn.Sequential(
            nn.Linear(dim, hidden),
            nn.Tanh(),
            nn.Linear(hidden, 1),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        w = torch.softmax(self.attn(x), dim=1)
        mu = torch.sum(w * x, dim=1)
        var = torch.clamp(torch.sum(w * (x - mu.unsqueeze(1)) ** 2, dim=1), min=1e-6)
        return torch.cat([mu, torch.sqrt(var)], dim=-1)


class Nes2NetBlock(nn.Module):
    """Lightweight nested multi-scale residual block preserving SSL width."""

    def __init__(self, channels: int, scales: int = 4, kernel: int = 3, dilation: int = 1) -> None:
        super().__init__()
        assert channels % scales == 0
        self.scales = scales
        self.width = channels // scales
        pad = (kernel - 1) * dilation // 2
        self.convs = nn.ModuleList([
            nn.Sequential(
                nn.Conv1d(self.width, self.width, kernel, padding=pad, dilation=dilation, groups=self.width),
                nn.Conv1d(self.width, self.width, 1),
                nn.BatchNorm1d(self.width),
                nn.SiLU(),
            )
            for _ in range(scales - 1)
        ])
        self.proj = nn.Sequential(
            nn.Conv1d(channels, channels, 1),
            nn.BatchNorm1d(channels),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        splits = torch.chunk(x, self.scales, dim=1)
        outs = [splits[0]]
        for i, conv in enumerate(self.convs):
            inp = splits[i + 1] if i == 0 else splits[i + 1] + outs[-1]
            outs.append(conv(inp))
        return F.silu(x + self.proj(torch.cat(outs, dim=1)))


class Nes2NetHead(nn.Module):
    def __init__(self, in_dim: int, hidden_dim: int = 256, dropout: float = 0.2) -> None:
        super().__init__()
        self.in_proj = nn.Sequential(nn.Linear(in_dim, hidden_dim), nn.LayerNorm(hidden_dim), nn.SiLU())
        self.b1 = Nes2NetBlock(hidden_dim, scales=4, kernel=3, dilation=1)
        self.b2 = Nes2NetBlock(hidden_dim, scales=4, kernel=3, dilation=2)
        self.b3 = Nes2NetBlock(hidden_dim, scales=4, kernel=3, dilation=4)
        self.pool = AttentiveStatsPool(hidden_dim)
        self.emb = nn.Sequential(nn.Linear(hidden_dim * 2, hidden_dim), nn.LayerNorm(hidden_dim), nn.SiLU(), nn.Dropout(dropout))
        self.cls = nn.Linear(hidden_dim, 1)

    def forward(self, hs: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        x = self.in_proj(hs).transpose(1, 2)
        x = self.b3(self.b2(self.b1(x))).transpose(1, 2)
        emb = self.emb(self.pool(x))
        return self.cls(emb).squeeze(-1), emb


class AASIST2LiteHead(nn.Module):
    """Multi-scale conv + duration-robust attentive self-attention graph proxy."""

    def __init__(self, in_dim: int, hidden_dim: int = 256, dropout: float = 0.2) -> None:
        super().__init__()
        self.proj = nn.Sequential(nn.Linear(in_dim, hidden_dim), nn.LayerNorm(hidden_dim), nn.GELU())
        self.ms1 = nn.Conv1d(hidden_dim, hidden_dim, 3, padding=1, dilation=1)
        self.ms2 = nn.Conv1d(hidden_dim, hidden_dim, 3, padding=2, dilation=2)
        self.ms3 = nn.Conv1d(hidden_dim, hidden_dim, 3, padding=4, dilation=4)
        self.norm = nn.LayerNorm(hidden_dim)
        # Node-to-node attentive graph mixing (temporal + spectral affinity).
        self.attn = nn.MultiheadAttention(hidden_dim, num_heads=4, dropout=dropout, batch_first=True)
        self.pool = AttentiveStatsPool(hidden_dim)
        self.emb = nn.Sequential(nn.Linear(hidden_dim * 2, hidden_dim), nn.LayerNorm(hidden_dim), nn.GELU(), nn.Dropout(dropout))
        self.cls = nn.Linear(hidden_dim, 1)

    def forward(self, hs: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        x = self.proj(hs).transpose(1, 2)
        x = (self.ms1(x) + self.ms2(x) + self.ms3(x)) / 3.0
        x = self.norm(F.gelu(x).transpose(1, 2))
        g, _ = self.attn(x, x, x, need_weights=False)
        x = x + g
        emb = self.emb(self.pool(x))
        return self.cls(emb).squeeze(-1), emb


class ConformerTCMHead(nn.Module):
    """Conformer-style local conv + channel attention modulation (TCM)."""

    def __init__(self, in_dim: int, hidden_dim: int = 256, dropout: float = 0.2) -> None:
        super().__init__()
        self.proj = nn.Sequential(nn.Linear(in_dim, hidden_dim), nn.LayerNorm(hidden_dim))
        self.ffn1 = nn.Sequential(nn.Linear(hidden_dim, hidden_dim * 2), nn.SiLU(), nn.Dropout(dropout), nn.Linear(hidden_dim * 2, hidden_dim))
        self.mhsa_norm = nn.LayerNorm(hidden_dim)
        self.mhsa = nn.MultiheadAttention(hidden_dim, num_heads=4, dropout=dropout, batch_first=True)
        self.conv_mod = nn.Sequential(
            nn.Conv1d(hidden_dim, hidden_dim * 2, 1),
            nn.GLU(dim=1),
            nn.Conv1d(hidden_dim, hidden_dim, 15, padding=7, groups=hidden_dim),
            nn.BatchNorm1d(hidden_dim),
            nn.SiLU(),
            nn.Conv1d(hidden_dim, hidden_dim, 1),
        )
        # Squeeze-and-excitation style channel modulation.
        self.tcm_se = nn.Sequential(nn.Linear(hidden_dim, hidden_dim // 4), nn.SiLU(), nn.Linear(hidden_dim // 4, hidden_dim), nn.Sigmoid())
        self.pool = AttentiveStatsPool(hidden_dim)
        self.emb = nn.Sequential(nn.Linear(hidden_dim * 2, hidden_dim), nn.LayerNorm(hidden_dim), nn.SiLU(), nn.Dropout(dropout))
        self.cls = nn.Linear(hidden_dim, 1)

    def forward(self, hs: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        x = self.proj(hs)
        x = x + 0.5 * self.ffn1(x)
        xn = self.mhsa_norm(x)
        att, _ = self.mhsa(xn, xn, xn, need_weights=False)
        x = x + att
        xc = self.conv_mod(x.transpose(1, 2)).transpose(1, 2)
        gate = self.tcm_se(xc.mean(dim=1, keepdim=True))
        x = x + xc * gate
        emb = self.emb(self.pool(x))
        return self.cls(emb).squeeze(-1), emb


class SSLTeacherModel(nn.Module):
    """Multi-layer weighted-sum SSL front-end + pluggable anti-spoofing head + GRL."""

    def __init__(
        self,
        model_id: str,
        head_type: str = "nes2net",
        hidden_dim: int = 256,
        use_grl: bool = True,
        n_regimes: int = 3,
    ) -> None:
        super().__init__()
        from transformers import AutoConfig, AutoModel

        cfg = AutoConfig.from_pretrained(model_id, output_hidden_states=True)
        self.ssl = AutoModel.from_pretrained(model_id, config=cfg)
        n_layers = int(getattr(cfg, "num_hidden_layers", 12)) + 1
        d_model = int(getattr(cfg, "hidden_size", 768))
        self.layer_weights = nn.Parameter(torch.zeros(n_layers))

        if head_type == "nes2net":
            self.head: nn.Module = Nes2NetHead(d_model, hidden_dim=hidden_dim)
        elif head_type == "aasist2":
            self.head = AASIST2LiteHead(d_model, hidden_dim=hidden_dim)
        elif head_type == "conformer_tcm":
            self.head = ConformerTCMHead(d_model, hidden_dim=hidden_dim)
        else:
            raise ValueError(f"Unsupported head_type '{head_type}'.")

        self.use_grl = use_grl
        self.grl_head = nn.Sequential(
            nn.Linear(hidden_dim, hidden_dim // 2),
            nn.ReLU(),
            nn.Linear(hidden_dim // 2, n_regimes),
        ) if use_grl else None

    def set_backbone_trainable_layers(self, last_k: int) -> None:
        for p in self.ssl.parameters():
            p.requires_grad = False
        if last_k <= 0:
            return
        # Handle Wav2Vec2 / WavLM encoder.layers layout.
        encoder = getattr(self.ssl, "encoder", None)
        layers = getattr(encoder, "layers", None) if encoder is not None else None
        if layers is not None:
            for layer in list(layers)[-last_k:]:
                for p in layer.parameters():
                    p.requires_grad = True
            norm = getattr(encoder, "layer_norm", None)
            if norm is not None:
                for p in norm.parameters():
                    p.requires_grad = True

    def forward(self, wav: torch.Tensor, grl_alpha: float = 0.0) -> tuple[torch.Tensor, torch.Tensor, Optional[torch.Tensor]]:
        out = self.ssl(wav, output_hidden_states=True)
        hs = torch.stack(list(out.hidden_states), dim=0)  # [L, B, T, D]
        w = torch.softmax(self.layer_weights, dim=0).view(-1, 1, 1, 1)
        fused = torch.sum(hs * w, dim=0)
        logit, emb = self.head(fused)
        regime_logits = self.grl_head(grad_reverse(emb, grl_alpha)) if self.grl_head is not None else None
        return logit, emb, regime_logits


# ── Compact (<25M) Causal Streaming Student for Distillation ──────────────


class StreamingSpoofStudent(nn.Module):
    """
    Lightweight raw-waveform CNN + causal GRU student (<5M params) suited for
    CPU/edge ONNX INT8 serving (``<= 100 ms`` p95 on 3 s audio).
    """

    def __init__(self, teacher_emb_dim: int = 256, width: int = 128) -> None:
        super().__init__()
        self.frontend = nn.Sequential(
            nn.Conv1d(1, 32, kernel_size=80, stride=16, padding=32),
            nn.BatchNorm1d(32),
            nn.SiLU(),
            nn.Conv1d(32, 64, kernel_size=15, stride=4, padding=7),
            nn.BatchNorm1d(64),
            nn.SiLU(),
            nn.Conv1d(64, width, kernel_size=7, stride=4, padding=3),
            nn.BatchNorm1d(width),
            nn.SiLU(),
            nn.Conv1d(width, width, kernel_size=5, stride=2, padding=2),
            nn.BatchNorm1d(width),
            nn.SiLU(),
        )
        # Unidirectional (causal) GRU so streaming states carry forward cleanly.
        self.gru = nn.GRU(width, width, num_layers=2, batch_first=True, bidirectional=False, dropout=0.15)
        self.emb_proj = nn.Sequential(nn.Linear(width, teacher_emb_dim), nn.LayerNorm(teacher_emb_dim), nn.SiLU())
        self.cls = nn.Linear(teacher_emb_dim, 1)

    def forward(self, wav: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        x = self.frontend(wav.unsqueeze(1)).transpose(1, 2)
        h, _ = self.gru(x)
        pooled = h[:, -1, :] * 0.5 + h.mean(dim=1) * 0.5
        emb = self.emb_proj(pooled)
        return self.cls(emb).squeeze(-1), emb


# ── Evaluation, Calibration & Export Helpers ──────────────────────────────


@torch.no_grad()
def predict_loader(
    model: nn.Module,
    loader: DataLoader,
    device: torch.device,
    amp_dtype: torch.dtype,
    is_student: bool = False,
) -> list[dict[str, Any]]:
    model.eval()
    rows: list[dict[str, Any]] = []
    use_amp = device.type == "cuda" and amp_dtype != torch.float32
    for batch in loader:
        wav = batch["wav"].to(device, non_blocking=True)
        labels = batch["label"].cpu().numpy()
        with torch.amp.autocast("cuda", dtype=amp_dtype, enabled=use_amp):
            if is_student:
                logits, _ = model(wav)
            else:
                logits, _, _ = model(wav, grl_alpha=0.0)
        probs = torch.sigmoid(logits.float()).cpu().numpy()
        for p, y, meta in zip(probs, labels, batch["meta"]):
            rows.append({
                "raw_prob": float(p),
                "label": int(round(float(y))),
                **meta,
            })
    return rows


def to_gate_records(
    preds: Sequence[dict[str, Any]],
    calibrator: Any = None,
    holdout_generator: str = "",
) -> list[PredictionRecord]:
    out: list[PredictionRecord] = []
    for p in preds:
        score = calibrator.apply(p["raw_prob"], regime=p["regime"]) if calibrator is not None else p["raw_prob"]
        out.append(
            PredictionRecord(
                path=p["path"],
                label=int(p["label"]),
                condition=p["condition"],
                score=float(score),
                language=p["language"],
                source=p["source"],
                generator=p["generator"],
                regime=p["regime"],
                is_copy_synth=bool(p.get("is_copy_synth", False)),
                is_unseen_generator=bool(holdout_generator and p["generator"] == holdout_generator),
            )
        )
    return out


def export_student_onnx_and_benchmark(
    student: StreamingSpoofStudent,
    out_dir: Path,
    test_rows: Sequence[ManifestV2Row],
    test_dir: Path,
    calibrator: Any,
    holdout_generator: str = "",
) -> tuple[Path, Path, list[PredictionRecord], list[PredictionRecord]]:
    """Export FP32 + dynamic INT8 ONNX student and benchmark CPU latency/RTF."""
    import onnxruntime as ort
    from onnxruntime.quantization import QuantType, quantize_dynamic

    student_cpu = student.cpu().eval()
    fp32_path = out_dir / "hahlou_v2.onnx"
    int8_path = out_dir / "hahlou_v2_int8.onnx"
    dummy = torch.zeros(1, DEFAULT_SAMPLE_RATE * 3, dtype=torch.float32)

    class _OnnxWrapper(nn.Module):
        def __init__(self, net: StreamingSpoofStudent) -> None:
            super().__init__()
            self.net = net

        def forward(self, wav: torch.Tensor) -> torch.Tensor:
            logit, _ = self.net(wav)
            return torch.sigmoid(logit).unsqueeze(-1)

    import inspect

    export_kwargs: dict[str, Any] = {
        "input_names": ["waveform"],
        "output_names": ["prob_ai"],
        "dynamic_axes": {"waveform": {0: "batch", 1: "samples"}, "prob_ai": {0: "batch"}},
        "opset_version": 17,
    }
    if "dynamo" in inspect.signature(torch.onnx.export).parameters:
        export_kwargs["dynamo"] = False
    torch.onnx.export(_OnnxWrapper(student_cpu), dummy, str(fp32_path), **export_kwargs)
    try:
        quantize_dynamic(
            str(fp32_path),
            str(int8_path),
            weight_type=QuantType.QInt8,
            op_types_to_quantize=["MatMul", "Gemm"],
        )
    except Exception:
        quantize_dynamic(str(fp32_path), str(int8_path), weight_type=QuantType.QUInt8)

    def _eval_onnx(onnx_path: Path) -> list[PredictionRecord]:
        sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
        inp_name = sess.get_inputs()[0].name
        # Warmup
        for _ in range(3):
            sess.run(None, {inp_name: np.zeros((1, DEFAULT_SAMPLE_RATE * 3), dtype=np.float32)})
        recs: list[PredictionRecord] = []
        rng = np.random.default_rng(42)
        for cond in ("clean", "telephony_8k", "noise_15db", "delayed_3s"):
            for r in test_rows:
                w = load_wav_16k(test_dir / r.path)
                if cond == "telephony_8k":
                    w = simulate_telephony_8k(w)
                elif cond == "noise_15db":
                    w = add_white_noise_snr(w, 15.0, rng)
                if cond == "delayed_3s":
                    delay_s = 3.5
                    w = prepend_lead_in(w, lead_s=delay_s, rng=rng)
                    target_len = DEFAULT_SAMPLE_RATE * 4 + int(DEFAULT_SAMPLE_RATE * delay_s)
                else:
                    target_len = DEFAULT_SAMPLE_RATE * 4
                w = crop_or_pad(w, target_len, random_crop=False, rng=rng)
                mean, std = float(np.mean(w)), float(np.std(w))
                w = ((w - mean) / max(std, 1e-5))[None, :].astype(np.float32)
                t0 = time.perf_counter()
                raw_p = float(np.asarray(sess.run(None, {inp_name: w})[0]).flatten()[0])
                ms = (time.perf_counter() - t0) * 1000.0
                dur_s = w.shape[1] / float(DEFAULT_SAMPLE_RATE)
                snr_db = estimate_snr_db(w[0], sr=DEFAULT_SAMPLE_RATE)
                hb = estimate_highband_ratio(w[0], sr=DEFAULT_SAMPLE_RATE)
                regime = detect_regime(snr_db, hb)
                score = calibrator.apply(raw_p, regime=regime) if calibrator is not None else raw_p
                recs.append(
                    PredictionRecord(
                        path=r.path,
                        label=1 if r.label.lower() in ("ai", "1", "fake") else 0,
                        condition=cond,
                        score=float(score),
                        language=r.language,
                        source=r.source,
                        generator=r.generator,
                        total_ms=ms,
                        rtf=(ms / 1000.0) / max(dur_s, 1e-3),
                        regime=regime,
                        is_copy_synth="copy_synth" in r.source.lower(),
                        is_unseen_generator=bool(holdout_generator and r.generator == holdout_generator),
                    )
                )
        return recs

    fp32_recs = _eval_onnx(fp32_path)
    int8_recs = _eval_onnx(int8_path)
    return fp32_path, int8_path, fp32_recs, int8_recs


# ── Main Training Orchestration ───────────────────────────────────────────


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Hahlou R1 SSL Teacher Training, Distillation & Export")
    p.add_argument("--train-dir", required=True)
    p.add_argument("--val-dir", default="eval_audio_val")
    p.add_argument("--test-dir", default="eval_audio")
    p.add_argument("--model-id", default="facebook/wav2vec2-xls-r-300m")
    p.add_argument("--head", choices=["aasist2", "nes2net", "conformer_tcm"], default="nes2net")
    p.add_argument("--hidden-dim", type=int, default=256)
    p.add_argument("--epochs-warmup", type=int, default=3)
    p.add_argument("--epochs-finetune", type=int, default=8)
    p.add_argument("--unfreeze-layers", type=int, default=6)
    p.add_argument("--batch-size", type=int, default=8)
    p.add_argument("--max-duration-s", type=float, default=4.0)
    p.add_argument("--lr-head", type=float, default=3e-4)
    p.add_argument("--lr-backbone", type=float, default=1e-5)
    p.add_argument("--use-grl", action="store_true")
    p.add_argument("--grl-weight", type=float, default=0.1)
    p.add_argument("--holdout-generator", default="", help="Exclude this generator from train for open-set eval.")
    p.add_argument("--p-ffmpeg-codec", type=float, default=0.0)
    p.add_argument("--distill", action="store_true")
    p.add_argument("--distill-epochs", type=int, default=10)
    p.add_argument("--export-onnx", action="store_true")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--out-dir", default="artifacts/r1_run")
    p.add_argument("--allow-cpu-smoke", action="store_true")
    args = p.parse_args(argv)

    set_seed(args.seed)
    device, hw = resolve_device(args.allow_cpu_smoke)
    amp_dtype = torch.bfloat16 if hw["amp_dtype"] == "bfloat16" else (
        torch.float16 if hw["amp_dtype"] == "float16" else torch.float32
    )
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"[R1] Hardware: {json.dumps(hw)}")

    # Leakage verification across train / val / test.
    audit = verify_disjoint_manifests([args.train_dir, args.val_dir, args.test_dir])
    (out_dir / "leakage_audit.json").write_text(json.dumps(audit, indent=2), encoding="utf-8")
    if not audit["is_disjoint"]:
        raise RuntimeError(f"Data leakage detected across splits! See {out_dir / 'leakage_audit.json'}")

    train_dir, val_dir, test_dir = Path(args.train_dir), Path(args.val_dir), Path(args.test_dir)
    train_rows = read_manifest(train_dir / ("manifest_v2.csv" if (train_dir / "manifest_v2.csv").is_file() else "manifest.csv"))
    val_rows = read_manifest(val_dir / ("manifest_v2.csv" if (val_dir / "manifest_v2.csv").is_file() else "manifest.csv"))
    test_rows = read_manifest(test_dir / ("manifest_v2.csv" if (test_dir / "manifest_v2.csv").is_file() else "manifest.csv"))
    if args.holdout_generator:
        before = len(train_rows)
        train_rows = [r for r in train_rows if r.generator != args.holdout_generator]
        print(f"[R1] Leave-one-generator-out '{args.holdout_generator}': {before} -> {len(train_rows)} train rows")

    train_ds = SpoofWaveformDataset(
        train_dir, train_rows, max_duration_s=args.max_duration_s,
        augment=True, p_ffmpeg_codec=args.p_ffmpeg_codec, seed=args.seed,
    )
    train_loader = DataLoader(train_ds, batch_size=args.batch_size, shuffle=True, collate_fn=collate_waveforms, num_workers=2)
    eval_conds = ("clean", "telephony_8k", "noise_15db", "delayed_3s")
    val_loaders = {
        c: DataLoader(
            SpoofWaveformDataset(val_dir, val_rows, max_duration_s=args.max_duration_s, augment=False, condition=c, seed=args.seed),
            batch_size=args.batch_size, shuffle=False, collate_fn=collate_waveforms, num_workers=2,
        )
        for c in eval_conds
    }
    test_loaders = {
        c: DataLoader(
            SpoofWaveformDataset(test_dir, test_rows, max_duration_s=args.max_duration_s, augment=False, condition=c, seed=args.seed),
            batch_size=args.batch_size, shuffle=False, collate_fn=collate_waveforms, num_workers=2,
        )
        for c in eval_conds
    }

    model = SSLTeacherModel(args.model_id, head_type=args.head, hidden_dim=args.hidden_dim, use_grl=args.use_grl).to(device)
    scaler = torch.amp.GradScaler("cuda", enabled=(device.type == "cuda" and amp_dtype == torch.float16))
    bce = nn.BCEWithLogitsLoss()
    ce = nn.CrossEntropyLoss()

    total_epochs = args.epochs_warmup + args.epochs_finetune
    best_eer = 1.0
    best_ckpt = out_dir / "teacher_best.pt"

    for epoch in range(total_epochs):
        is_finetune = epoch >= args.epochs_warmup
        if epoch == 0:
            model.set_backbone_trainable_layers(0)
            optimizer = torch.optim.AdamW(filter(lambda p: p.requires_grad, model.parameters()), lr=args.lr_head, weight_decay=1e-4)
        elif epoch == args.epochs_warmup:
            model.set_backbone_trainable_layers(args.unfreeze_layers)
            ssl_params = [p for n, p in model.named_parameters() if n.startswith("ssl.") and p.requires_grad]
            head_params = [p for n, p in model.named_parameters() if not n.startswith("ssl.") and p.requires_grad]
            optimizer = torch.optim.AdamW(
                [{"params": ssl_params, "lr": args.lr_backbone}, {"params": head_params, "lr": args.lr_head * 0.35}],
                weight_decay=1e-4,
            )
            print(f"[R1] Epoch {epoch + 1}: unfroze last {args.unfreeze_layers} SSL layers.")

        model.train()
        prog = float(epoch + 1) / max(total_epochs, 1)
        grl_alpha = 2.0 / (1.0 + math.exp(-10.0 * prog)) - 1.0
        loss_sum = 0.0
        for batch in train_loader:
            wav = batch["wav"].to(device, non_blocking=True)
            y = batch["label"].to(device, non_blocking=True)
            reg = batch["regime_id"].to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            with torch.amp.autocast("cuda", dtype=amp_dtype, enabled=(device.type == "cuda" and amp_dtype != torch.float32)):
                logit, _, reg_logits = model(wav, grl_alpha=grl_alpha if args.use_grl else 0.0)
                loss = bce(logit, y)
                if args.use_grl and reg_logits is not None:
                    loss = loss + args.grl_weight * ce(reg_logits, reg)
            scaler.scale(loss).backward()
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(optimizer)
            scaler.update()
            loss_sum += float(loss.item())

        val_eers: dict[str, float] = {}
        for c in ("clean", "telephony_8k", "noise_15db"):
            vp = predict_loader(model, val_loaders[c], device, amp_dtype)
            eer, _ = compute_exact_eer(
                np.array([x["label"] for x in vp], dtype=np.int32),
                np.array([x["raw_prob"] for x in vp], dtype=np.float64),
            )
            val_eers[c] = eer
        macro_eer = float(np.mean(list(val_eers.values())))
        stage = "FT" if is_finetune else "WU"
        print(
            f"[R1 {stage}] Epoch {epoch + 1}/{total_epochs} | loss={loss_sum / max(len(train_loader), 1):.4f} "
            f"| val EER clean={val_eers['clean'] * 100:.2f}% tel={val_eers['telephony_8k'] * 100:.2f}% "
            f"noise={val_eers['noise_15db'] * 100:.2f}% (macro={macro_eer * 100:.2f}%)"
        )
        if macro_eer <= best_eer:
            best_eer = macro_eer
            torch.save(model.state_dict(), best_ckpt)

    model.load_state_dict(torch.load(best_ckpt, map_location=device, weights_only=True))

    # Fit 3-regime condition-aware Platt calibrator strictly on held-out val logits.
    val_all: list[dict[str, Any]] = []
    for c in eval_conds:
        val_all.extend(predict_loader(model, val_loaders[c], device, amp_dtype))
    cal = fit_condition_aware_calibrator(
        [x["raw_prob"] for x in val_all],
        [x["label"] for x in val_all],
        [x["regime"] for x in val_all],
        scoring_mode=f"ssl_{args.head}",
        metadata={"model_id": args.model_id, "head": args.head, "hardware": hw},
    )
    cal_path = out_dir / "calibration_v2.json"
    cal.save(cal_path)

    test_all: list[dict[str, Any]] = []
    for c in eval_conds:
        test_all.extend(predict_loader(model, test_loaders[c], device, amp_dtype))
    teacher_report = evaluate_r1_gates(
        to_gate_records(test_all, cal, holdout_generator=args.holdout_generator),
        profile="teacher",
    )
    (out_dir / "teacher_gate_report.md").write_text(
        teacher_report.to_markdown(title=f"R1 Teacher Gate — {args.model_id} + {args.head}"),
        encoding="utf-8",
    )
    summary: dict[str, Any] = {
        "hardware": hw,
        "args": vars(args),
        "best_val_macro_eer": round(best_eer, 6),
        "teacher_decision": teacher_report.overall_status,
        "teacher_slices": teacher_report.slices,
        "calibration_path": str(cal_path),
    }

    if args.distill:
        student = StreamingSpoofStudent(teacher_emb_dim=args.hidden_dim).to(device)
        opt_s = torch.optim.AdamW(student.parameters(), lr=5e-4, weight_decay=1e-4)
        temp = 2.0
        model.eval()
        for ep in range(args.distill_epochs):
            student.train()
            s_loss = 0.0
            for batch in train_loader:
                wav = batch["wav"].to(device, non_blocking=True)
                y = batch["label"].to(device, non_blocking=True)
                with torch.no_grad():
                    t_logit, t_emb, _ = model(wav, grl_alpha=0.0)
                s_logit, s_emb = student(wav)
                # Soft logit distillation + hidden feature matching + hard BCE.
                kd = F.binary_cross_entropy_with_logits(s_logit / temp, torch.sigmoid(t_logit / temp)) * (temp * temp)
                fm = F.mse_loss(s_emb, t_emb)
                ce_hard = bce(s_logit, y)
                loss = 0.5 * kd + 0.3 * fm + 0.2 * ce_hard
                opt_s.zero_grad(set_to_none=True)
                loss.backward()
                torch.nn.utils.clip_grad_norm_(student.parameters(), 1.0)
                opt_s.step()
                s_loss += float(loss.item())
            print(f"[R1 Distill] Epoch {ep + 1}/{args.distill_epochs} | loss={s_loss / max(len(train_loader), 1):.4f}")
        torch.save(student.state_dict(), out_dir / "student_best.pt")

        # Fit student calibrator strictly on held-out val logits.
        s_val: list[dict[str, Any]] = []
        for c in eval_conds:
            s_val.extend(predict_loader(student, val_loaders[c], device, amp_dtype, is_student=True))
        s_cal = fit_condition_aware_calibrator(
            [x["raw_prob"] for x in s_val],
            [x["label"] for x in s_val],
            [x["regime"] for x in s_val],
            scoring_mode="student_causal_gru",
        )
        s_cal.save(out_dir / "student_calibration_v2.json")

        if args.export_onnx:
            fp32_p, int8_p, fp32_recs, int8_recs = export_student_onnx_and_benchmark(
                student, out_dir, test_rows, test_dir, s_cal, holdout_generator=args.holdout_generator
            )
            prod_report = evaluate_r1_gates(int8_recs, profile="production", fp32_records=fp32_recs)
            (out_dir / "production_gate_report.md").write_text(
                prod_report.to_markdown(title="R1 Distilled INT8 Student Production Gate"),
                encoding="utf-8",
            )
            summary["onnx_fp32"] = str(fp32_p)
            summary["onnx_int8"] = str(int8_p)
            summary["production_decision"] = prod_report.overall_status
            summary["production_slices"] = prod_report.slices

    (out_dir / "r1_run_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"[R1] Done! Teacher={teacher_report.overall_status}; artifacts -> {out_dir}")
    return 0


if __name__ == "__main__":
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    raise SystemExit(main())

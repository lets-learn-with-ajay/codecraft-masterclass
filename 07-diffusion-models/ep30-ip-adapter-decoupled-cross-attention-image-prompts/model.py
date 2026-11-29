"""
Diffusion Models Masterclass - Episode 30: IP-Adapter & Decoupled Cross-Attention
Image Prompts, Style Transfer, and Decoupled Cross-Attention Math
"""

import math
import random
import unittest
from dataclasses import dataclass
from typing import List, Tuple, Optional


# ============================================================================
# Phase 1: CLIP Image Feature Projection & Token Sequence Alignment
# ============================================================================

class ImageProjectionModule:
    """
    Projects raw CLIP image embeddings into the diffusion model's cross-attention dimension:
    Input: c_img with dimension [seq_len, clip_dim] (e.g., 1024 or 1280)
    Output: Projected tokens with dimension [seq_len, model_dim] (e.g., 768 or 2048)
    """
    def __init__(self, clip_dim: int = 1024, model_dim: int = 768):
        self.clip_dim = clip_dim
        self.model_dim = model_dim
        # Deterministic projection weights
        scale = 1.0 / math.sqrt(clip_dim)
        self.weights = [
            [scale * math.cos(i * 0.1 + j * 0.05) for i in range(clip_dim)]
            for j in range(model_dim)
        ]
        self.bias = [0.0 for _ in range(model_dim)]

    def forward(self, image_tokens: List[List[float]]) -> List[List[float]]:
        """
        Projects [seq_len, clip_dim] -> [seq_len, model_dim].
        """
        seq_len = len(image_tokens)
        out = []
        for s in range(seq_len):
            token_in = image_tokens[s]
            token_out = []
            for j in range(self.model_dim):
                val = self.bias[j]
                w_row = self.weights[j]
                for i in range(self.clip_dim):
                    val += w_row[i] * token_in[i]
                token_out.append(val)
            out.append(token_out)
        return out


# ============================================================================
# Phase 2: Decoupled Cross-Attention Core Math
# ============================================================================

def softmax(vec: List[float]) -> List[float]:
    max_val = max(vec)
    exps = [math.exp(v - max_val) for v in vec]
    sum_exps = sum(exps)
    return [e / sum_exps for e in exps]


class DecoupledCrossAttention:
    """
    Decoupled Cross-Attention Layer:
    Instead of concatenating text and image tokens into a single sequence,
    IP-Adapter uses dedicated Key and Value projections for image tokens:
    1. Q = Z * W_Q (shared query from spatial latent features)
    2. Attn_text = Softmax(Q * K_text^T / sqrt(d)) * V_text
    3. Attn_img  = Softmax(Q * K_img^T / sqrt(d)) * V_img
    4. Output    = Attn_text + lambda * Attn_img
    """
    def __init__(self, model_dim: int = 64):
        self.model_dim = model_dim
        self.scale = 1.0 / math.sqrt(model_dim)

    def cross_attention(
        self,
        queries: List[List[float]],   # [N_query, d]
        keys: List[List[float]],      # [N_key, d]
        values: List[List[float]]     # [N_key, d]
    ) -> List[List[float]]:
        n_q = len(queries)
        n_k = len(keys)
        out = []

        for q_idx in range(n_q):
            q = queries[q_idx]
            # Compute dot-product attention scores
            scores = []
            for k_idx in range(n_k):
                k = keys[k_idx]
                score = sum(q[i] * k[i] for i in range(self.model_dim)) * self.scale
                scores.append(score)

            weights = softmax(scores)

            # Weighted sum over values
            attended = [0.0 for _ in range(self.model_dim)]
            for k_idx in range(n_k):
                v = values[k_idx]
                w = weights[k_idx]
                for i in range(self.model_dim):
                    attended[i] += w * v[i]
            out.append(attended)

        return out

    def forward(
        self,
        latent_q: List[List[float]],     # [N_latents, d]
        text_k: List[List[float]],       # [N_text, d]
        text_v: List[List[float]],       # [N_text, d]
        img_k: List[List[float]],        # [N_img, d]
        img_v: List[List[float]],        # [N_img, d]
        scale_lambda: float = 1.0
    ) -> List[List[float]]:
        """
        Executes decoupled dual cross-attention:
        Output = Attn_text + lambda * Attn_img
        """
        # 1. Text cross-attention (original frozen path)
        text_attn = self.cross_attention(latent_q, text_k, text_v)

        if scale_lambda == 0.0:
            return text_attn

        # 2. Image cross-attention (decoupled IP-Adapter path)
        img_attn = self.cross_attention(latent_q, img_k, img_v)

        # 3. Weighted summation
        n_latents = len(latent_q)
        output = []
        for idx in range(n_latents):
            row = [
                text_attn[idx][d] + scale_lambda * img_attn[idx][d]
                for d in range(self.model_dim)
            ]
            output.append(row)
        return output


# ============================================================================
# Phase 3: IP-Adapter Composite Wrapper & Inference Controller
# ============================================================================

class IPAdapterInferenceController:
    """
    Manages dynamic runtime conditioning:
    Allows user to modulate image prompt influence (lambda),
    supporting prompt blending, style transfer, and face consistency.
    """
    def __init__(self, decoupled_attn: DecoupledCrossAttention):
        self.decoupled_attn = decoupled_attn

    def generate_attention_weights(
        self,
        style_scale: float,
        content_scale: float
    ) -> float:
        """Computes effective conditioning multiplier lambda in [0.0, 1.5]."""
        effective = 0.6 * style_scale + 0.4 * content_scale
        return max(0.0, min(1.5, effective))


# ============================================================================
# PyTorch Reference Implementation (when torch is available)
# ============================================================================

try:
    import torch
    import torch.nn as nn
    import torch.nn.functional as F

    class PyTorchDecoupledCrossAttention(nn.Module):
        """Standard PyTorch implementation of Decoupled Cross-Attention."""
        def __init__(self, hidden_dim: int = 768, clip_dim: int = 1024):
            super().__init__()
            self.hidden_dim = hidden_dim
            # Frozen text cross-attention projections
            self.to_q = nn.Linear(hidden_dim, hidden_dim, bias=False)
            self.to_k_text = nn.Linear(hidden_dim, hidden_dim, bias=False)
            self.to_v_text = nn.Linear(hidden_dim, hidden_dim, bias=False)

            # Trainable IP-Adapter decoupled image projections
            self.to_k_img = nn.Linear(clip_dim, hidden_dim, bias=False)
            self.to_v_img = nn.Linear(clip_dim, hidden_dim, bias=False)

        def forward(
            self,
            x: torch.Tensor,
            text_tokens: torch.Tensor,
            img_tokens: torch.Tensor,
            scale_lambda: float = 1.0
        ) -> torch.Tensor:
            # x: [B, N_x, D]
            q = self.to_q(x)

            # Text Attention
            k_t = self.to_k_text(text_tokens)
            v_t = self.to_v_text(text_tokens)
            attn_text = F.scaled_dot_product_attention(q, k_t, v_t)

            if scale_lambda == 0.0:
                return attn_text

            # Image Decoupled Attention
            k_i = self.to_k_img(img_tokens)
            v_i = self.to_v_img(img_tokens)
            attn_img = F.scaled_dot_product_attention(q, k_i, v_i)

            return attn_text + scale_lambda * attn_img

except ImportError:
    torch = None


# ============================================================================
# Verification Suite & Self-Checking Unit Tests
# ============================================================================

class TestIPAdapterDecoupledAttention(unittest.TestCase):
    def setUp(self):
        self.model_dim = 16
        self.attn = DecoupledCrossAttention(model_dim=self.model_dim)
        self.proj = ImageProjectionModule(clip_dim=32, model_dim=self.model_dim)
        self.controller = IPAdapterInferenceController(self.attn)

    def test_image_projection_dimensions(self):
        """Verifies linear projection transforms clip_dim to model_dim."""
        raw_clip = [[random.uniform(-1.0, 1.0) for _ in range(32)] for _ in range(4)]
        projected = self.proj.forward(raw_clip)
        self.assertEqual(len(projected), 4)
        self.assertEqual(len(projected[0]), self.model_dim)

    def test_zero_lambda_equivalence_to_text_only(self):
        """Validates that lambda=0.0 produces identical output to pure text cross-attention."""
        q = [[random.uniform(-1.0, 1.0) for _ in range(self.model_dim)] for _ in range(2)]
        t_k = [[random.uniform(-1.0, 1.0) for _ in range(self.model_dim)] for _ in range(3)]
        t_v = [[random.uniform(-1.0, 1.0) for _ in range(self.model_dim)] for _ in range(3)]
        i_k = [[random.uniform(-1.0, 1.0) for _ in range(self.model_dim)] for _ in range(4)]
        i_v = [[random.uniform(-1.0, 1.0) for _ in range(self.model_dim)] for _ in range(4)]

        pure_text = self.attn.cross_attention(q, t_k, t_v)
        decoupled_zero = self.attn.forward(q, t_k, t_v, i_k, i_v, scale_lambda=0.0)

        for r in range(2):
            for c in range(self.model_dim):
                self.assertAlmostEqual(pure_text[r][c], decoupled_zero[r][c], places=6)

    def test_decoupled_attention_linearity(self):
        """Verifies output scales linearly with lambda parameter."""
        q = [[1.0] * self.model_dim]
        t_k = [[0.5] * self.model_dim]
        t_v = [[2.0] * self.model_dim]
        i_k = [[0.8] * self.model_dim]
        i_v = [[10.0] * self.model_dim]

        out_scale_1 = self.attn.forward(q, t_k, t_v, i_k, i_v, scale_lambda=1.0)
        out_scale_2 = self.attn.forward(q, t_k, t_v, i_k, i_v, scale_lambda=2.0)
        pure_text = self.attn.cross_attention(q, t_k, t_v)

        diff_1 = out_scale_1[0][0] - pure_text[0][0]
        diff_2 = out_scale_2[0][0] - pure_text[0][0]
        self.assertAlmostEqual(diff_2, 2.0 * diff_1, places=5)

    def test_controller_lambda_clamping(self):
        """Validates dynamic lambda scaling bounds in [0.0, 1.5]."""
        self.assertEqual(self.controller.generate_attention_weights(0.0, 0.0), 0.0)
        self.assertEqual(self.controller.generate_attention_weights(1.0, 1.0), 1.0)
        self.assertEqual(self.controller.generate_attention_weights(3.0, 3.0), 1.5)


if __name__ == "__main__":
    unittest.main(verbosity=2)

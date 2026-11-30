"""
Diffusion Models Masterclass - Episode 31: LoRA (Low-Rank Adaptation)
Rank Decomposition (Delta W = B * A), Alpha Scaling, Attention Injection & Weight Merging
"""

import math
import unittest
from typing import List, Tuple, Optional


# ============================================================================
# Phase 1: LoRA Linear Layer & Rank Decomposition Math
# ============================================================================

class LoRALinear:
    """
    Low-Rank Adaptation (LoRA) Layer:
    Decomposes weight updates Delta W into two low-rank matrices:
        W = W_0 + (alpha / r) * (B @ A)
    where:
        W_0 in R^{d_out x d_in} is frozen
        A   in R^{r x d_in}     initialized with Gaussian N(0, 1/r)
        B   in R^{d_out x r}    initialized with 0 (zero perturbation at step 0)
        r << min(d_in, d_out)   intrinsic low rank
        alpha                   constant scaling factor
    """
    def __init__(
        self,
        in_features: int,
        out_features: int,
        rank: int = 4,
        alpha: float = 16.0,
    ):
        self.in_features = in_features
        self.out_features = out_features
        self.rank = rank
        self.alpha = alpha
        self.scaling = alpha / rank if rank > 0 else 1.0

        # Base frozen weights W_0 (deterministic deterministic initialization)
        scale_w0 = 1.0 / math.sqrt(in_features)
        self.w0 = [
            [scale_w0 * math.cos(i * 0.17 + j * 0.11) for i in range(in_features)]
            for j in range(out_features)
        ]

        # LoRA Down-projection A (r x in_features)
        scale_a = 1.0 / math.sqrt(rank)
        self.lora_a = [
            [scale_a * math.sin(i * 0.19 + j * 0.23) for i in range(in_features)]
            for j in range(rank)
        ]

        # LoRA Up-projection B (out_features x r) - strictly zero-initialized
        self.lora_b = [
            [0.0 for _ in range(rank)]
            for _ in range(out_features)
        ]

        self.merged = False

    def forward(self, x: List[float]) -> List[float]:
        """
        Forward pass: y = W_0 * x + (alpha / r) * B * (A * x)
        Input:  x of shape [in_features]
        Output: y of shape [out_features]
        """
        assert len(x) == self.in_features, f"Input dim {len(x)} != {self.in_features}"

        # 1. Base frozen projection: W_0 * x
        base_out = [0.0] * self.out_features
        for j in range(self.out_features):
            row = self.w0[j]
            dot = 0.0
            for i in range(self.in_features):
                dot += row[i] * x[i]
            base_out[j] = dot

        if self.merged or self.rank == 0:
            return base_out

        # 2. LoRA Low-Rank Path: (alpha / r) * B @ (A @ x)
        # First compute intermediate bottleneck: h = A @ x  [rank]
        bottleneck = [0.0] * self.rank
        for r_idx in range(self.rank):
            row = self.lora_a[r_idx]
            dot = 0.0
            for i in range(self.in_features):
                dot += row[i] * x[i]
            bottleneck[r_idx] = dot

        # Second compute up-projection: delta = B @ h  [out_features]
        for j in range(self.out_features):
            row = self.lora_b[j]
            dot = 0.0
            for r_idx in range(self.rank):
                dot += row[r_idx] * bottleneck[r_idx]
            base_out[j] += dot * self.scaling

        return base_out

    def merge_weights(self):
        """
        Zero-Latency Inference: Adds Delta W directly into W_0:
            W_0 <- W_0 + (alpha / r) * (B @ A)
        """
        if self.merged:
            return

        for j in range(self.out_features):
            b_row = self.lora_b[j]
            for i in range(self.in_features):
                delta = 0.0
                for r_idx in range(self.rank):
                    delta += b_row[r_idx] * self.lora_a[r_idx][i]
                self.w0[j][i] += delta * self.scaling

        self.merged = True

    def unmerge_weights(self):
        """
        Restores clean base weights W_0 by subtracting Delta W.
        Allows dynamic swapping of multiple LoRA adapters.
        """
        if not self.merged:
            return

        for j in range(self.out_features):
            b_row = self.lora_b[j]
            for i in range(self.in_features):
                delta = 0.0
                for r_idx in range(self.rank):
                    delta += b_row[r_idx] * self.lora_a[r_idx][i]
                self.w0[j][i] -= delta * self.scaling

        self.merged = False


# ============================================================================
# Phase 2: Attention Projection Injection & Parameter Accounting
# ============================================================================

class LoRACrossAttentionBlock:
    """
    Simulates injection of LoRA adapters into Cross-Attention Q, K, V projections:
    Instead of fine-tuning the full 4 * d^2 parameters per attention block,
    LoRA trains only 2 * r * d parameters for each adapted projection.
    """
    def __init__(self, model_dim: int = 128, rank: int = 4, alpha: float = 8.0):
        self.model_dim = model_dim
        self.rank = rank
        self.q_proj = LoRALinear(model_dim, model_dim, rank=rank, alpha=alpha)
        self.k_proj = LoRALinear(model_dim, model_dim, rank=rank, alpha=alpha)
        self.v_proj = LoRALinear(model_dim, model_dim, rank=rank, alpha=alpha)
        self.out_proj = LoRALinear(model_dim, model_dim, rank=rank, alpha=alpha)

    def count_parameters(self) -> Tuple[int, int, float]:
        """
        Returns (base_params, trainable_lora_params, savings_ratio)
        """
        # Full linear layer params: 4 projections * (dim * dim)
        full_params = 4 * (self.model_dim * self.model_dim)
        # LoRA trainable params: 4 projections * (rank * dim + dim * rank) = 8 * rank * dim
        lora_params = 4 * (2 * self.rank * self.model_dim)
        savings = (1.0 - (lora_params / full_params)) * 100.0
        return full_params, lora_params, savings

    def forward(
        self,
        hidden_states: List[float],
        context: List[float],
    ) -> List[float]:
        q = self.q_proj.forward(hidden_states)
        k = self.k_proj.forward(context)
        v = self.v_proj.forward(context)

        # Simplified scalar-product attention for demonstration
        dot = sum(q[i] * k[i] for i in range(self.model_dim)) / math.sqrt(self.model_dim)
        attn_weight = 1.0 / (1.0 + math.exp(-dot))  # Sigmoid proxy
        attended = [v[i] * attn_weight for i in range(self.model_dim)]
        return self.out_proj.forward(attended)


# ============================================================================
# Phase 3: Dynamic Multi-LoRA Merging & Blending Engine
# ============================================================================

class MultiLoRABlender:
    """
    Dynamically blends multiple LoRA adapters at inference time:
        W_blended = W_0 + lambda_1 * Delta W_1 + lambda_2 * Delta W_2
    Enables composite conditioning (e.g. Character LoRA + Lighting LoRA).
    """
    @staticmethod
    def blend_adapters(
        base_linear: LoRALinear,
        adapter_a: LoRALinear,
        weight_a: float,
        adapter_b: LoRALinear,
        weight_b: float,
    ) -> LoRALinear:
        assert base_linear.in_features == adapter_a.in_features == adapter_b.in_features
        assert base_linear.out_features == adapter_a.out_features == adapter_b.out_features

        blended = LoRALinear(
            base_linear.in_features,
            base_linear.out_features,
            rank=0,  # Pre-merged composite
        )

        # Start with base weights
        for j in range(base_linear.out_features):
            for i in range(base_linear.in_features):
                val = base_linear.w0[j][i]

                # Add adapter A contribution
                delta_a = 0.0
                for r in range(adapter_a.rank):
                    delta_a += adapter_a.lora_b[j][r] * adapter_a.lora_a[r][i]
                val += delta_a * adapter_a.scaling * weight_a

                # Add adapter B contribution
                delta_b = 0.0
                for r in range(adapter_b.rank):
                    delta_b += adapter_b.lora_b[j][r] * adapter_b.lora_a[r][i]
                val += delta_b * adapter_b.scaling * weight_b

                blended.w0[j][i] = val

        blended.merged = True
        return blended


# ============================================================================
# Unit Tests
# ============================================================================

class TestLoRADiffusion(unittest.TestCase):
    def test_lora_initialization_zero_disturbance(self):
        """At initialization, B=0 guarantees Delta W = 0 and identical output to base model."""
        dim_in, dim_out, rank = 16, 16, 4
        layer = LoRALinear(dim_in, dim_out, rank=rank, alpha=8.0)
        x = [1.0] * dim_in

        # Output with LoRA active
        out_lora = layer.forward(x)

        # Base output directly
        base_out = [
            sum(layer.w0[j][i] * x[i] for i in range(dim_in))
            for j in range(dim_out)
        ]

        for a, b in zip(out_lora, base_out):
            self.assertAlmostEqual(a, b, places=6)

    def test_lora_rank_decomposition_forward(self):
        """Simulate trained weights in B and confirm Delta W modulates output."""
        dim_in, dim_out, rank = 8, 8, 2
        layer = LoRALinear(dim_in, dim_out, rank=rank, alpha=4.0)
        # Inject non-zero trained weights into B
        layer.lora_b[0][0] = 0.5
        layer.lora_b[1][1] = 0.25

        x = [1.0] * dim_in
        out = layer.forward(x)

        # Base output without LoRA
        base_out = [
            sum(layer.w0[j][i] * x[i] for i in range(dim_in))
            for j in range(dim_out)
        ]

        # Verify output changed
        self.assertNotEqual(out[0], base_out[0])
        self.assertNotEqual(out[1], base_out[1])

    def test_weight_merging_numerical_equivalence(self):
        """Merging Delta W directly into W_0 produces identical forward outputs with 0 latency."""
        dim_in, dim_out, rank = 12, 12, 4
        layer = LoRALinear(dim_in, dim_out, rank=rank, alpha=8.0)
        # Populate B with weights
        for j in range(dim_out):
            for r in range(rank):
                layer.lora_b[j][r] = 0.1 * (j + r + 1)

        x = [0.5] * dim_in
        out_unmerged = layer.forward(x)

        layer.merge_weights()
        self.assertTrue(layer.merged)
        out_merged = layer.forward(x)

        for u, m in zip(out_unmerged, out_merged):
            self.assertAlmostEqual(u, m, places=5)

        # Unmerge and verify equality restored
        layer.unmerge_weights()
        self.assertFalse(layer.merged)
        out_restored = layer.forward(x)
        for u, r in zip(out_unmerged, out_restored):
            self.assertAlmostEqual(u, r, places=5)

    def test_parameter_efficiency_ratio(self):
        """Assert >90% parameter savings for standard attention dimensions."""
        block = LoRACrossAttentionBlock(model_dim=256, rank=4, alpha=16.0)
        full_params, lora_params, savings = block.count_parameters()

        # full = 4 * 256^2 = 262,144
        # lora = 4 * 2 * 4 * 256 = 8,192
        # savings = (1 - 8192/262144) * 100 = 96.875%
        self.assertEqual(full_params, 262144)
        self.assertEqual(lora_params, 8192)
        self.assertGreater(savings, 96.0)


if __name__ == "__main__":
    unittest.main()

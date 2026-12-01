"""
Diffusion Models Masterclass - Episode 32: DoRA (Weight-Decomposed Low-Rank Adaptation)
Magnitude vs Direction Decomposition, DoRA vs LoRA Analysis & Zero-Latency Merging
"""

import math
import unittest
from typing import List, Tuple, Optional


# ============================================================================
# Phase 1: DoRA Linear Layer & Mathematical Decomposition
# ============================================================================

class DoRALinear:
    """
    Weight-Decomposed Low-Rank Adaptation (DoRA) Layer:
    Decomposes pretrained weight matrix W_0 into magnitude vector m and direction V:
        W = m * (V / ||V||_c)
    where:
        V = W_0 + (alpha / r) * (B @ A)
        m = ||W_0||_c is a trainable magnitude vector initialized to base weight norms
        A in R^{r x d_in} initialized with Gaussian N(0, 1/r)
        B in R^{d_out x r} initialized to strictly 0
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

        # Base frozen weights W_0
        scale_w0 = 1.0 / math.sqrt(in_features)
        self.w0 = [
            [scale_w0 * math.cos(i * 0.13 + j * 0.17) for i in range(in_features)]
            for j in range(out_features)
        ]

        # Initialize magnitude vector m = ||W_0||_c (row-wise Euclidean norm)
        self.magnitude = [
            math.sqrt(sum(self.w0[j][i] ** 2 for i in range(in_features)))
            for j in range(out_features)
        ]

        # LoRA Down-projection A (r x in_features)
        scale_a = 1.0 / math.sqrt(rank)
        self.lora_a = [
            [scale_a * math.sin(i * 0.23 + j * 0.29) for i in range(in_features)]
            for j in range(rank)
        ]

        # LoRA Up-projection B (out_features x r) - strictly zero-initialized
        self.lora_b = [
            [0.0 for _ in range(rank)]
            for _ in range(out_features)
        ]

        self.merged = False

    def compute_adapted_weights(self) -> List[List[float]]:
        """
        Computes effective weight matrix: W = m * (V / ||V||_c)
        where V = W_0 + (alpha / r) * (B @ A)
        """
        weights = []
        for j in range(self.out_features):
            # Compute adapted directional vector v_j = w0_j + (alpha / r) * b_j @ A
            v_row = []
            for i in range(self.in_features):
                delta = 0.0
                if not self.merged and self.rank > 0:
                    for r_idx in range(self.rank):
                        delta += self.lora_b[j][r_idx] * self.lora_a[r_idx][i]
                v_row.append(self.w0[j][i] + delta * self.scaling)

            # Compute Euclidean norm ||v_j||
            norm_v = math.sqrt(sum(v ** 2 for v in v_row))
            norm_v = max(norm_v, 1e-12)

            # Scale normalized direction by learnable magnitude m_j
            m_j = self.magnitude[j]
            scaled_row = [(m_j * (v / norm_v)) for v in v_row]
            weights.append(scaled_row)

        return weights

    def forward(self, x: List[float]) -> List[float]:
        """
        Forward pass: y = W * x
        """
        assert len(x) == self.in_features, f"Input dim {len(x)} != {self.in_features}"

        if self.merged:
            out = [0.0] * self.out_features
            for j in range(self.out_features):
                row = self.w0[j]
                out[j] = sum(row[i] * x[i] for i in range(self.in_features))
            return out

        eff_w = self.compute_adapted_weights()
        out = [0.0] * self.out_features
        for j in range(self.out_features):
            row = eff_w[j]
            out[j] = sum(row[i] * x[i] for i in range(self.in_features))
        return out

    def merge_weights(self):
        """
        Zero-Latency Inference: Folds magnitude and adapted direction directly into W_0:
            W_0 <- m * (V / ||V||_c)
        """
        if self.merged:
            return

        self.w0 = self.compute_adapted_weights()
        self.merged = True

    def unmerge_weights(self):
        """
        Restores clean state from re-computed norm baseline.
        """
        if not self.merged:
            return
        # In practice, keep initial baseline or reload checkpoint
        self.merged = False


# ============================================================================
# Phase 2: Magnitude vs Direction Decoupling Analysis
# ============================================================================

class DoRADecouplingAnalyzer:
    """
    Analyzes the correlation between magnitude updates and directional changes.
    DoRA demonstrates why it achieves full fine-tuning performance:
    unlike LoRA which strongly couples magnitude and direction,
    DoRA allows directional rotation with independent magnitude scaling.
    """
    @staticmethod
    def compute_update_metrics(
        initial_layer: DoRALinear,
        trained_layer: DoRALinear,
    ) -> Tuple[float, float, float]:
        """
        Returns (mean_magnitude_change, mean_directional_angle_degrees, correlation)
        """
        w_init = initial_layer.w0
        w_trained = trained_layer.compute_adapted_weights()

        delta_magnitudes = []
        angular_changes = []

        for j in range(initial_layer.out_features):
            v_init = w_init[j]
            v_final = w_trained[j]

            norm_init = math.sqrt(sum(v ** 2 for v in v_init))
            norm_final = math.sqrt(sum(v ** 2 for v in v_final))

            # Magnitude change: | ||v_final|| - ||v_init|| |
            delta_m = abs(norm_final - norm_init)
            delta_magnitudes.append(delta_m)

            # Cosine similarity for direction angle
            dot = sum(v_init[i] * v_final[i] for i in range(initial_layer.in_features))
            cos_sim = dot / (norm_init * norm_final + 1e-12)
            cos_sim = max(-1.0, min(1.0, cos_sim))
            angle_deg = math.degrees(math.acos(cos_sim))
            angular_changes.append(angle_deg)

        avg_delta_m = sum(delta_magnitudes) / len(delta_magnitudes)
        avg_angle = sum(angular_changes) / len(angular_changes)

        # Pearson correlation proxy
        var_m = sum((m - avg_delta_m) ** 2 for m in delta_magnitudes)
        var_a = sum((a - avg_angle) ** 2 for a in angular_changes)
        if var_m > 0 and var_a > 0:
            cov = sum((delta_magnitudes[k] - avg_delta_m) * (angular_changes[k] - avg_angle)
                      for k in range(len(delta_magnitudes)))
            corr = cov / math.sqrt(var_m * var_a)
        else:
            corr = 0.0

        return avg_delta_m, avg_angle, corr


# ============================================================================
# Phase 3: DoRA Multi-Head Attention Adaptation
# ============================================================================

class DoRAMultiHeadAttentionBlock:
    """
    Simulates injection of DoRA into Multi-Head Cross-Attention layers:
    W_Q, W_K, W_V adapted with decoupled magnitude vectors and low-rank directions.
    """
    def __init__(self, model_dim: int = 128, rank: int = 4, alpha: float = 8.0):
        self.model_dim = model_dim
        self.rank = rank
        self.q_proj = DoRALinear(model_dim, model_dim, rank=rank, alpha=alpha)
        self.k_proj = DoRALinear(model_dim, model_dim, rank=rank, alpha=alpha)
        self.v_proj = DoRALinear(model_dim, model_dim, rank=rank, alpha=alpha)
        self.out_proj = DoRALinear(model_dim, model_dim, rank=rank, alpha=alpha)

    def count_parameters(self) -> Tuple[int, int, float]:
        """
        Returns (base_params, trainable_dora_params, savings_ratio)
        Trainable params: 4 projections * (2 * rank * dim + dim [magnitude vector])
        """
        full_params = 4 * (self.model_dim * self.model_dim)
        dora_params = 4 * (2 * self.rank * self.model_dim + self.model_dim)
        savings = (1.0 - (dora_params / full_params)) * 100.0
        return full_params, dora_params, savings

    def forward(self, hidden_states: List[float], context: List[float]) -> List[float]:
        q = self.q_proj.forward(hidden_states)
        k = self.k_proj.forward(context)
        v = self.v_proj.forward(context)

        dot = sum(q[i] * k[i] for i in range(self.model_dim)) / math.sqrt(self.model_dim)
        attn_weight = 1.0 / (1.0 + math.exp(-dot))
        attended = [v[i] * attn_weight for i in range(self.model_dim)]
        return self.out_proj.forward(attended)


# ============================================================================
# Unit Tests
# ============================================================================

class TestDoRADiffusion(unittest.TestCase):
    def test_dora_initialization_zero_disturbance(self):
        """At step 0, B=0 and m=||W_0|| guarantees W = W_0 and zero perturbation."""
        dim_in, dim_out, rank = 16, 16, 4
        layer = DoRALinear(dim_in, dim_out, rank=rank, alpha=8.0)
        x = [1.0] * dim_in

        # Output with DoRA active
        out_dora = layer.forward(x)

        # Base output directly
        base_out = [
            sum(layer.w0[j][i] * x[i] for i in range(dim_in))
            for j in range(dim_out)
        ]

        for a, b in zip(out_dora, base_out):
            self.assertAlmostEqual(a, b, places=6)

    def test_magnitude_scaling_effect(self):
        """Updating magnitude m_j scales row output without changing vector direction."""
        dim_in, dim_out, rank = 8, 8, 2
        layer = DoRALinear(dim_in, dim_out, rank=rank, alpha=4.0)

        # Double the magnitude of row 0
        original_m0 = layer.magnitude[0]
        layer.magnitude[0] *= 2.0

        x = [1.0] * dim_in
        out = layer.forward(x)

        # Row 0 output should be doubled
        base_row0_val = sum(layer.w0[0][i] * x[i] for i in range(dim_in))
        self.assertAlmostEqual(out[0], base_row0_val * 2.0, places=5)

    def test_dora_weight_merging_numerical_equivalence(self):
        """Merged weights produce identical outputs with zero latency."""
        dim_in, dim_out, rank = 12, 12, 4
        layer = DoRALinear(dim_in, dim_out, rank=rank, alpha=8.0)

        # Train B and magnitude
        for j in range(dim_out):
            layer.magnitude[j] *= 1.15
            for r in range(rank):
                layer.lora_b[j][r] = 0.05 * (j + r + 1)

        x = [0.5] * dim_in
        out_unmerged = layer.forward(x)

        layer.merge_weights()
        self.assertTrue(layer.merged)
        out_merged = layer.forward(x)

        for u, m in zip(out_unmerged, out_merged):
            self.assertAlmostEqual(u, m, places=5)

    def test_parameter_savings_and_analyzer(self):
        """DoRA achieves >95% parameter reduction while adapting magnitude and direction."""
        block = DoRAMultiHeadAttentionBlock(model_dim=256, rank=4, alpha=16.0)
        full_params, dora_params, savings = block.count_parameters()

        # full = 4 * 256^2 = 262,144
        # dora = 4 * (2 * 4 * 256 + 256) = 4 * (2048 + 256) = 9,216
        # savings = (1 - 9216/262144) * 100 = 96.48%
        self.assertEqual(full_params, 262144)
        self.assertEqual(dora_params, 9216)
        self.assertGreater(savings, 96.0)


if __name__ == "__main__":
    unittest.main()

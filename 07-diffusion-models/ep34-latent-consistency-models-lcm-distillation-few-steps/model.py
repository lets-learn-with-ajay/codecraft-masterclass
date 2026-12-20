"""
Diffusion Models Masterclass - Episode 34: Latent Consistency Models (LCM)
Consistency Distillation, Self-Consistency Boundary Condition & LCM-LoRA 4-Step Sampling
"""

import math
import unittest
from typing import List, Tuple, Dict


# ============================================================================
# Phase 1: Consistency Function & Boundary Parameterization
# ============================================================================

class ConsistencyBoundaryParameterizer:
    """
    Implements the skip-connection boundary parameterization from Song et al. (2023)
    and Luo et al. (2023) for Latent Consistency Models:
        f_theta(z, t, w, c) = c_skip(t) * z + c_out(t) * F_theta(z, t, w, c)

    Guarantees the exact boundary condition at t = epsilon (minimum noise):
        c_skip(epsilon) = 1.0,  c_out(epsilon) = 0.0  ==>  f_theta(z_eps, eps) = z_eps
    """

    def __init__(self, sigma_data: float = 0.5, t_min: float = 0.002, scale_factor: float = 10.0):
        self.sigma_data = sigma_data
        self.t_min = t_min
        self.scale_factor = scale_factor

    def scaling_factors(self, t: float) -> Tuple[float, float]:
        """Computes (c_skip(t), c_out(t)) guaranteeing identity mapping at t == t_min."""
        scaled_t = (t - self.t_min) * self.scale_factor
        denom = scaled_t ** 2 + self.sigma_data ** 2
        c_skip = (self.sigma_data ** 2) / denom
        c_out = (scaled_t * self.sigma_data) / math.sqrt(denom)
        return c_skip, c_out

    def apply(self, z: List[float], network_out: List[float], t: float) -> List[float]:
        """Evaluates f_theta(z, t) = c_skip(t) * z + c_out(t) * F_theta(z, t)."""
        c_skip, c_out = self.scaling_factors(t)
        return [c_skip * zi + c_out * fi for zi, fi in zip(z, network_out)]


class LatentDenoisingNet:
    """
    Lightweight w-conditioned latent denoising backbone F_theta(z, t, w, c)
    with optional plug-and-play LCM-LoRA low-rank adapters.
    """

    def __init__(self, latent_dim: int = 16, seed_offset: float = 0.0):
        self.latent_dim = latent_dim
        scale = 1.0 / math.sqrt(latent_dim)
        self.weights: List[List[float]] = [
            [scale * math.sin((i + 1) * 0.29 + (j + 1) * 0.17 + seed_offset) for j in range(latent_dim)]
            for i in range(latent_dim)
        ]
        self.bias: List[float] = [0.05 * math.cos(i * 0.31 + seed_offset) for i in range(latent_dim)]
        self.w_proj: List[float] = [0.02 * math.sin(i * 0.43 + 0.5) for i in range(latent_dim)]
        self.t_proj: List[float] = [0.03 * math.cos(i * 0.37 + 0.2) for i in range(latent_dim)]

    def clone(self) -> "LatentDenoisingNet":
        copy_net = LatentDenoisingNet(self.latent_dim)
        copy_net.weights = [list(row) for row in self.weights]
        copy_net.bias = list(self.bias)
        copy_net.w_proj = list(self.w_proj)
        copy_net.t_proj = list(self.t_proj)
        return copy_net

    def forward(
        self,
        z: List[float],
        t: float,
        w_guidance: float,
        cond: List[float],
        lora_delta: List[List[float]] = None,
    ) -> List[float]:
        """Computes w-conditioned F_theta(z, t, w, c) with optional merged LCM-LoRA delta."""
        out: List[float] = []
        w_norm = (w_guidance - 1.0) / 10.0
        for i in range(self.latent_dim):
            acc = self.bias[i] + w_norm * self.w_proj[i] + t * self.t_proj[i] + 0.15 * cond[i]
            row = self.weights[i]
            if lora_delta is not None:
                d_row = lora_delta[i]
                for j in range(self.latent_dim):
                    acc += (row[j] + d_row[j]) * z[j]
            else:
                for j in range(self.latent_dim):
                    acc += row[j] * z[j]
            out.append(math.tanh(acc))
        return out


# ============================================================================
# Phase 2: Consistency Distillation Trainer (PF-ODE Teacher + EMA Target)
# ============================================================================

class LatentConsistencyDistiller:
    """
    Implements Latent Consistency Distillation (Luo et al., 2023):
    1. Samples adjacent timesteps (t_n, t_{n+k}) along a skipping schedule.
    2. Steps backward along the augmented Classifier-Free Guidance PF-ODE using
       a frozen teacher model to obtain z_hat_{t_n}.
    3. Minimizes Pseudo-Huber self-consistency distance between:
           online student:  f_theta(z_{t_{n+k}}, t_{n+k}, w, c)
           EMA target:      f_{theta^-}(z_hat_{t_n}, t_n, w, c)
    4. Updates EMA target parameters: theta^- <- mu * theta^- + (1 - mu) * theta.
    """

    def __init__(
        self,
        teacher: LatentDenoisingNet,
        student: LatentDenoisingNet,
        parameterizer: ConsistencyBoundaryParameterizer,
        ema_decay: float = 0.95,
        huber_c: float = 0.03,
    ):
        self.teacher = teacher
        self.student = student
        self.target = student.clone()
        self.parameterizer = parameterizer
        self.ema_decay = ema_decay
        self.huber_c = huber_c

    def cfg_pf_ode_step(
        self,
        z_next: List[float],
        t_next: float,
        t_curr: float,
        w_guidance: float,
        cond: List[float],
        uncond: List[float],
    ) -> List[float]:
        """Single augmented DDIM/PF-ODE solver step with Classifier-Free Guidance."""
        eps_cond = self.teacher.forward(z_next, t_next, 1.0, cond)
        eps_uncond = self.teacher.forward(z_next, t_next, 1.0, uncond)
        # Augmented CFG noise prediction: eps_hat = (1 + w) * eps_c - w * eps_u
        eps_cfg = [
            (1.0 + w_guidance) * ec - w_guidance * eu
            for ec, eu in zip(eps_cond, eps_uncond)
        ]
        dt = t_next - t_curr
        return [zn - dt * e for zn, e in zip(z_next, eps_cfg)]

    def pseudo_huber_loss(self, pred: List[float], target: List[float]) -> float:
        """Robust Pseudo-Huber metric: sqrt(||x - y||^2 + c^2) - c."""
        sq_err = sum((p - q) ** 2 for p, q in zip(pred, target)) / len(pred)
        return math.sqrt(sq_err + self.huber_c ** 2) - self.huber_c

    def distillation_step(
        self,
        z_next: List[float],
        t_next: float,
        t_curr: float,
        w_guidance: float,
        cond: List[float],
        uncond: List[float],
        lr: float = 0.05,
    ) -> Dict[str, float]:
        """Executes one Consistency Distillation step + EMA target update."""
        # 1. Frozen teacher computes adjacent trajectory point z_hat_{t_n}
        z_hat_curr = self.cfg_pf_ode_step(z_next, t_next, t_curr, w_guidance, cond, uncond)

        # 2. Online student prediction from t_{n+k}
        raw_student = self.student.forward(z_next, t_next, w_guidance, cond)
        f_student = self.parameterizer.apply(z_next, raw_student, t_next)

        # 3. Stop-gradient EMA target prediction from t_n
        raw_target = self.target.forward(z_hat_curr, t_curr, w_guidance, cond)
        f_target = self.parameterizer.apply(z_hat_curr, raw_target, t_curr)

        loss_before = self.pseudo_huber_loss(f_student, f_target)

        # 4. Backprop gradient into online student weights & biases
        _, c_out = self.parameterizer.scaling_factors(t_next)
        dim = len(z_next)
        for i in range(dim):
            err_i = (f_student[i] - f_target[i]) / dim
            # Derivative of tanh(a) is (1 - tanh(a)^2)
            dtanh = 1.0 - raw_student[i] ** 2
            grad_pre = err_i * c_out * dtanh
            self.student.bias[i] -= lr * grad_pre
            for j in range(dim):
                self.student.weights[i][j] -= lr * grad_pre * z_next[j]

        # 5. EMA target update: theta^- = mu * theta^- + (1 - mu) * theta
        mu = self.ema_decay
        for i in range(dim):
            self.target.bias[i] = mu * self.target.bias[i] + (1.0 - mu) * self.student.bias[i]
            for j in range(dim):
                self.target.weights[i][j] = (
                    mu * self.target.weights[i][j] + (1.0 - mu) * self.student.weights[i][j]
                )

        # Re-evaluate student loss against fixed target snapshot for monitoring
        raw_after = self.student.forward(z_next, t_next, w_guidance, cond)
        f_after = self.parameterizer.apply(z_next, raw_after, t_next)
        loss_after = self.pseudo_huber_loss(f_after, f_target)

        return {"loss_before": loss_before, "loss_after": loss_after}


# ============================================================================
# Phase 3: LCM-LoRA Plug-and-Play Accelerator & 2-4 Step Multistep Sampler
# ============================================================================

class LCMLoRAAdapter:
    """
    Universal LCM-LoRA acceleration module (Luo et al., 2023):
    Factorizes the distillation delta into low-rank matrices Delta_W = (alpha / r) * (B @ A),
    allowing zero-shot 4-step acceleration when plugged into any fine-tuned checkpoint.
    """

    def __init__(self, dim: int = 16, rank: int = 4, alpha: float = 4.0):
        self.dim = dim
        self.rank = rank
        self.scale = alpha / rank
        self.A: List[List[float]] = [
            [0.08 * math.sin((r + 1) * 0.41 + (j + 1) * 0.23) for j in range(dim)]
            for r in range(rank)
        ]
        self.B: List[List[float]] = [
            [0.08 * math.cos((i + 1) * 0.19 + (r + 1) * 0.37) for r in range(rank)]
            for i in range(dim)
        ]

    def materialize_delta(self) -> List[List[float]]:
        """Computes dense low-rank update matrix (alpha / r) * (B @ A)."""
        delta = [[0.0 for _ in range(self.dim)] for _ in range(self.dim)]
        for i in range(self.dim):
            for j in range(self.dim):
                s = 0.0
                for r in range(self.rank):
                    s += self.B[i][r] * self.A[r][j]
                delta[i][j] = self.scale * s
        return delta

    def parameter_compression_ratio(self) -> float:
        """Returns fraction of full dense matrix parameters stored by LCM-LoRA."""
        lora_params = 2 * self.dim * self.rank
        dense_params = self.dim * self.dim
        return lora_params / dense_params


class MultistepLCMSampler:
    """
    Alternating Denoise-and-Renoise 2-to-4 Step Latent Consistency Sampler.
    Maps noisy latent z_T directly to x_0 estimate at each step, then injects
    fresh noise at a progressively smaller timestep t_{i+1} for refinement.
    """

    def __init__(
        self,
        model: LatentDenoisingNet,
        parameterizer: ConsistencyBoundaryParameterizer,
        lora_adapter: LCMLoRAAdapter = None,
    ):
        self.model = model
        self.parameterizer = parameterizer
        self.lora_delta = lora_adapter.materialize_delta() if lora_adapter else None

    def sample(
        self,
        z_init: List[float],
        cond: List[float],
        timesteps: List[float],
        w_guidance: float = 7.5,
    ) -> Tuple[List[float], List[List[float]]]:
        """Executes few-step (2-4 steps) LCM sampling with zero CFG double-batching."""
        z = list(z_init)
        trajectory: List[List[float]] = []

        for idx, t in enumerate(timesteps):
            raw = self.model.forward(z, t, w_guidance, cond, lora_delta=self.lora_delta)
            x0_pred = self.parameterizer.apply(z, raw, t)
            trajectory.append(x0_pred)

            if idx < len(timesteps) - 1:
                t_next = timesteps[idx + 1]
                # Deterministic noise schedule injection for reproducible refinement
                noise = [0.15 * math.sin((idx + 1) * 1.3 + j * 0.7) for j in range(len(z))]
                z = [x0 + t_next * eps for x0, eps in zip(x0_pred, noise)]
            else:
                z = x0_pred

        return z, trajectory


# ============================================================================
# Verification Suite
# ============================================================================

class TestLatentConsistencyModels(unittest.TestCase):
    def setUp(self):
        self.dim = 16
        self.param = ConsistencyBoundaryParameterizer(sigma_data=0.5, t_min=0.002)
        self.teacher = LatentDenoisingNet(latent_dim=self.dim, seed_offset=0.1)
        self.student = self.teacher.clone()
        self.cond = [0.2 * math.sin(i * 0.5) for i in range(self.dim)]
        self.uncond = [0.0 for _ in range(self.dim)]
        self.z_noisy = [0.6 * math.cos(i * 0.4 + 0.3) for i in range(self.dim)]

    def test_boundary_condition_exact_identity(self):
        """At t = t_min, f_theta(z, t_min) must equal z exactly (c_skip=1, c_out=0)."""
        c_skip, c_out = self.param.scaling_factors(self.param.t_min)
        self.assertAlmostEqual(c_skip, 1.0, places=9)
        self.assertAlmostEqual(c_out, 0.0, places=9)

        arbitrary_net_out = [99.0 for _ in range(self.dim)]
        out = self.param.apply(self.z_noisy, arbitrary_net_out, self.param.t_min)
        for zi, oi in zip(self.z_noisy, out):
            self.assertAlmostEqual(zi, oi, places=9)

    def test_consistency_distillation_reduces_self_consistency_loss(self):
        """Iterative Consistency Distillation steps must reduce Pseudo-Huber loss."""
        distiller = LatentConsistencyDistiller(
            teacher=self.teacher,
            student=self.student,
            parameterizer=self.param,
            ema_decay=0.95,
        )
        first = distiller.distillation_step(
            self.z_noisy, t_next=0.80, t_curr=0.60, w_guidance=7.5,
            cond=self.cond, uncond=self.uncond, lr=0.25,
        )
        self.assertLess(first["loss_after"], first["loss_before"])

        last = first
        for _ in range(15):
            last = distiller.distillation_step(
                self.z_noisy, t_next=0.80, t_curr=0.60, w_guidance=7.5,
                cond=self.cond, uncond=self.uncond, lr=0.25,
            )
        self.assertLess(last["loss_after"], first["loss_before"])

    def test_ema_target_tracks_student_smoothly(self):
        """EMA target parameters must update conservatively toward online student weights."""
        distiller = LatentConsistencyDistiller(
            teacher=self.teacher, student=self.student, parameterizer=self.param, ema_decay=0.9
        )
        initial_target_w = distiller.target.weights[0][0]
        distiller.distillation_step(
            self.z_noisy, t_next=0.80, t_curr=0.60, w_guidance=6.0,
            cond=self.cond, uncond=self.uncond, lr=0.3,
        )
        updated_student_w = distiller.student.weights[0][0]
        updated_target_w = distiller.target.weights[0][0]
        expected_target_w = 0.9 * initial_target_w + 0.1 * updated_student_w
        self.assertAlmostEqual(updated_target_w, expected_target_w, places=9)

    def test_lcm_lora_rank_compression_and_injection(self):
        """LCM-LoRA adapter must compress parameters and inject non-zero low-rank deltas."""
        adapter = LCMLoRAAdapter(dim=self.dim, rank=2, alpha=4.0)
        self.assertEqual(adapter.parameter_compression_ratio(), 0.25)
        delta = adapter.materialize_delta()
        self.assertEqual(len(delta), self.dim)
        self.assertEqual(len(delta[0]), self.dim)
        max_abs = max(abs(v) for row in delta for v in row)
        self.assertGreater(max_abs, 0.0)

    def test_four_step_multistep_lcm_sampler(self):
        """4-step LCM sampling must produce finite denoised latents across 4 steps."""
        adapter = LCMLoRAAdapter(dim=self.dim, rank=4, alpha=4.0)
        sampler = MultistepLCMSampler(self.student, self.param, lora_adapter=adapter)
        schedule = [0.99, 0.75, 0.50, 0.25]
        final_latent, traj = sampler.sample(self.z_noisy, self.cond, timesteps=schedule, w_guidance=7.5)
        self.assertEqual(len(traj), 4)
        self.assertEqual(len(final_latent), self.dim)
        self.assertTrue(all(math.isfinite(x) for x in final_latent))


if __name__ == "__main__":
    unittest.main(verbosity=2)

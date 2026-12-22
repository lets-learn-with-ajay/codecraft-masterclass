"""
Diffusion Models Masterclass - Episode 35: Adversarial Diffusion Distillation (ADD / SDXL-Turbo)
Combining Score Distillation Sampling (SDS) with Projected Adversarial Discriminators for 1-Step Synthesis
"""

import math
import unittest
from typing import List, Tuple, Dict


# ============================================================================
# Phase 1: Single-Step ADD Student Generator & Forward Noise Bridge
# ============================================================================

class SingleStepStudentGenerator:
    """
    ADD Student Generator G_theta(x_s, s, c) -> x_hat_0 (Sauer et al., 2023):
    Initialized from pretrained diffusion weights and trained to produce a
    photorealistic clean image x_hat_0 in a SINGLE forward pass (zero CFG).
    """

    def __init__(self, dim: int = 16, seed_offset: float = 0.0):
        self.dim = dim
        scale = 1.0 / math.sqrt(dim)
        self.weights: List[List[float]] = [
            [scale * math.cos((i + 1) * 0.27 + (j + 1) * 0.19 + seed_offset) for j in range(dim)]
            for i in range(dim)
        ]
        self.bias: List[float] = [0.04 * math.sin(i * 0.33 + seed_offset) for i in range(dim)]

    def generate_one_step(self, z_noise: List[float], cond: List[float]) -> List[float]:
        """Single forward pass: maps pure noise z_T + prompt embedding c -> x_hat_0."""
        out: List[float] = []
        for i in range(self.dim):
            acc = self.bias[i] + 0.25 * cond[i]
            row = self.weights[i]
            for j in range(self.dim):
                acc += row[j] * z_noise[j]
            out.append(math.tanh(acc))
        return out


class ForwardNoiseBridge:
    """
    Re-noises the 1-step student output x_hat_0 to timestep t for Score Distillation:
        x_hat_t = alpha_t * x_hat_0 + sigma_t * eps
    """

    @staticmethod
    def alpha_sigma(t: float) -> Tuple[float, float]:
        """Cosine-like variance-preserving schedule for t in (0, 1)."""
        angle = t * (math.pi / 2.0)
        return math.cos(angle), math.sin(angle)

    def add_noise(self, x0: List[float], t: float, eps: List[float]) -> List[float]:
        alpha_t, sigma_t = self.alpha_sigma(t)
        return [alpha_t * x + sigma_t * e for x, e in zip(x0, eps)]


# ============================================================================
# Phase 2: Frozen Diffusion Teacher & Score Distillation Sampling (SDS)
# ============================================================================

class FrozenDiffusionTeacher:
    """
    Frozen pretrained diffusion denoiser D_psi(x_t, t, c) -> x_teacher_0.
    Guides the student output toward high-density regions of the pretrained
    text-to-image distribution without backpropagating through the teacher U-Net.
    """

    def __init__(self, target_manifold: List[float]):
        self.target_manifold = list(target_manifold)
        self.dim = len(target_manifold)

    def denoise_x0(self, x_t: List[float], t: float, cond: List[float]) -> List[float]:
        """Returns denoised x_0 estimate pulling noisy latent toward prompt-conditioned manifold."""
        alpha_t, _ = ForwardNoiseBridge.alpha_sigma(t)
        return [
            0.35 * alpha_t * xt + 0.65 * (tm + 0.1 * c)
            for xt, tm, c in zip(x_t, self.target_manifold, cond)
        ]


def compute_sds_distillation_loss(
    x_hat_0: List[float],
    x_teacher_0: List[float],
    weight_t: float = 1.0,
) -> Tuple[float, List[float]]:
    """
    Computes Score Distillation Sampling (SDS) L2 objective + gradient w.r.t. x_hat_0:
        L_distill = weight_t * mean((x_hat_0 - stop_grad(x_teacher_0))^2)
    """
    dim = len(x_hat_0)
    diffs = [xh - xt for xh, xt in zip(x_hat_0, x_teacher_0)]
    loss = weight_t * sum(d * d for d in diffs) / dim
    grad_x0 = [weight_t * (2.0 / dim) * d for d in diffs]
    return loss, grad_x0


# ============================================================================
# Phase 3: Projected Vision Discriminator & Combined ADD Hinge Trainer
# ============================================================================

class ProjectedFeatureDiscriminator:
    """
    Projected DINOv2-style multi-head discriminator D_phi(x, c) -> scalar realism logit.
    Forces single-step student samples onto the sharp natural image manifold,
    eliminating the mode-averaging blur that affects pure Score Distillation.
    """

    def __init__(self, dim: int = 16):
        self.dim = dim
        self.head_w: List[float] = [0.25 * math.sin((i + 1) * 0.41) for i in range(dim)]
        self.head_b: float = 0.0

    def logit(self, x: List[float], cond: List[float]) -> float:
        score = self.head_b
        for i in range(self.dim):
            score += self.head_w[i] * (x[i] + 0.1 * cond[i])
        return score

    def hinge_discriminator_loss(
        self,
        x_real: List[float],
        x_fake: List[float],
        cond: List[float],
    ) -> float:
        """Hinge loss: max(0, 1 - D(x_real)) + max(0, 1 + D(x_fake))."""
        d_real = self.logit(x_real, cond)
        d_fake = self.logit(x_fake, cond)
        return max(0.0, 1.0 - d_real) + max(0.0, 1.0 + d_fake)

    def update(self, x_real: List[float], x_fake: List[float], cond: List[float], lr: float = 0.05) -> float:
        """One gradient descent step maximizing D(x_real) and minimizing D(x_fake)."""
        d_real = self.logit(x_real, cond)
        d_fake = self.logit(x_fake, cond)
        loss = max(0.0, 1.0 - d_real) + max(0.0, 1.0 + d_fake)

        if d_real < 1.0:
            self.head_b += lr
            for i in range(self.dim):
                self.head_w[i] += lr * (x_real[i] + 0.1 * cond[i])

        if d_fake > -1.0:
            self.head_b -= lr
            for i in range(self.dim):
                self.head_w[i] -= lr * (x_fake[i] + 0.1 * cond[i])

        return loss


class AdversarialDiffusionDistiller:
    """
    Joint ADD Trainer combining:
        L_G = L_adv(x_hat_0) + lambda_sds * L_distill(x_hat_0, teacher)
    where L_adv = -D_phi(x_hat_0, c) sharpens local texture and L_distill
    preserves global text-prompt composition from the frozen diffusion teacher.
    """

    def __init__(
        self,
        student: SingleStepStudentGenerator,
        teacher: FrozenDiffusionTeacher,
        discriminator: ProjectedFeatureDiscriminator,
        lambda_sds: float = 2.5,
    ):
        self.student = student
        self.teacher = teacher
        self.discriminator = discriminator
        self.bridge = ForwardNoiseBridge()
        self.lambda_sds = lambda_sds

    def train_step(
        self,
        z_noise: List[float],
        x_real: List[float],
        cond: List[float],
        eps_bridge: List[float],
        t_teacher: float = 0.5,
        lr_g: float = 0.08,
        lr_d: float = 0.04,
    ) -> Dict[str, float]:
        # 1. Single-step student synthesis (no CFG!)
        x_hat_0 = self.student.generate_one_step(z_noise, cond)

        # 2. Update discriminator on (x_real, detach(x_hat_0))
        d_loss = self.discriminator.update(x_real, x_hat_0, cond, lr=lr_d)

        # 3. Score Distillation branch via forward noise bridge + frozen teacher
        x_hat_t = self.bridge.add_noise(x_hat_0, t_teacher, eps_bridge)
        x_teacher_0 = self.teacher.denoise_x0(x_hat_t, t_teacher, cond)
        sds_loss, grad_sds = compute_sds_distillation_loss(x_hat_0, x_teacher_0, weight_t=1.0)

        # 4. Adversarial generator branch: L_adv = -D(x_hat_0, c)
        adv_loss = -self.discriminator.logit(x_hat_0, cond)
        grad_adv = [-w for w in self.discriminator.head_w]

        # 5. Backprop combined gradient into student generator weights
        for i in range(self.student.dim):
            total_grad_i = grad_adv[i] + self.lambda_sds * grad_sds[i]
            dtanh = 1.0 - x_hat_0[i] ** 2
            grad_pre = total_grad_i * dtanh
            self.student.bias[i] -= lr_g * grad_pre
            for j in range(self.student.dim):
                self.student.weights[i][j] -= lr_g * grad_pre * z_noise[j]

        return {
            "d_loss": d_loss,
            "sds_loss": sds_loss,
            "adv_loss": adv_loss,
            "total_g_loss": adv_loss + self.lambda_sds * sds_loss,
        }


# ============================================================================
# Verification Suite
# ============================================================================

class TestAdversarialDiffusionDistillation(unittest.TestCase):
    def setUp(self):
        self.dim = 16
        self.cond = [0.3 * math.sin(i * 0.5) for i in range(self.dim)]
        self.x_real = [0.55 * math.cos(i * 0.35 + 0.4) for i in range(self.dim)]
        self.z_noise = [0.8 * math.sin(i * 0.71 + 1.1) for i in range(self.dim)]
        self.eps_bridge = [0.2 * math.cos(i * 0.63) for i in range(self.dim)]

    def test_single_step_student_outputs_bounded_finite_latent(self):
        """1-step generator must produce finite, bounded (-1, 1) latents in a single pass."""
        student = SingleStepStudentGenerator(dim=self.dim)
        x_hat = student.generate_one_step(self.z_noise, self.cond)
        self.assertEqual(len(x_hat), self.dim)
        self.assertTrue(all(math.isfinite(v) and -1.0 <= v <= 1.0 for v in x_hat))

    def test_forward_noise_bridge_variance_preserving_identity(self):
        """Cosine variance-preserving schedule must satisfy alpha_t^2 + sigma_t^2 == 1."""
        for t in (0.1, 0.35, 0.5, 0.85):
            alpha_t, sigma_t = ForwardNoiseBridge.alpha_sigma(t)
            self.assertAlmostEqual(alpha_t ** 2 + sigma_t ** 2, 1.0, places=9)

    def test_sds_loss_zero_when_student_matches_teacher(self):
        """Score Distillation loss and gradient must vanish when x_hat_0 == x_teacher_0."""
        loss, grad = compute_sds_distillation_loss(self.x_real, self.x_real, weight_t=1.0)
        self.assertAlmostEqual(loss, 0.0, places=9)
        self.assertTrue(all(abs(g) < 1e-12 for g in grad))

    def test_projected_discriminator_separates_real_and_fake(self):
        """Hinge discriminator updates must score real samples strictly above fake samples."""
        disc = ProjectedFeatureDiscriminator(dim=self.dim)
        x_fake = [-v for v in self.x_real]
        for _ in range(15):
            disc.update(self.x_real, x_fake, self.cond, lr=0.1)
        self.assertGreater(disc.logit(self.x_real, self.cond), disc.logit(x_fake, self.cond))

    def test_joint_add_training_reduces_sds_error(self):
        """Joint ADD steps must align 1-step student output closer to the teacher manifold."""
        student = SingleStepStudentGenerator(dim=self.dim, seed_offset=0.5)
        teacher = FrozenDiffusionTeacher(target_manifold=self.x_real)
        disc = ProjectedFeatureDiscriminator(dim=self.dim)
        trainer = AdversarialDiffusionDistiller(student, teacher, disc, lambda_sds=4.0)

        first = trainer.train_step(self.z_noise, self.x_real, self.cond, self.eps_bridge, t_teacher=0.5)
        last = first
        for _ in range(25):
            last = trainer.train_step(self.z_noise, self.x_real, self.cond, self.eps_bridge, t_teacher=0.5)

        self.assertLess(last["sds_loss"], first["sds_loss"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

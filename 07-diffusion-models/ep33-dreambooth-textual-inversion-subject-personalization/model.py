"""
Diffusion Models Masterclass - Episode 33: DreamBooth & Textual Inversion
Personalizing Latent Diffusion with Class-Specific Prior Preservation Loss
"""

import math
import unittest
from typing import List, Tuple, Dict, Optional


# ============================================================================
# Phase 1: Textual Inversion Pseudo-Token Embedding Engine
# ============================================================================

class TextualInversionEmbedding:
    """
    Implements Textual Inversion (Gal et al., 2022):
    Freezes all model weights (U-Net and text encoder transformer blocks)
    and optimizes a single pseudo-token vector v_* in the vocabulary embedding space.
    """
    def __init__(self, embedding_dim: int = 64, vocab_size: int = 100):
        self.embedding_dim = embedding_dim
        self.vocab_size = vocab_size

        # Pretrained vocabulary embedding table (frozen)
        scale = 1.0 / math.sqrt(embedding_dim)
        self.embeddings: Dict[str, List[float]] = {
            f"token_{i}": [scale * math.cos(i * 0.17 + d * 0.23) for d in range(embedding_dim)]
            for i in range(vocab_size)
        }
        # Predefined reference concept tokens
        self.embeddings["dog"] = [scale * math.sin(d * 0.31 + 1.2) for d in range(embedding_dim)]
        self.embeddings["terrier"] = [scale * math.sin(d * 0.31 + 1.4) for d in range(embedding_dim)]
        self.embeddings["cat"] = [scale * math.cos(d * 0.41 + 2.1) for d in range(embedding_dim)]

        # Trainable pseudo-token vector v_* initialized with class descriptor embedding
        self.pseudo_token = "<sks-subject>"
        self.v_star = list(self.embeddings["dog"])  # initialize from class noun
        self.frozen_tokens = set(self.embeddings.keys())

    def get_embedding(self, token: str) -> List[float]:
        """Returns embedding for standard token or pseudo-token."""
        if token == self.pseudo_token:
            return self.v_star
        if token in self.embeddings:
            return self.embeddings[token]
        # Fallback pseudo-random for unknown tokens
        scale = 1.0 / math.sqrt(self.embedding_dim)
        return [scale * 0.1] * self.embedding_dim

    def update_pseudo_token(self, gradient: List[float], lr: float = 0.01):
        """
        Gradient update strictly applies to v_star.
        All other token embeddings remain immutable.
        """
        assert len(gradient) == self.embedding_dim
        for d in range(self.embedding_dim):
            self.v_star[d] -= lr * gradient[d]

    def compute_cosine_similarity(self, token_a: str, token_b: str) -> float:
        """Computes cosine similarity between two token representations."""
        emb_a = self.get_embedding(token_a)
        emb_b = self.get_embedding(token_b)

        dot = sum(emb_a[d] * emb_b[d] for d in range(self.embedding_dim))
        norm_a = math.sqrt(sum(x ** 2 for x in emb_a))
        norm_b = math.sqrt(sum(x ** 2 for x in emb_b))

        return dot / (norm_a * norm_b + 1e-12)


# ============================================================================
# Phase 2: DreamBooth Fine-Tuning & Prior Preservation Loss
# ============================================================================

class SimplifiedDiffusionBackbone:
    """
    Simulates a diffusion model denoiser epsilon_theta(x_t, t, c)
    taking noisy latent x_t, timestep t, and condition vector c.
    """
    def __init__(self, latent_dim: int = 32, cond_dim: int = 64):
        self.latent_dim = latent_dim
        self.cond_dim = cond_dim

        # Trainable weights for subject fine-tuning
        scale = 1.0 / math.sqrt(cond_dim)
        self.proj = [
            [scale * math.sin(i * 0.11 + j * 0.13) for j in range(cond_dim)]
            for i in range(latent_dim)
        ]

    def predict_noise(self, x_t: List[float], t: float, cond: List[float]) -> List[float]:
        """epsilon_pred = x_t * cos(t) + W_proj @ cond"""
        time_factor = math.cos(t * math.pi * 0.5)
        pred = [0.0] * self.latent_dim
        for i in range(self.latent_dim):
            c_val = sum(self.proj[i][j] * cond[j] for j in range(self.cond_dim))
            pred[i] = x_t[i] * time_factor + c_val
        return pred

    def update_weights(self, grad_matrix: List[List[float]], lr: float = 0.001):
        """Applies gradient step to projection matrix."""
        for i in range(self.latent_dim):
            for j in range(self.cond_dim):
                self.proj[i][j] -= lr * grad_matrix[i][j]


class DreamBoothTrainer:
    """
    Implements DreamBooth Subject-Driven Generation (Ruiz et al., 2023):
    L = E[||epsilon - epsilon_theta(x_t, c_subject)||^2] + lambda_prior * E[||epsilon_pr - epsilon_theta(x_pr, c_class)||^2]
    Prior preservation prevents language drift and catastrophic forgetting of the broad class.
    """
    def __init__(
        self,
        backbone: SimplifiedDiffusionBackbone,
        embedding_engine: TextualInversionEmbedding,
        lambda_prior: float = 1.0,
    ):
        self.backbone = backbone
        self.embedding_engine = embedding_engine
        self.lambda_prior = lambda_prior

    def compute_loss(
        self,
        subject_latent: List[float],
        subject_noise: List[float],
        subject_token: str,
        class_latent: List[float],
        class_noise: List[float],
        class_token: str,
        t: float = 0.5,
    ) -> Tuple[float, float, float]:
        """
        Computes total DreamBooth loss, decomposing into subject loss and prior preservation loss:
        Returns: (total_loss, subject_loss, prior_preservation_loss)
        """
        # 1. Subject reconstruction loss
        cond_subject = self.embedding_engine.get_embedding(subject_token)
        pred_subject = self.backbone.predict_noise(subject_latent, t, cond_subject)
        loss_subject = sum((pred_subject[i] - subject_noise[i]) ** 2 for i in range(len(subject_noise))) / len(subject_noise)

        # 2. Class-specific prior preservation loss
        cond_class = self.embedding_engine.get_embedding(class_token)
        pred_class = self.backbone.predict_noise(class_latent, t, cond_class)
        loss_prior = sum((pred_class[i] - class_noise[i]) ** 2 for i in range(len(class_noise))) / len(class_noise)

        # 3. Combined total loss
        total_loss = loss_subject + self.lambda_prior * loss_prior
        return total_loss, loss_subject, loss_prior

    def compute_gradients(
        self,
        subject_latent: List[float],
        subject_noise: List[float],
        subject_token: str,
        class_latent: List[float],
        class_noise: List[float],
        class_token: str,
        t: float = 0.5,
    ) -> List[List[float]]:
        """Computes analytical gradient with respect to backbone projection weights."""
        cond_sub = self.embedding_engine.get_embedding(subject_token)
        pred_sub = self.backbone.predict_noise(subject_latent, t, cond_sub)

        cond_cls = self.embedding_engine.get_embedding(class_token)
        pred_cls = self.backbone.predict_noise(class_latent, t, cond_cls)

        dim_lat = self.backbone.latent_dim
        dim_cond = self.backbone.cond_dim
        grad = [[0.0] * dim_cond for _ in range(dim_lat)]

        # d(loss_subject) / dW
        scale_sub = 2.0 / dim_lat
        for i in range(dim_lat):
            diff_sub = (pred_sub[i] - subject_noise[i]) * scale_sub
            for j in range(dim_cond):
                grad[i][j] += diff_sub * cond_sub[j]

        # d(loss_prior) / dW * lambda_prior
        scale_cls = (2.0 / dim_lat) * self.lambda_prior
        for i in range(dim_lat):
            diff_cls = (pred_cls[i] - class_noise[i]) * scale_cls
            for j in range(dim_cond):
                grad[i][j] += diff_cls * cond_cls[j]

        return grad


# ============================================================================
# Unit Tests
# ============================================================================

class TestDreamBoothTextualInversion(unittest.TestCase):
    def test_textual_inversion_embedding_isolation(self):
        """Only the pseudo-token v_* updates; frozen base token embeddings remain unchanged."""
        engine = TextualInversionEmbedding(embedding_dim=16)
        initial_dog = list(engine.get_embedding("dog"))
        initial_v_star = list(engine.v_star)

        # Gradient update targeting pseudo-token
        gradient = [0.1] * 16
        engine.update_pseudo_token(gradient, lr=0.5)

        # v_star should have shifted
        self.assertNotEqual(engine.v_star, initial_v_star)
        self.assertAlmostEqual(engine.v_star[0], initial_v_star[0] - 0.05, places=5)

        # Base token 'dog' must be strictly immutable
        self.assertEqual(engine.get_embedding("dog"), initial_dog)

    def test_dreambooth_prior_preservation_loss_active(self):
        """Prior preservation loss contributes to total loss and penalizes class drift."""
        backbone = SimplifiedDiffusionBackbone(latent_dim=8, cond_dim=16)
        engine = TextualInversionEmbedding(embedding_dim=16)
        trainer = DreamBoothTrainer(backbone, engine, lambda_prior=1.5)

        sub_latent = [1.0] * 8
        sub_noise = [0.0] * 8
        cls_latent = [0.5] * 8
        cls_noise = [0.2] * 8

        total, loss_sub, loss_prior = trainer.compute_loss(
            sub_latent, sub_noise, "<sks-subject>",
            cls_latent, cls_noise, "dog",
            t=0.5
        )

        self.assertGreater(loss_sub, 0.0)
        self.assertGreater(loss_prior, 0.0)
        self.assertAlmostEqual(total, loss_sub + 1.5 * loss_prior, places=5)

    def test_rare_token_semantic_similarity(self):
        """Pseudo-token initialized from class noun exhibits high initial cosine similarity."""
        engine = TextualInversionEmbedding(embedding_dim=32)
        sim_dog = engine.compute_cosine_similarity("<sks-subject>", "dog")
        sim_cat = engine.compute_cosine_similarity("<sks-subject>", "cat")

        # Initialized from dog -> cosine similarity to dog is 1.0, cat is much lower
        self.assertAlmostEqual(sim_dog, 1.0, places=5)
        self.assertLess(sim_cat, 0.9)

    def test_training_gradient_regularization(self):
        """Gradient descent step reduces total loss and preserves class retention."""
        backbone = SimplifiedDiffusionBackbone(latent_dim=8, cond_dim=16)
        engine = TextualInversionEmbedding(embedding_dim=16)
        trainer = DreamBoothTrainer(backbone, engine, lambda_prior=1.0)

        sub_lat = [0.8] * 8
        sub_noise = [0.1] * 8
        cls_lat = [0.4] * 8
        cls_noise = [0.05] * 8

        initial_loss, _, _ = trainer.compute_loss(
            sub_lat, sub_noise, "<sks-subject>",
            cls_lat, cls_noise, "dog", t=0.5
        )

        grad = trainer.compute_gradients(
            sub_lat, sub_noise, "<sks-subject>",
            cls_lat, cls_noise, "dog", t=0.5
        )
        backbone.update_weights(grad, lr=0.05)

        post_loss, _, _ = trainer.compute_loss(
            sub_lat, sub_noise, "<sks-subject>",
            cls_lat, cls_noise, "dog", t=0.5
        )

        self.assertLess(post_loss, initial_loss)


if __name__ == "__main__":
    unittest.main()

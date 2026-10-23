import logging

import librosa
import numpy as np
import torch

from .config import TranscriptionConfig
from .models import PitchFrame

logger = logging.getLogger(__name__)

# 20 kHz makes a 10 ms hop exactly 200 samples, so frames line up with CREPE's.
_TRACKER_SAMPLE_RATE = 20000
_FRAME_LENGTH = 2048


class PyinTracker:
    """Classical (probabilistic YIN) pitch tracker, used to back up CREPE.

    CREPE can lose a steady instrument tone entirely (it was trained mostly on
    voice); pYIN has no such blind spots, though it is less robust on noise.
    Frames line up one-to-one with CREPE's: same hop, same centring.
    """

    def __init__(self, config: TranscriptionConfig):
        self.config = config

    def detect_from_tensor(self, audio: torch.Tensor, sample_rate: int) -> list[PitchFrame]:
        samples = audio.detach().cpu().numpy()
        if samples.ndim > 1:
            samples = samples.mean(axis=0)
        samples = librosa.resample(samples, orig_sr=sample_rate, target_sr=_TRACKER_SAMPLE_RATE)

        hop = int(_TRACKER_SAMPLE_RATE * self.config.hop_size_ms / 1000)
        f0, voiced, probability = librosa.pyin(
            samples,
            fmin=self.config.backup_min_frequency,
            fmax=self.config.backup_max_frequency,
            sr=_TRACKER_SAMPLE_RATE,
            frame_length=_FRAME_LENGTH,
            hop_length=hop,
        )

        hop_seconds = self.config.hop_size_ms / 1000.0
        frames = []
        for i, (freq, is_voiced, prob) in enumerate(zip(f0, voiced, probability)):
            if is_voiced and np.isfinite(freq):
                midi = 69 + 12 * np.log2(freq / 440.0)
                frames.append(PitchFrame(i * hop_seconds, float(freq), float(prob), float(midi)))
            else:
                frames.append(PitchFrame(i * hop_seconds, 0.0, 0.0, 0.0))

        logger.info(f"pYIN found pitch in {sum(f.is_voiced for f in frames)}/{len(frames)} frames")
        return frames

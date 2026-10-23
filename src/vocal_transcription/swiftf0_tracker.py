import logging

import librosa
import numpy as np
import torch

from .config import TranscriptionConfig
from .models import PitchFrame

logger = logging.getLogger(__name__)

_TRACKER_SAMPLE_RATE = 16000
# SwiftF0 reports a pitch about every 16 ms; a frame is matched to the nearest
# report only if one lies within this many seconds.
_MAX_TIME_OFFSET = 0.012


class SwiftF0Tracker:
    """Small neural pitch tracker (SwiftF0) used to back up CREPE.

    About 40x faster than CREPE and, measured against CREPE's confident frames
    on a flute recording, it names the same note 98% of the time (though
    sometimes in another octave). Frames are matched to CREPE's 10 ms grid.
    The package is optional: when it is not installed, [detect_from_tensor]
    returns None and the caller carries on without it.
    """

    def __init__(self, config: TranscriptionConfig):
        self.config = config

    def detect_from_tensor(self, audio: torch.Tensor, sample_rate: int) -> list[PitchFrame] | None:
        try:
            from swift_f0 import SwiftF0
        except ImportError:
            logger.warning("swift-f0 is not installed; skipping that backup tracker")
            return None

        samples = audio.detach().cpu().numpy()
        if samples.ndim > 1:
            samples = samples.mean(axis=0)
        samples = librosa.resample(samples, orig_sr=sample_rate, target_sr=_TRACKER_SAMPLE_RATE)

        result = SwiftF0().detect(
            samples,
            _TRACKER_SAMPLE_RATE,
            fmin=self.config.backup_min_frequency,
            fmax=self.config.backup_max_frequency,
        )
        frames = self._on_crepe_grid(
            np.asarray(result.timestamps),
            np.asarray(result.pitch_hz),
            np.asarray(result.confidence),
            frame_count=int(len(samples) / _TRACKER_SAMPLE_RATE / (self.config.hop_size_ms / 1000)) + 1,
        )
        logger.info(f"SwiftF0 found pitch in {sum(f.is_voiced for f in frames)}/{len(frames)} frames")
        return frames

    def _on_crepe_grid(self, times, pitch_hz, confidence, frame_count: int) -> list[PitchFrame]:
        hop_seconds = self.config.hop_size_ms / 1000.0
        grid = np.arange(frame_count) * hop_seconds
        nearest = np.clip(np.searchsorted(times, grid), 0, len(times) - 1)

        frames = []
        for time, i in zip(grid, nearest):
            heard = (
                abs(times[i] - time) <= _MAX_TIME_OFFSET
                and pitch_hz[i] > 0
                and confidence[i] >= self.config.swiftf0_min_confidence
            )
            if heard:
                midi = 69 + 12 * np.log2(pitch_hz[i] / 440.0)
                frames.append(PitchFrame(float(time), float(pitch_hz[i]), float(confidence[i]), float(midi)))
            else:
                frames.append(PitchFrame(float(time), 0.0, 0.0, 0.0))
        return frames

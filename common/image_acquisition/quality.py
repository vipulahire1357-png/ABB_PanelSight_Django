import cv2
import numpy as np
from PIL import Image

from .contracts import Dimensions, ImageLimits, QualityMetrics


def assess_quality(image: Image.Image, limits: ImageLimits):
    # Bound analysis memory and make the sampling rule reproducible.
    width, height = image.size
    scale = min(1.0, 1024 / max(width, height))
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    sampled = image.resize(size, Image.Resampling.BOX) if size != image.size else image
    gray = cv2.cvtColor(np.asarray(sampled, dtype=np.uint8), cv2.COLOR_RGB2GRAY)
    blur = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    dark = float(np.mean(gray <= 30))
    bright = float(np.mean(gray >= 225))
    metrics = QualityMetrics(round(blur, 4), round(float(gray.mean()), 4),
                             round(dark, 6), round(bright, 6), Dimensions(*size))
    warnings = []
    if blur < limits.blur_threshold:
        warnings.append("Image may be blurred. Consider a sharper capture.")
    if dark >= limits.dark_fraction:
        warnings.append("A large area is dark. Consider improving exposure.")
    if bright >= limits.bright_fraction:
        warnings.append("A large area is bright. Consider reducing exposure.")
    return metrics, tuple(warnings)

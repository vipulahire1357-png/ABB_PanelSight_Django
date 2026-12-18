"""Measure local processing on a synthetic image. No provider calls or disk writes."""
import io
import time

import numpy as np
from PIL import Image

from common.image_acquisition.contracts import Crop, ImageLimits
from common.image_acquisition.cropping import crop_image
from common.image_acquisition.decoding import decode_image
from common.image_acquisition.quality import assess_quality


def main():
    width, height = 4000, 3000
    pixels = np.empty((height, width, 3), dtype=np.uint8)
    pixels[:, :, 0] = np.arange(width, dtype=np.uint16) % 256
    pixels[:, :, 1] = (np.arange(height, dtype=np.uint16) % 256)[:, None]
    pixels[:, :, 2] = 100
    with io.BytesIO() as buffer, Image.fromarray(pixels) as image:
        image.save(buffer, "JPEG", quality=90)
        data = buffer.getvalue()
    del pixels
    limits = ImageLimits(20 * 1024 * 1024, 24_000_000, 16000, 32, 32, 60, 0.35, 0.35)
    start = time.perf_counter()
    decoded = decode_image(data, limits)
    decoded_at = time.perf_counter()
    with crop_image(decoded.rgb, Crop(500, 400, 1200, 900)) as roi:
        metrics, warnings = assess_quality(roi, limits)
        with io.BytesIO() as buffer:
            roi.save(buffer, "PNG", compress_level=3)
            crop_bytes = len(buffer.getvalue())
    end = time.perf_counter()
    decoded.rgb.close()
    print(f"Synthetic {width}x{height} JPEG: {len(data)} bytes")
    print(f"Decode and normalize: {(decoded_at - start) * 1000:.1f} ms")
    print(f"Crop, quality and PNG encode: {(end - decoded_at) * 1000:.1f} ms")
    print(f"Crop PNG: {crop_bytes} bytes; warnings: {len(warnings)}; "
          f"sample: {metrics.sample_dimensions.width}x{metrics.sample_dimensions.height}")


if __name__ == "__main__":
    main()

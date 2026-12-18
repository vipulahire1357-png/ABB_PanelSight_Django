"""Versioned, JSON-serializable contracts. Coordinates use integer pixel edges."""
from dataclasses import asdict, dataclass

SCHEMA_VERSION = "1.0"


@dataclass(frozen=True)
class ImageLimits:
    max_bytes: int
    max_pixels: int
    max_side: int
    min_side: int
    min_crop_side: int
    blur_threshold: float
    dark_fraction: float
    bright_fraction: float


@dataclass(frozen=True)
class Dimensions:
    width: int
    height: int


@dataclass(frozen=True)
class Crop:
    x: int
    y: int
    width: int
    height: int

    def box(self):
        return (self.x, self.y, self.x + self.width, self.y + self.height)


@dataclass(frozen=True)
class Orientation:
    exif: int
    original_to_normalized: tuple[tuple[int, int, int], tuple[int, int, int]]


@dataclass(frozen=True)
class SourceMetadata:
    source_image_id: str
    source_sha256: str
    normalized_image_id: str
    normalized_sha256: str
    original_dimensions: Dimensions
    normalized_dimensions: Dimensions
    orientation: Orientation
    source_format: str

    def as_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class QualityMetrics:
    laplacian_variance: float
    mean_luminance: float
    dark_fraction: float
    bright_fraction: float
    sample_dimensions: Dimensions


@dataclass(frozen=True)
class AcquisitionOutput:
    acquisition_id: str
    schema_version: str
    method: str
    source: SourceMetadata
    crop: Crop
    crop_dimensions: Dimensions
    cropped_image_id: str
    cropped_sha256: str
    quality: QualityMetrics
    quality_warnings: tuple[str, ...]
    status: str
    created_at: str

    def as_dict(self):
        return asdict(self)


def output_from_dict(data) -> AcquisitionOutput:
    """Rehydrate the versioned contract for downstream Python consumers."""
    if data.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("Unsupported acquisition schema version.")
    source = data["source"]
    orientation = source["orientation"]
    quality = data["quality"]
    return AcquisitionOutput(
        acquisition_id=data["acquisition_id"], schema_version=data["schema_version"],
        method=data["method"],
        source=SourceMetadata(
            source["source_image_id"], source["source_sha256"], source["normalized_image_id"],
            source["normalized_sha256"], Dimensions(**source["original_dimensions"]),
            Dimensions(**source["normalized_dimensions"]),
            Orientation(orientation["exif"], tuple(tuple(row) for row in
                                                  orientation["original_to_normalized"])),
            source["source_format"],
        ),
        crop=Crop(**data["crop"]), crop_dimensions=Dimensions(**data["crop_dimensions"]),
        cropped_image_id=data["cropped_image_id"], cropped_sha256=data["cropped_sha256"],
        quality=QualityMetrics(
            quality["laplacian_variance"], quality["mean_luminance"], quality["dark_fraction"],
            quality["bright_fraction"], Dimensions(**quality["sample_dimensions"]),
        ),
        quality_warnings=tuple(data["quality_warnings"]), status=data["status"],
        created_at=data["created_at"],
    )

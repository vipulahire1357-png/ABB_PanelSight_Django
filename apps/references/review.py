"""Human review data is separate from the immutable engine result."""

import io
import re
from typing import Literal

import numpy as np
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from inspection_engine.annotation import annotate_png
from inspection_engine.schemas import (
    DeviceObservation,
    FerruleGroups,
    FerruleObservation,
    ObservationStatus,
    Row,
    TextObservation,
    Visibility,
)

Box = tuple[int, int, int, int]
ID = r"^(?:[A-Za-z][A-Za-z0-9_-]{0,78}|m-[0-9a-f-]{36})$"


class ReviewModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class ReviewedText(ReviewModel):
    id: str = Field(pattern=ID, max_length=80)
    text: str = Field(default="", max_length=240)
    bbox: list[int] | None = None


class ReviewedFerrule(ReviewedText):
    row: Literal["upper", "lower", "unassigned"]


class Review(ReviewModel):
    device_count: int | None = Field(default=None, ge=0, le=100)
    device_bbox: list[int] | None = None
    device_id: ReviewedText
    ferrules: list[ReviewedFerrule] = Field(default_factory=list, max_length=128)
    rows: dict[str, Literal["unresolved", "present", "empty"]]
    resolutions: dict[str, str] = Field(default_factory=dict, max_length=256)

    @model_validator(mode="after")
    def unique_ids(self):
        ids = [self.device_id.id, *(f.id for f in self.ferrules)]
        if len(ids) != len(set(ids)) or set(self.rows) != {"upper", "lower"}:
            raise ValueError("Observation identities and row definitions must be unique.")
        return self


def initial_review(result):
    device = result.device
    label = device.device_id if device else None
    return {
        "device_count": device.reported_device_count if device else None,
        "device_bbox": list(device.bbox) if device and device.bbox else None,
        "device_id": {"id": label.observation_id if label else "d-id",
                      "text": (label.text or "") if label else "",
                      "bbox": list(label.bbox) if label and label.bbox else None},
        "ferrules": [{"id": f.observation_id, "text": f.text or "", "row": f.row.value,
                      "bbox": list(f.bbox) if f.bbox else None} for f in result.ferrules.all()],
        "rows": {"upper": "unresolved", "lower": "unresolved"},
        "resolutions": {},
    }


def required_resolutions(result):
    needed = {}
    if result.device and result.device.status != ObservationStatus.OK:
        needed["device"] = f"Device status: {result.device.status.value}"
    observations = list(result.ferrules.all())
    if result.device and result.device.device_id:
        observations.append(result.device.device_id)
    for observation in observations:
        if observation.status != ObservationStatus.OK:
            needed[observation.observation_id] = f"Observation status: {observation.status.value}"
    for index, issue in enumerate(result.issues):
        if issue.severity.value in {"review", "error", "warning"}:
            needed[f"issue-{index}"] = f"{issue.code}: {issue.message}"
    return needed


def parse_review(data, result, *, final=False):
    try:
        # JSON arrays are expected for boxes. Strict integer validation rejects booleans.
        review = Review.model_validate(data)
    except ValidationError:
        raise ValueError("The review contains invalid fields or duplicate identifiers.") from None
    width, height = result.image.width, result.image.height
    boxes = [review.device_bbox, review.device_id.bbox, *(f.bbox for f in review.ferrules)]
    for box in boxes:
        if box is not None and (len(box) != 4 or min(box) < 0 or box[0] >= box[2]
                                or box[1] >= box[3] or box[2] > width or box[3] > height):
            raise ValueError("Every bounding box must be inside the crop with positive dimensions.")
    source_ids = {f.observation_id for f in result.ferrules.all()}
    source_label = result.device.device_id.observation_id if result.device and result.device.device_id else "d-id"
    for ident in [review.device_id.id, *(f.id for f in review.ferrules)]:
        if ident not in source_ids | {source_label} and not re.fullmatch(r"m-[0-9a-f-]{36}", ident):
            raise ValueError("New observations must use a new manual identifier.")
    if review.device_id.id != source_label or any(f.id == source_label for f in review.ferrules):
        raise ValueError("The device ID observation identity must be preserved.")
    needed = required_resolutions(result)
    if set(review.resolutions) - set(needed) or any(len(v) > 500 for v in review.resolutions.values()):
        raise ValueError("Invalid issue resolution.")
    for f in review.ferrules:
        f.text = f.text.strip()
    review.device_id.text = review.device_id.text.strip()
    for key in review.resolutions:
        review.resolutions[key] = review.resolutions[key].strip()
    # Same center-x then center-y ordering as engine validation, with ID as a tie breaker.
    def order(f):
        b = f.bbox
        return (b is None, (b[0] + b[2]) if b else 0, (b[1] + b[3]) if b else 0, f.id)
    review.ferrules.sort(key=lambda f: ({"upper": 0, "lower": 1, "unassigned": 2}[f.row], order(f)))
    if final:
        if review.device_count != 1 or not review.device_bbox or not review.device_id.bbox or not review.device_id.text:
            raise ValueError("Confirm one device and its readable Device ID and bounding boxes.")
        d, label = review.device_bbox, review.device_id.bbox
        if not (d[0] <= label[0] < label[2] <= d[2] and d[1] <= label[1] < label[3] <= d[3]):
            raise ValueError("The Device ID box must be inside the device box.")
        if any(f.row == "unassigned" or not f.text or not f.bbox for f in review.ferrules):
            raise ValueError("Resolve all unassigned, unreadable or unlocated ferrules.")
        band = (d[3] - d[1]) * 0.25
        for f in review.ferrules:
            center_y = (f.bbox[1] + f.bbox[3]) / 2
            if (f.row == "upper" and center_y > d[3] - band
                    or f.row == "lower" and center_y < d[1] + band):
                raise ValueError("A ferrule row conflicts with its position relative to the device.")
        for row in ("upper", "lower"):
            count = sum(f.row == row for f in review.ferrules)
            if review.rows[row] != ("present" if count else "empty"):
                raise ValueError("Confirm each row as present or explicitly empty.")
            texts = [f.text.casefold() for f in review.ferrules if f.row == row]
            if len(texts) != len(set(texts)):
                raise ValueError("Ferrule identifiers must be unique within each row.")
        boxes = [f.bbox for f in review.ferrules]
        for index, a in enumerate(boxes):
            for b in boxes[index + 1:]:
                overlap = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
                area = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - overlap
                if overlap / area > 0.6:
                    raise ValueError("Ferrule boxes overlap too closely. Resolve the association.")
        if any(len(review.resolutions.get(key, "")) < 3 for key in needed):
            raise ValueError("Resolve every recorded uncertainty with a review explanation.")
    return review.model_dump(mode="json")


def review_changes(before, after):
    def entries(value):
        data = {"device": {"bbox": value["device_bbox"], "count": value["device_count"]},
                value["device_id"]["id"]: value["device_id"]}
        data.update({f["id"]: f for f in value["ferrules"]})
        data.update({f"row-{k}": v for k, v in value["rows"].items()})
        data.update({f"resolution-{k}": v for k, v in value["resolutions"].items()})
        return data
    a, b = entries(before), entries(after)
    return [(key, a.get(key), b.get(key)) for key in sorted(a.keys() | b.keys()) if a.get(key) != b.get(key)]


def reviewed_annotation(crop, result, review):
    """Render a temporary human-reviewed view; never modify or persist the AI result."""
    device_id = review["device_id"]
    device = DeviceObservation(bbox=review["device_bbox"], status=ObservationStatus.OK,
                               visibility=Visibility.VISIBLE, reported_device_count=1,
                               device_id=TextObservation(observation_id=device_id["id"], text=device_id["text"],
                                                         bbox=device_id["bbox"], status=ObservationStatus.OK))
    groups = FerruleGroups()
    for row in ("upper", "lower", "unassigned"):
        observations = [f for f in review["ferrules"] if f["row"] == row]
        setattr(groups, row, [FerruleObservation(observation_id=f["id"], text=f["text"], bbox=f["bbox"],
                                                row=Row(row), position=i if row != "unassigned" else None,
                                                status=ObservationStatus.OK)
                              for i, f in enumerate(observations, 1)])
    derivative = result.model_copy(update={"device": device, "ferrules": groups})
    with Image.open(io.BytesIO(crop)) as image:
        return annotate_png(np.asarray(image.convert("RGB")), derivative)

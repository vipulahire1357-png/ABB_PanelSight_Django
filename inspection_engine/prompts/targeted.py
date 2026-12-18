"""Targeted OCR and presence prompts (Set-of-Mark aware), versions targeted_ocr.v1 / presence.v1."""
from __future__ import annotations

TARGETED_OCR_PROMPT_VERSION = "targeted_ocr.v1"
PRESENCE_PROMPT_VERSION = "presence.v1"

TARGETED_OCR_STATIC = """TASK
Numbered thin boxes such as [1], [2] mark objects in this image. Read only the identifier physically visible inside the referenced box.
Copy text exactly. Keep case, punctuation, hyphens, prefixes and suffixes. Never infer or complete missing characters. Use null if not fully readable.
legibility: legible, partially_legible, illegible. status: ok, unreadable, ambiguous, occluded, partially_visible.
OUTPUT JSON
{"marker":int,"text":str|null,"legibility":"...","status":"..."}"""

PRESENCE_STATIC = """TASK
A numbered thin box marks a region of this image. Report whether a physical ferrule (wire end marker) is visibly present inside the referenced box.
visibly_present: a ferrule is clearly visible. visibly_absent: the region is clearly visible and contains no ferrule. uncertain: cannot decide. not_assessable: region obscured, too dark, blurred or cut off.
region_visibility: sufficient or insufficient. Do not guess.
OUTPUT JSON
{"marker":int,"presence":"...","region_visibility":"..."}"""


def targeted_ocr_dynamic(marker: int, with_overlay: bool) -> str:
    if with_overlay:
        return (f"Read the identifier physically visible inside box [{marker}]. "
                f"Return only the observed value and legibility status. Do not infer missing characters. "
                f"Set marker to {marker}.")
    return (f"Read the identifier on the object at the centre of this image. Return only the observed value "
            f"and legibility status. Do not infer missing characters. Set marker to {marker}.")


def presence_dynamic(marker: int) -> str:
    return f"Assess box [{marker}] only. Set marker to {marker}."

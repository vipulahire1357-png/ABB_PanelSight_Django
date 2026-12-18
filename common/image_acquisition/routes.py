import re

UPLOAD_PATH = re.compile(r"^/image-acquisitions/(setup|inspection)/upload/$")
PURPOSES = {"setup": "setup", "inspection": "inspection"}


def upload_purpose(path):
    match = UPLOAD_PATH.fullmatch(path)
    return match.group(1) if match else None

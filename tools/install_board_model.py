"""Download and verify the pinned optional board-segmentation weights."""
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from board_proposal import MODEL_PATH, MODEL_REVISION, MODEL_SHA256


def main():
    MODEL_PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if MODEL_PATH.exists() and sha256(MODEL_PATH.read_bytes()).hexdigest() == MODEL_SHA256:
        print(f"Verified {MODEL_PATH}")
        return
    url = f"https://huggingface.co/Xenova/clipseg-rd64-refined/resolve/{MODEL_REVISION}/onnx/model_quantized.onnx"
    digest = sha256()
    with NamedTemporaryFile(dir=MODEL_PATH.parent, delete=False) as target:
        temporary = Path(target.name)
    try:
        with urlopen(url, timeout=90) as source, temporary.open("wb") as output:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
                output.write(chunk)
        if digest.hexdigest() != MODEL_SHA256:
            raise SystemExit("The downloaded model does not match the reference SHA-256.")
        temporary.replace(MODEL_PATH)
        print(f"Installed {MODEL_PATH}")
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    main()

"""Pinned potion-base-2M static word vectors. Run this module once before startup."""

import hashlib
import json
import urllib.request
from pathlib import Path

import numpy as np

root = Path(__file__).parent / "weights"
url = "https://huggingface.co/minishlab/potion-base-2M/resolve/389b9f64be5aa4ae7a6bc6fe95ef20ce485ae5da/"
hashes = {
    "tokenizer.json": "e67e803f624fb4d67dea1c730d06e1067e1b14d830e2c2202569e3ef0f70bb50",
    "model.safetensors": "f95ffde02ad06f63ae38eb9d400038cd5ccaf8411ec3cb650c6025113f96cbb8",
}


def load(download=False):
    for name, expected in hashes.items():
        path = root / name
        if not path.exists() and not download:
            return None
        data = (
            path.read_bytes()
            if path.exists()
            else urllib.request.urlopen(url + name, timeout=60).read()
        )
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("Unexpected weights checksum")
        if not path.exists():
            root.mkdir(exist_ok=True)
            path.write_bytes(data)
    vocab = json.loads((root / "tokenizer.json").read_bytes())["model"]["vocab"]
    # Exact tensor layout of the verified checkpoint above.
    matrix = np.frombuffer(data, dtype="<f4", offset=88).reshape(29528, 64)

    def encode(words):
        ids = []
        for word in words:
            if len(word) > 100:
                continue
            start = 0
            while start < len(word):
                for end in range(len(word), start, -1):
                    token = ("" if start == 0 else "##") + word[start:end]
                    if token in vocab:
                        ids.append(vocab[token])
                        start = end
                        break
                else:
                    break
        return matrix[ids].mean(axis=0) if ids else np.zeros(64, dtype="f")

    return encode


if __name__ == "__main__":
    load(True)
    print("Verified potion-base-2M")

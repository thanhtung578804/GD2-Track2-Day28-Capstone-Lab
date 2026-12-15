#!/usr/bin/env python3
"""Tải mô hình embedding 384 chiều vào ./models (gọi bởi `make models`).

- Chỉ dùng thư viện chuẩn: không cần cài huggingface_hub trên máy host.
- Idempotent: file đã có và đúng kích thước thì bỏ qua; tải vào *.part rồi mới đổi tên.
- Chỉ tải file vLLM cần (config, tokenizer, safetensors, cấu hình pooling của sentence-transformers),
  bỏ onnx/openvino/tf/pytorch_model.bin.
- Ghi `models/<tên>/.download.json` (repo, revision sha) để biết chính xác bản đã dùng.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REPO = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
HF = "https://huggingface.co"
UA = {"User-Agent": "day28-capstone-model-downloader"}
WANTED_EXT = (".json", ".txt", ".model", ".safetensors")
SKIP_DIRS = ("onnx/", "openvino/")


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def _download(url: str, dest: Path, size: int | None) -> None:
    part = dest.with_name(dest.name + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=120) as resp, part.open("wb") as out:
        done, step = 0, 100 << 20
        while chunk := resp.read(1 << 20):
            out.write(chunk)
            if size and (done + len(chunk)) // step > done // step:
                print(f"    {(done + len(chunk)) >> 20}/{size >> 20} MiB", flush=True)
            done += len(chunk)
    if size is not None and part.stat().st_size != size:
        part.unlink()
        raise RuntimeError(f"kích thước không khớp: {dest.name}")
    part.replace(dest)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=DEFAULT_REPO)
    ap.add_argument("--revision", default="main")
    ap.add_argument("--out", default=str(ROOT / "models"))
    args = ap.parse_args()

    name = args.repo.split("/")[-1]
    target = Path(args.out) / name
    meta = _get_json(f"{HF}/api/models/{args.repo}/revision/{args.revision}?blobs=true")
    sha = meta.get("sha", args.revision)

    files = [
        s for s in meta.get("siblings", [])
        if s["rfilename"].endswith(WANTED_EXT) and not s["rfilename"].startswith(SKIP_DIRS)
    ]
    if not any(s["rfilename"] == "model.safetensors" for s in files):
        print("ERROR: repo không có model.safetensors", file=sys.stderr)
        return 1

    print(f"[models] {args.repo}@{sha[:12]} -> {target} ({len(files)} file)")
    fetched = 0
    for s in files:
        rel, size = s["rfilename"], s.get("size")
        dest = target / rel
        if dest.exists() and (size is None or dest.stat().st_size == size):
            continue
        print(f"  - {rel}")
        _download(f"{HF}/{args.repo}/resolve/{sha}/{rel}", dest, size)
        fetched += 1

    (target / ".download.json").write_text(
        json.dumps({"repo": args.repo, "revision": sha, "files": sorted(s["rfilename"] for s in files)}, indent=2),
        encoding="utf-8",
    )
    cfg = json.loads((target / "config.json").read_text(encoding="utf-8"))
    print(f"[models] xong: tải mới {fetched}, hidden_size={cfg.get('hidden_size')}")
    if cfg.get("hidden_size") != 384:
        print("ERROR: mô hình không phải 384 chiều", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

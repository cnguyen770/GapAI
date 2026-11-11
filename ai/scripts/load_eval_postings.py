import json
import os
import sys
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
POSTINGS_DIR = REPO_ROOT / "evals" / "postings"
LABELS_DIR = REPO_ROOT / "evals" / "labels"


def metadata(posting_id: str) -> dict:
    path = LABELS_DIR / f"{posting_id}.json"
    if not path.exists():
        return {"external_id": posting_id}
    label = json.loads(path.read_text(encoding="utf-8"))
    return {
        "company": label.get("company"),
        "title": label.get("role"),
        "external_id": label.get("id", posting_id),
    }


def main() -> int:
    base_url = os.environ.get("INGEST_URL", "http://localhost:5080").rstrip("/")
    files = sorted(POSTINGS_DIR.glob("*.txt"))
    if not files:
        print(f"no postings found in {POSTINGS_DIR}", file=sys.stderr)
        return 1

    failures = 0
    with httpx.Client(timeout=30) as client:
        for path in files:
            text = path.read_text(encoding="utf-8")
            try:
                response = client.post(
                    f"{base_url}/postings", json={"text": text, **metadata(path.stem)}
                )
            except httpx.HTTPError as exc:
                print(f"{path.stem}\terror\t{exc}", file=sys.stderr)
                failures += 1
                continue
            if response.status_code not in (200, 202):
                print(f"{path.stem}\tHTTP {response.status_code}\t{response.text}", file=sys.stderr)
                failures += 1
                continue
            body = response.json()
            print(f"{path.stem}\t{body['id']}\t{body['status']}\tduplicate={body['duplicate']}")

    print(f"{len(files) - failures}/{len(files)} postings accepted", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

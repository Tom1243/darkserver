"""Read-only verification of pinned game inputs and historical client backups."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

PROFILE = Path(__file__).resolve().parents[1] / "content/baselines/selfbuilt-v220.json"


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        result = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
        return result.hexdigest()


def inspect_client(root: Path, profile: dict) -> dict:
    findings = {}
    for relative, evidence in profile["client_files"].items():
        target = root / relative
        original = evidence.get("original_sha256")
        matches = []
        for path in (target, target.with_name(target.name + ".before-English")):
            if not path.is_file():
                continue
            fingerprint = digest(path)
            packages = [name for name, value in evidence.get("english_packages", {}).items()
                        if value == fingerprint]
            if fingerprint == original:
                status = "matches_installer_original"
            elif packages:
                status = "known_english"
            elif fingerprint == evidence.get("pre_mang_reference_sha256"):
                status = "pre_mang_reference_only"
            else:
                status = "unknown"
            matches.append({"path": path.relative_to(root).as_posix(), "sha256": fingerprint,
                            "status": status, "packages": packages})
        findings[relative] = {"candidates": matches, "expected_original": original}
    return findings


def verify_revision(repo: Path, profile: dict) -> None:
    for path, expected in profile["server_content"].items():
        actual = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "--verify",
             f"{profile['game_content_revision']}:{path}"], text=True).strip()
        if actual != expected:
            raise ValueError(f"pinned server object mismatch for {path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client-root", type=Path, help="Installed game folder containing Data")
    parser.add_argument("--repo", default=PROFILE.parents[2], type=Path)
    args = parser.parse_args()
    profile = json.loads(PROFILE.read_text(encoding="utf-8"))
    verify_revision(args.repo, profile)
    report = {"verified_revision": profile["game_content_revision"], "complete_client": False}
    if args.client_root:
        if not (args.client_root / "Data").is_dir():
            parser.error("--client-root must contain Data")
        report["client_files"] = inspect_client(args.client_root, profile)
    print(json.dumps(report, indent=2))

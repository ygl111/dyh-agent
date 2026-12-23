import argparse
import os
import shutil
from pathlib import Path


STAGING_NAME = ".restore-staging"
ROLLBACK_NAME = ".restore-rollback"


def activate_staged_storage(root: Path) -> None:
    root = root.resolve()
    staging = root / STAGING_NAME
    rollback = root / ROLLBACK_NAME
    if not staging.is_dir():
        raise FileNotFoundError("Staged storage directory is missing")
    if rollback.exists():
        shutil.rmtree(rollback)
    rollback.mkdir()
    originals = [item for item in root.iterdir() if item not in {staging, rollback}]
    activated: list[Path] = []
    try:
        for item in originals:
            os.replace(item, rollback / item.name)
        for item in list(staging.iterdir()):
            destination = root / item.name
            os.replace(item, destination)
            activated.append(destination)
    except Exception:
        for item in reversed(activated):
            if item.exists():
                os.replace(item, staging / item.name)
        for item in list(rollback.iterdir()):
            os.replace(item, root / item.name)
        raise
    staging.rmdir()
    shutil.rmtree(rollback)


def main() -> None:
    parser = argparse.ArgumentParser(prog="resumematch-storage-restore")
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    activate_staged_storage(args.root)


if __name__ == "__main__":
    main()

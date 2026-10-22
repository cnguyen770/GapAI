import argparse
import sys
from collections import Counter
from pathlib import Path

from pydantic import ValidationError

from app.evals.labels import (
    EVALS_DIR,
    ID_RE,
    Label,
    SplitError,
    assign_splits,
    check_labels,
    label_path,
    load_labels,
    posting_path,
    save_label,
)
from app.skills import find_skills


def cmd_add(args: argparse.Namespace, evals_dir: Path) -> int:
    if not ID_RE.match(args.id):
        print(f"error: id {args.id!r} must be lowercase letters, digits, - or _", file=sys.stderr)
        return 1
    if label_path(evals_dir, args.id).exists():
        print(f"error: label {args.id!r} already exists", file=sys.stderr)
        return 1
    try:
        text = args.file.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"error: cannot read {args.file}: {exc}", file=sys.stderr)
        return 1

    target = posting_path(evals_dir, args.id)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")

    label = Label(
        id=args.id,
        company=args.company,
        role=args.role,
        source_url=args.url,
        split=None,
        status="draft",
        required_skills=[],
        preferred_skills=find_skills(text),
        min_years_experience=None,
        degree="unspecified",
        clearance="unspecified",
        role_type=None,
        notes=None,
    )
    path = save_label(evals_dir, label)
    print(f"wrote {target}")
    print(f"wrote {path} (draft)")
    print(f"keyword matches ({len(label.preferred_skills)}): {', '.join(label.preferred_skills)}")
    return 0


def cmd_list(args: argparse.Namespace, evals_dir: Path) -> int:
    try:
        labels = load_labels(evals_dir)
    except (ValidationError, ValueError) as exc:
        print(f"error: {exc}\nrun `python -m app.evals.label check`", file=sys.stderr)
        return 1
    width = max([len(label.id) for label in labels] + [2])
    print(f"{'id':<{width}}  {'split':<8}  status")
    for label in labels:
        print(f"{label.id:<{width}}  {label.split or '-':<8}  {label.status}")
    status = Counter(label.status for label in labels)
    split = Counter(label.split for label in labels)
    print(
        f"\n{len(labels)} postings: {status['done']} done, {status['draft']} draft | "
        f"dev {split['dev']}, heldout {split['heldout']}, unassigned {split[None]}"
    )
    return 0


def cmd_split(args: argparse.Namespace, evals_dir: Path) -> int:
    try:
        labels = load_labels(evals_dir)
        changed = assign_splits(labels, args.heldout, args.seed)
    except SplitError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (ValidationError, ValueError) as exc:
        print(f"error: {exc}\nrun `python -m app.evals.label check`", file=sys.stderr)
        return 1
    for label in changed:
        save_label(evals_dir, label)
        print(f"{label.id}: {label.split}")
    print(f"{len(changed)} labels updated")
    return 0


def cmd_check(args: argparse.Namespace, evals_dir: Path) -> int:
    errors, warnings = check_labels(evals_dir)
    for warning in warnings:
        print(f"warning: {warning}")
    for error in errors:
        print(f"error: {error}")
    print(f"{len(errors)} errors, {len(warnings)} warnings")
    return 1 if errors else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.evals.label")
    sub = parser.add_subparsers(dest="command", required=True)

    add = sub.add_parser("add", help="add a posting and a draft label")
    add.add_argument("id")
    add.add_argument("--file", type=Path, required=True)
    add.add_argument("--company", required=True)
    add.add_argument("--role", required=True)
    add.add_argument("--url")
    add.set_defaults(func=cmd_add)

    ls = sub.add_parser("list", help="list postings with split and status")
    ls.set_defaults(func=cmd_list)

    split = sub.add_parser("split", help="assign done postings to dev/heldout")
    split.add_argument("--heldout", type=int, required=True)
    split.add_argument("--seed", type=int, default=42)
    split.set_defaults(func=cmd_split)

    check = sub.add_parser("check", help="validate every label file")
    check.set_defaults(func=cmd_check)
    return parser


def main(argv: list[str] | None = None, *, evals_dir: Path = EVALS_DIR) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args, evals_dir)


if __name__ == "__main__":
    sys.exit(main())

# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Command line: ``revcite plan | register | revisions | log``.

Exit codes: 0 success, 1 error, 2 usage error, 3 audit-log verification failed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from revcite import __version__
from revcite.clock import from_ms, iso, parse_iso
from revcite.errors import RevciteError
from revcite.model import Plan
from revcite.registry import Registry

__all__ = ["main"]

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_VERIFY_FAILED = 3
DEFAULT_REGISTRY = ".revcite"

Handler = Callable[[Registry, argparse.Namespace], int]


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line and return the exit code."""
    args = _parser().parse_args(argv)
    handler: Handler = args.handler
    try:
        with Registry.open(args.registry, create=args.create) as registry:
            return handler(registry, args)
    except (RevciteError, OSError, ValueError) as exc:
        print(f"revcite: error: {exc}", file=sys.stderr)
        return EXIT_ERROR


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="revcite", description="Document-control-grade versioning for RAG (alpha)."
    )
    parser.add_argument("--version", action="version", version=f"revcite {__version__}")
    parser.add_argument(
        "--registry",
        default=os.environ.get("REVCITE_REGISTRY", DEFAULT_REGISTRY),
        help="registry folder (default: $REVCITE_REGISTRY, else ./.revcite)",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    plan = commands.add_parser("plan", help="show what registering a file would do; writes nothing")
    _file_arguments(plan)
    plan.set_defaults(handler=_cmd_plan, create=True)

    register = commands.add_parser(
        "register", help="record a file as a new revision (registry only, no vector store)"
    )
    _file_arguments(register)
    register.add_argument("--label", help='customer revision text, for example "Rev.B"')
    register.add_argument(
        "--valid-from", help="effective date, ISO 8601 with offset (default: now)"
    )
    register.add_argument("--title")
    register.add_argument("--doc-number")
    register.add_argument("--actor", help="who performs the action (an opaque user id)")
    register.add_argument("--created-by")
    register.add_argument("--approved-by")
    register.add_argument("--change-note")
    register.add_argument("--source-uri")
    register.add_argument(
        "--confirm", action="store_true", help="register although the plan needs confirmation"
    )
    register.set_defaults(handler=_cmd_register, create=True)

    revisions = commands.add_parser("revisions", help="list the revisions of a document")
    revisions.add_argument("-n", "--namespace", default="default")
    revisions.add_argument("-d", "--doc-id", required=True)
    revisions.add_argument("--json", action="store_true")
    revisions.set_defaults(handler=_cmd_revisions, create=False)

    log = commands.add_parser("log", help="show the audit log")
    log.add_argument("--after", type=int, default=0, help="only events after this number")
    log.add_argument("--limit", type=int)
    log.add_argument("--verify", action="store_true", help="verify the hash chain and the tables")
    log.add_argument("--expected-head", help="a head hash kept elsewhere, to detect truncation")
    log.add_argument("--shallow", action="store_true", help="verify the chain only")
    log.add_argument("--json", action="store_true")
    log.set_defaults(handler=_cmd_log, create=False)

    export = commands.add_parser("export", help="export the document register")
    export.add_argument("--format", choices=["csv", "json", "prov-json"], default="csv")
    export.add_argument("-n", "--namespace", help="only this namespace (default: all)")
    export.add_argument("-o", "--output", type=Path, help="write to this file (default: stdout)")
    export.set_defaults(handler=_cmd_export, create=False)
    return parser


def _file_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("file", type=Path, help="the original file")
    parser.add_argument("-n", "--namespace", default="default")
    parser.add_argument("-d", "--doc-id", help="document id (default: the file name)")
    parser.add_argument(
        "--text", type=Path, help="UTF-8 text extracted from the file (for near-duplicates)"
    )
    parser.add_argument("--mime")
    parser.add_argument("--scope", choices=["namespace", "registry"], default="namespace")
    parser.add_argument(
        "--auto-link",
        action="store_true",
        help="let a file found to continue another document link to it without review "
        "(off by default: such a link stays pending; ADR 0007)",
    )
    parser.add_argument("--json", action="store_true")


def _make_plan(registry: Registry, args: argparse.Namespace) -> Plan:
    path: Path = args.file
    text = args.text.read_text(encoding="utf-8") if args.text else None
    return registry.plan(
        args.namespace,
        args.doc_id or path.name,
        path,
        text=text,
        mime=args.mime,
        scope=args.scope,
        auto_link=args.auto_link,
    )


def _cmd_plan(registry: Registry, args: argparse.Namespace) -> int:
    plan = _make_plan(registry, args)
    if args.json:
        _print_json(plan.to_dict())
        return EXIT_OK
    print(f"decision: {plan.decision.value} (outcome: {plan.outcome.value})")
    compared = f", compared with revision {plan.current_seq}" if plan.current_seq else ""
    print(f"document: {plan.namespace}/{plan.doc_id}, next revision {plan.next_seq}{compared}")
    print(f"content:  {plan.rev_id} ({plan.size} bytes)")
    for match in plan.duplicates:
        print(f"same bytes as: {match.namespace}/{match.doc_id} revision {match.seq}")
    if plan.label_hint is not None:
        print(f"label in the name: {plan.label_hint.label} (document part: {plan.label_hint.stem})")
    for link in plan.links:
        target = link.target
        kind = "continues" if link.state.value == "auto" else "pending link to"
        rule = f", rule {link.rule}" if link.rule else ""
        score = f", score {target.similarity}" if target.similarity is not None else ""
        print(f"{kind}: {target.namespace}/{target.doc_id} revision {target.seq}{rule}{score}")
    linked = {(link.target.namespace, link.target.doc_id) for link in plan.links}
    for match in plan.candidates:
        if (match.namespace, match.doc_id) in linked:
            continue
        why = f"score {match.similarity}" if match.similarity is not None else "same name"
        print(f"candidate: {match.namespace}/{match.doc_id} revision {match.seq} ({why})")
    if plan.similarity_to_current is not None:
        print(f"similarity to revision {plan.current_seq}: {plan.similarity_to_current}")
    for warning in plan.warnings:
        print(f"warning: {warning}")
    return EXIT_OK


def _cmd_register(registry: Registry, args: argparse.Namespace) -> int:
    plan = _make_plan(registry, args)
    valid_from = from_ms(parse_iso(args.valid_from)) if args.valid_from else None
    revision = registry.register(
        plan,
        args.file,
        label=args.label,
        valid_from=valid_from,
        title=args.title,
        doc_number=args.doc_number,
        actor=args.actor,
        created_by=args.created_by,
        approved_by=args.approved_by,
        change_note=args.change_note,
        source_uri=args.source_uri,
        confirm=args.confirm,
    )
    if args.json:
        _print_json({"decision": plan.decision.value, "revision": revision.to_dict(registry.now())})
        return EXIT_OK
    label = f" ({revision.label})" if revision.label else ""
    print(
        f"{plan.decision.value}: {plan.namespace}/{plan.doc_id} revision {revision.seq}{label}, "
        f"valid from {iso(revision.valid_from)}, status {registry.status(revision).value}"
    )
    return EXIT_OK


def _cmd_revisions(registry: Registry, args: argparse.Namespace) -> int:
    revisions = registry.revisions(args.namespace, args.doc_id)
    if not revisions:
        print(f"revcite: error: no document {args.namespace}/{args.doc_id}", file=sys.stderr)
        return EXIT_ERROR
    now = registry.now()
    if args.json:
        _print_json([revision.to_dict(now) for revision in revisions])
        return EXIT_OK
    print(f"{'rev':>4}  {'label':<16} {'status':<11} {'valid from':<24} {'valid to':<24}")
    for revision in revisions:
        print(
            f"{revision.seq:>4}  {(revision.label or '-'):<16} "
            f"{registry.status(revision).value:<11} {iso(revision.valid_from):<24} "
            f"{iso(revision.valid_to):<24}"
        )
    return EXIT_OK


def _cmd_log(registry: Registry, args: argparse.Namespace) -> int:
    events = registry.log(after=args.after, limit=args.limit)
    report = (
        registry.verify_log(expected_head=args.expected_head, deep=not args.shallow)
        if args.verify
        else None
    )
    if args.json:
        payload: dict[str, object] = {"events": [event.to_dict() for event in events]}
        if report is not None:
            payload["verify"] = {
                "ok": report.ok,
                "events": report.events,
                "head": report.head,
                "problems": list(report.problems),
                "first_bad_seq": report.first_bad_seq,
            }
        _print_json(payload)
    else:
        for event in events:
            rev = "" if event.rev_seq is None else str(event.rev_seq)
            print(
                f"{event.seq:>6}  {iso(event.at)}  {event.type:<17} "
                f"{event.doc_key or '-':<32} {rev:>4}  {event.actor or ''}".rstrip()
            )
        if report is not None:
            verdict = "ok" if report.ok else "FAILED"
            print(f"verify: {verdict} ({report.events} events, head {report.head})")
            for problem in report.problems:
                print(f"problem: {problem}")
    if report is not None and not report.ok:
        return EXIT_VERIFY_FAILED
    return EXIT_OK


def _cmd_export(registry: Registry, args: argparse.Namespace) -> int:
    text = registry.register_export(args.format, namespace=args.namespace)
    if args.output is None:
        sys.stdout.write(text)
    else:
        args.output.write_text(text, encoding="utf-8")
    return EXIT_OK


def _print_json(value: object) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

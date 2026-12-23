import argparse
import getpass
import json

from sqlalchemy import select

from resumematch.core.security import hash_password
from resumematch.db.session import SessionLocal
from resumematch.models import Organization, OrganizationMembership, User
from resumematch.models.enums import MembershipRole
from resumematch.core.config import get_settings
from resumematch.services.task_reliability import recover_stuck_tasks, reliability_report


def create_user(args: argparse.Namespace) -> None:
    password = args.password or getpass.getpass("Password: ")
    with SessionLocal() as session:
        email = args.email.strip().lower()
        if session.scalar(select(User).where(User.email_normalized == email)) is not None:
            raise SystemExit("A user with this email already exists")
        organization = session.scalar(select(Organization).where(Organization.name == args.organization))
        if organization is None:
            organization = Organization(name=args.organization)
            session.add(organization)
            session.flush()
        user = User(
            email_normalized=email,
            password_hash=hash_password(password),
            display_name=args.display_name,
        )
        session.add(user)
        session.flush()
        session.add(
            OrganizationMembership(
                organization_id=organization.id,
                user_id=user.id,
                role=MembershipRole.RECRUITER.value,
            )
        )
        session.commit()
        print(f"Created recruiter {email} in {organization.name}")


def recover_tasks(args: argparse.Namespace) -> None:
    with SessionLocal() as session:
        tasks = recover_stuck_tasks(session, get_settings(), limit=args.limit)
        print(json.dumps({"recovered": len(tasks), "task_ids": [str(x.id) for x in tasks]}))


def print_reliability_report(args: argparse.Namespace) -> None:
    with SessionLocal() as session:
        print(json.dumps(reliability_report(session), ensure_ascii=False, sort_keys=True))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="resumematch")
    subparsers = parser.add_subparsers(dest="command", required=True)
    command = subparsers.add_parser("create-user")
    command.add_argument("--email", required=True)
    command.add_argument("--display-name", required=True)
    command.add_argument("--organization", default="Default Organization")
    command.add_argument("--password")
    command.set_defaults(handler=create_user)
    recover = subparsers.add_parser("recover-stuck-tasks")
    recover.add_argument("--limit", type=int, default=100)
    recover.set_defaults(handler=recover_tasks)
    report = subparsers.add_parser("reliability-report")
    report.set_defaults(handler=print_reliability_report)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    args.handler(args)


if __name__ == "__main__":
    main()


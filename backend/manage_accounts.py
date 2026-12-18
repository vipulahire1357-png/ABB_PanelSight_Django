"""Review and manage accounts from a trusted terminal."""
import argparse
import sys

from .provisioning import initialize, read_password


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("review")
    for name in ("password", "activate", "deactivate"):
        commands.add_parser(name).add_argument("username")
    role = commands.add_parser("role")
    role.add_argument("username")
    role.add_argument("role", type=str.upper, choices=["ADMIN", "INSPECTOR"])
    args = parser.parse_args()
    try:
        initialize()
        from django.contrib.auth import get_user_model

        from apps.accounts.services import AccountError, change_password, change_role, set_active

        if args.command == "review":
            print("Username | Role | Active")
            for user in get_user_model().objects.order_by("username"):
                print(f"{user.username} | {user.role or 'UNASSIGNED'} | {user.is_active}")
            return 0
        if args.command == "password":
            change_password(args.username, read_password())
        elif args.command == "role":
            change_role(args.username, args.role)
        else:
            set_active(args.username, args.command == "activate")
        print("Account updated.")
        return 0
    except (RuntimeError, EOFError, KeyboardInterrupt) as exc:
        print(str(exc) or "Account management cancelled.", file=sys.stderr)
    except Exception as exc:
        from django.apps import apps

        if apps.ready:
            from apps.accounts.services import AccountError

            if isinstance(exc, AccountError):
                print(str(exc), file=sys.stderr)
                return 1
        print("Account management failed. Check configuration and database access.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

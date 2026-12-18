"""Provision an ADMIN or INSPECTOR in an interactive terminal."""
import sys

from .provisioning import initialize, read_password


def main():
    try:
        initialize()
        from apps.accounts.services import AccountError, create_account

        username = input("Username: ").strip()
        role = input("Role (ADMIN or INSPECTOR): ").strip().upper()
        user = create_account(username, role, read_password())
        print(f"Account {user.username} created with role {user.role}.")
        return 0
    except (RuntimeError, EOFError, KeyboardInterrupt) as exc:
        print(str(exc) or "Account creation cancelled.", file=sys.stderr)
    except Exception as exc:
        from django.apps import apps

        if apps.ready:
            from apps.accounts.services import AccountError

            if isinstance(exc, AccountError):
                print(str(exc), file=sys.stderr)
                return 1
        print("Account creation failed. Check configuration and database access.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Review HBN access and manage the shared NITRC session."""

from dataclasses import asdict

from . import emit_json
from ..providers.nitrc import LOGIN, PROJECT_ACCESS


def add_parser(commands):
    parser = commands.add_parser("access", help="Check data access and manage NITRC sign-in")
    actions = parser.add_subparsers(dest="access_command", required=True)
    status = actions.add_parser("status", help="Review NITRC sign-in and resource access")
    status.add_argument("resources", nargs="*", help="Catalog resource IDs")
    status.add_argument("--cohort", help="Limit coverage checks to a saved cohort")
    status.add_argument("--restore", action="store_true", help="Verify a saved NITRC session with the provider")
    sign_in = actions.add_parser("sign-in", help="Use NITRC credentials from the environment")
    sign_in.add_argument("--remember", action="store_true", help="Save the session in the OS credential store")
    actions.add_parser("sign-out", help="Clear the saved NITRC session")


def run(app, args):
    nitrc = app.nitrc
    if args.access_command == "sign-in":
        status = nitrc.sign_in_from_environment(remember=args.remember)
        emit_json(asdict(status))
        return 0 if nitrc.signed_in else 1
    if args.access_command == "sign-out":
        emit_json(asdict(nitrc.sign_out()))
        return 0
    status = nitrc.restore() if args.restore else nitrc.status
    cohort = app.load_cohort(args.cohort) if args.cohort else None
    gaps = app.study.check_access(records=args.resources, cohort=cohort)
    emit_json({
        "nitrc": asdict(status), "nitrc_links": {"sign_in": LOGIN, "project_access": PROJECT_ACCESS},
        "resources": gaps,
    })
    return 0

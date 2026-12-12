"""Find filterable HBN fields from a terminal or pipeline."""

from . import emit_json


def add_parser(commands):
    parser = commands.add_parser("fields", help="Find HBN fields and inspect their valid values")
    actions = parser.add_subparsers(dest="fields_command", required=True)
    find = actions.add_parser("find", help="Search published and locally available fields")
    find.add_argument("query", nargs="?", default="")
    find.add_argument("--resource", metavar="RESOURCE_ID")
    show = actions.add_parser("show", help="Show observed codes or ranges for a field")
    show.add_argument("source", help="Source from fields find, such as public:metadata_r11_1")
    show.add_argument("column")
    show.add_argument("--load-public", action="store_true", help="Fetch the selected public table if needed")
    load = actions.add_parser("load", help="Cache a supported public filter table")
    load.add_argument("resource")


def run(app, args):
    fields = app.fields
    if args.fields_command == "find":
        emit_json(fields.search(args.query, record_id=args.resource))
    elif args.fields_command == "show":
        emit_json(fields.describe(args.source, args.column, load_public=args.load_public).as_dict())
    else:
        table = fields.load(args.resource)
        emit_json({"resource": args.resource, "rows": len(table.rows), "fields": table.columns})
    return 0

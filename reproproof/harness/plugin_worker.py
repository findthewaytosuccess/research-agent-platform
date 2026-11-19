"""Trusted user plugin host. JSON files delimit input, output, and diagnostic streams."""

import importlib
import json
import re
import sys
from pathlib import Path

from jsonschema import Draft202012Validator


class Registration:
    def __init__(self):
        self.tools = {}

    def tool(
        self,
        name,
        description,
        input_schema,
        output_schema,
        handler,
        *,
        operation="table",
    ):
        if operation not in ("table", "walk_forward"):
            raise ValueError("Unsupported execution contract")
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", name) or name in self.tools:
            raise ValueError("Invalid or duplicate tool name")
        if (
            not callable(handler)
            or not isinstance(description, str)
            or not description.strip()
        ):
            raise ValueError("Tool requires a description and a handler")
        for schema in (input_schema, output_schema):
            Draft202012Validator.check_schema(schema)
            if schema.get("type") != "object" or '"$ref"' in json.dumps(schema):
                raise ValueError("Expected self-contained object schema")
        self.tools[name] = (
            dict(
                name=name,
                description=description,
                input_schema=input_schema,
                output_schema=output_schema,
                operation=operation,
            ),
            handler,
        )


def main(base, request_file, result_file):
    sys.dont_write_bytecode = True
    manifest = json.loads((base / "reproproof.plugin.json").read_bytes())
    module, entry = manifest["entry_point"].split(":")
    if not all(x.isidentifier() for x in module.split(".") + [entry]):
        raise ValueError("Invalid entry point")
    sys.path.insert(0, str(base))
    plugin = importlib.import_module(module)
    if not Path(plugin.__file__).resolve().is_relative_to(base):
        raise ValueError("Entry point must be in the package")
    ctx = Registration()
    getattr(plugin, entry)(ctx)
    req = json.loads(request_file.read_bytes())
    if req["action"] == "inspect":
        value = [spec for spec, _ in ctx.tools.values()]
    else:
        spec, fn = ctx.tools[req["name"]]
        Draft202012Validator(spec["input_schema"]).validate(req["arguments"])
        validator = Draft202012Validator(spec["output_schema"])
        if spec["operation"] == "walk_forward":
            rows = req["rows"]
            value = []
            for index in range(req["start"], len(rows)):
                prediction = fn(req["arguments"], rows[:index])
                validator.validate(prediction)
                value.append({"index": index, "prediction": prediction})
        else:
            value = fn(req["arguments"], req["rows"])
            validator.validate(value)
    result_file.write_text(
        json.dumps(value, allow_nan=False, ensure_ascii=False), encoding="utf8"
    )


if __name__ == "__main__":
    main(*(Path(p).resolve() for p in sys.argv[1:]))

"""Bind numeric MCP inputs to actual table observations rather than model-transcribed values."""

import json
import math


def bind_measurements(schema, arguments, workspace, records):
    result = dict(arguments)
    bindings = {}
    for name, spec in schema.get("properties", {}).items():
        numeric_array = spec.get("type") == "array" and spec.get("items", {}).get(
            "type"
        ) in ("number", "integer")
        if not numeric_array or name not in result:
            continue
        link = result[name]
        if (
            not isinstance(link, dict)
            or set(link) != {"from_step", "column"}
            or type(link["from_step"]) is not int
            or not isinstance(link["column"], str)
        ):
            raise ValueError(
                "For measurements use table.inspect on the original data first. Bind this argument as {from_step:step_number,column:exact_value_column}. Literal model values cannot identify a source."
            )
        origin = next(
            (
                r
                for r in records
                if r.get("step") == link["from_step"]
                and r["tool"] == "table.inspect"
                and r["status"] == "observed"
            ),
            None,
        )
        if not origin:
            raise ValueError(
                "Source step must be a successful inspection of this dataset"
            )
        table = json.loads(
            (workspace / origin["folder"] / "observation.json").read_bytes()
        )["selected"]
        column = link["column"]
        if not table or any(column not in row for row in table):
            raise ValueError("Column missing from selected source rows")
        numbers = [float(row[column]) for row in table]
        if any(not math.isfinite(n) for n in numbers):
            raise ValueError("All measurements must be finite")
        if spec["items"]["type"] == "integer":
            if not all(n.is_integer() for n in numbers):
                raise ValueError("Original values are not integers")
            numbers = [int(n) for n in numbers]
        result[name] = numbers
        bindings[name] = {**link, "artifact_ref": origin["ref"], "rows": len(numbers)}
    return result, bindings

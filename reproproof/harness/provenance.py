"""Resolve MCP measurement arguments from observations of this run before dispatch."""

import json
import math
from decimal import Decimal, InvalidOperation

from jsonschema import Draft202012Validator


def _schemas(root, specs, ancestors=()):
    """Collect constraints at this instance location. The validator decides union validity."""
    for spec in specs:
        if not isinstance(spec, dict):
            continue
        if id(spec) in ancestors:
            raise ValueError("Recursive measurement schema unsupported")
        yield spec
        nested = []
        if "$ref" in spec:
            path = spec["$ref"]
            if not path.startswith("#/"):
                raise ValueError("Only local JSON pointer references supported")
            target = root
            for key in path[2:].split("/"):
                target = target[key.replace("~1", "/").replace("~0", "~")]
            nested.append(target)
        for k in ("oneOf", "allOf", "anyOf"):
            nested.extend(spec.get(k, []))
        if any(
            k in spec
            for k in (
                "if",
                "then",
                "else",
                "dependentSchemas",
                "patternProperties",
                "contains",
                "prefixItems",
                "$dynamicRef",
                "unevaluatedItems",
                "unevaluatedProperties",
                "not",
            )
        ):
            raise ValueError("Unsupported measurement schema combination")
        yield from _schemas(root, nested, (*ancestors, id(spec)))


def _types(specs):
    return {
        t
        for s in specs
        for t in (s["type"] if isinstance(s.get("type"), list) else [s.get("type")])
    }


def bind_measurements(schema, arguments, workspace, records, registry=None):
    bindings = {}
    pairs = {}

    def resolve(link, role, path, integral, group):
        allowed = {
            "kind",
            "from_step",
            "artifact_ref",
            "column",
            "row_ids",
            "conversion",
            "operation",
        }
        if not isinstance(link, dict) or set(link) - allowed:
            raise ValueError(
                "For measurements use table.inspect and a source reference, not literal values"
            )
        origin = next(
            (
                r
                for r in records
                if r.get("status") == "observed"
                and r.get("tool") == "table.inspect"
                and (
                    link.get("artifact_ref") == r["ref"]
                    if "artifact_ref" in link
                    else type(link.get("from_step")) is int
                    and link["from_step"] == r.get("step")
                )
            ),
            None,
        )
        if not origin or (
            "from_step" in link and link["from_step"] != origin.get("step")
        ):
            raise ValueError("Missing or stale source observation")
        if registry is not None:
            with registry.db() as db:
                obs = json.loads(registry.read(db, origin["ref"]))
        else:
            obs = json.loads(
                (workspace / origin["folder"] / "observation.json").read_bytes()
            )
        rows = obs["selected"]
        ids = obs.get("row_ids", list(range(len(rows))))
        chosen = link.get("row_ids", ids)
        if not isinstance(chosen, list) or any(type(i) is not int for i in chosen):
            raise ValueError("Invalid source row IDs")
        selected = set(chosen)
        if len(selected) != len(chosen) or chosen != [i for i in ids if i in selected]:
            raise ValueError("Missing, duplicated or reordered source row IDs")
        if group and pairs.setdefault(group, chosen) != chosen:
            raise ValueError("Paired measurement columns have different row IDs")
        column = link.get("column")
        if (
            not isinstance(column, str)
            or not rows
            or not all(column in r for r in rows)
        ):
            raise ValueError("Missing source column")
        try:
            values = [
                Decimal(str(row[column])) for i, row in zip(ids, rows) if i in selected
            ]
        except InvalidOperation as e:
            raise ValueError(
                "Column contains a non-numeric or missing measurement"
            ) from e
        if any(not v.is_finite() for v in values):
            raise ValueError("All measurements must be finite")
        if link.get("conversion", "decimal") != "decimal":
            raise ValueError("Unsupported measurement conversion")
        if link.get("kind", role) != role:
            raise ValueError("Measurement reference kind disagrees with schema")
        receipt = dict(
            artifact_ref=origin["ref"],
            column=column,
            row_ids=chosen,
            rows=len(values),
            from_step=origin["step"],
            kind=role,
            conversion="decimal",
        )
        if role == "derived_artifact":
            if link.get("operation") != "mean" or not values:
                raise ValueError(
                    "Derived measurement requires a registered transformation: mean"
                )
            receipt["operation"] = "mean"
            values = [sum(values) / len(values)]
        if role != "artifact_column" and len(values) != 1:
            raise ValueError("Scalar source must identify exactly one value")
        if integral and any(v != v.to_integral_value() for v in values):
            raise ValueError("Original values are not integers")
        numbers = [
            int(v) if integral or v == v.to_integral_value() else float(v)
            for v in values
        ]

        if any(isinstance(n, float) and not math.isfinite(n) for n in numbers):
            raise ValueError("Measurement exceeds numeric range")
        bindings[path] = receipt
        return numbers if role == "artifact_column" else numbers[0]

    def walk(specs, value, path):
        active = list(_schemas(schema, specs))
        roles = {s["x-reproproof-role"] for s in active if "x-reproproof-role" in s}
        if len(roles) > 1:
            raise ValueError("Conflicting measurement annotations")
        role = next(iter(roles), None)
        if (
            role in {"config_literal", "synthetic"}
            and any(any(op in s for op in ("oneOf", "anyOf")) for s in active)
            and not any(
                s.get("x-reproproof-role") == role for s in specs if isinstance(s, dict)
            )
        ):
            raise ValueError(
                "A literal exemption must be declared on the whole parameter"
            )
        if value is None or role in {"config_literal", "synthetic"}:
            return value
        children = list(_schemas(schema, [s["items"] for s in active if "items" in s]))
        item_types = _types(children)
        if role is None and item_types & {"number", "integer"}:
            role = "artifact_column"
        if role:
            if role not in {"artifact_column", "artifact_scalar", "derived_artifact"}:
                raise ValueError("Unsupported measurement role")
            typ = item_types if role == "artifact_column" else _types(active)
            group = next(
                (s["x-reproproof-pair"] for s in active if "x-reproproof-pair" in s),
                None,
            )
            return resolve(
                value, role, path, "integer" in typ and "number" not in typ, group
            )
        if isinstance(value, dict):

            def field(k):
                return [
                    s.get("properties", {}).get(k, s.get("additionalProperties", {}))
                    for s in active
                ]

            return {
                k: walk(field(k), v, f"{path}.{k}" if path else k)
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [walk(children, v, f"{path}[{i}]") for i, v in enumerate(value)]
        return value

    result = walk([schema], arguments, "")
    issue = next(Draft202012Validator(schema).iter_errors(result), None)
    if issue:
        raise ValueError(
            "Resolved arguments do not match schema: " + issue.message[:180]
        )
    return result, bindings

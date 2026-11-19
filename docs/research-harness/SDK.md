# Research capability SDK V1

A trusted local capability is a directory with reproproof.plugin.json and a Python module. Example manifest:

```json
{"schema_version":1,"id":"my-lab.measure","name":"Paired measurements","version":"1.0.0","description":"Compare measurements by group","entry_point":"plugin:register","python_requires":">=3.10"}
```

The entry function is `register(ctx)`. Call `ctx.tool(name,description,input_schema,output_schema,handler,operation="table")`. Each schema is a self-contained JSON Schema object with type object. The description should explain when to use it, data units and expected outputs. The stable ID is package ID plus a dot and tool name. Model selection uses actual catalog entries. Imports support local modules in the package. Only install Python code you trust; this is a local subprocess with timeout, not an OS sandbox. SDK handlers see two arguments:

* For `operation="table"`, `handler(arguments, rows)` receives validated arguments and a list of CSV dictionaries (string column names and values). Return a JSON object matching output_schema. Use `rows` in the result for a CSV download, `chart={"rows":[...],"x":"label_column","y":"numeric_column"}` for PNG/SVG/PDF. Provide a concise numeric summary separately. Use ValueError with a specific recoverable reason if the data cannot support the analysis.
* For `operation="walk_forward"`, input_schema must require time_column and value_column and may include train_fraction, default 0.8. Times must be strictly increasing. Each call receives only rows strictly preceding the forecast target. Return a JSON object mapping stable method names to finite scalar predictions. The host checks coverage and independently scores every test time with the original CSV. The plugin never receives a test response in its handler inputs.

Copy the sample package under `examples/harness/forecast` and edit it. Register via the research workbench or use a JSON request file with `{"op":"install","path":"<local package directory>"}` and run `python start.py research-capabilities --request request.json --out runs`. Register the input table with op=dataset, path, public. Default data is private and uses the local model. In the workbench choose the table, enter a natural-language goal and leave tool selection on automatic. CLI accepts `start.py research-deep --mode harness --input-table <registered ID> --question "..."`.

A pure skill can be installed from a SKILL.md with name and description in YAML frontmatter. Skills load their full steps only after selection. Generated skills and wrapped scripts are editable in research-capabilities/drafts under the chosen workspace. Share a draft package directory after reviewing its contents. To publish an edited draft locally, reimport it; prior content-addressed versions remain available. Local MCP connections use the existing MCPHub and only explicitly granted automatic tools. Logs distinguish observations from accepted Runtime scores.

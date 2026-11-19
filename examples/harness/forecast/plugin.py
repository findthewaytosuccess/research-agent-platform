"""Copyable SDK example. The host controls chronology, evaluation and export."""
from statistics import median


def predict(arguments, history):
    column = arguments["value_column"]
    values = [float(row[column]) for row in history[-3:]]
    return {"persistence": values[-1], "median3": median(values)}


def register(ctx):
    inputs = {"type":"object","properties":{"time_column":{"type":"string"},"value_column":{"type":"string"},
              "train_fraction":{"type":"number","minimum":0.1,"maximum":0.95}},"required":["time_column","value_column"],"additionalProperties":False}
    outputs = {"type":"object","properties":{"persistence":{"type":"number"},"median3":{"type":"number"}},
               "required":["persistence","median3"],"additionalProperties":False}
    ctx.tool("compare", "Run a chronological forecast comparison on a time series: previous value versus median of last three, testing whether smoothing improves held-out MAE. Return independently verified measurements and plot.", inputs, outputs, predict, operation="walk_forward")

"""Compute mean absolute year-to-year change on a user's registered measurements."""
import math
from statistics import mean

def compare(arguments, rows):
    points=sorted((int(r[arguments["year"]]),float(r[arguments["value"]])) for r in rows)
    if len({x for x,_ in points})!=len(points) or not all(math.isfinite(y) for _,y in points):
        raise ValueError("Expected one finite measurement for each year")
    pairs=[dict(start=a,end=b,change=abs(y-x)) for (a,x),(b,y) in zip(points,points[1:]) if b==a+1]
    if not pairs:raise ValueError("No consecutive years in this input")
    return dict(rows=pairs,pairs=len(pairs),mean_absolute_change=mean(v["change"] for v in pairs))

def register(ctx):
    ctx.tool("variation","Compute mean absolute differences of consecutive annual measurements and export each year pair.",
             {"type":"object","properties":{"year":{"type":"string"},"value":{"type":"string"}},"required":["year","value"],"additionalProperties":False},
             {"type":"object","properties":{"pairs":{"type":"integer"},"mean_absolute_change":{"type":"number"},"rows":{"type":"array"}},"required":["pairs","mean_absolute_change","rows"]},compare)

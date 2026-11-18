# Deterministic paper-figure pipeline

This is the implemented ReproProof plotting workflow, not a claim about an unprovided research method. Each module names a source-grounded step in reproproof/paper_figures.

[input] Frozen data | group=Analysis | ports=in,out
[stats] Explicit statistics | group=Analysis | ports=in,out
[draw] Deterministic rendering | group=Rendering | ports=in,out
[check] Independent checks | group=Rendering | ports=in,out
[publish] Validated exports | group=Publication | ports=in,out

input.out -> stats.in : rows
stats.out -> draw.in : table
draw.out -> check.in : artists
check.out -> publish.in : passed

The source hashes, semantic identities, formulas, arrays, editable graph and export files are retained. A failed check stops publication and preserves the previous version.

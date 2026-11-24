"""
Generic dataflow framework over SlithIR.

The framework separates the abstract domain (`lattice`), the control-flow view
(`graph`), the iteration order (`wto`), the intraprocedural solvers (`engine`)
and the on-demand interprocedural summaries (`interproc`). Clients such as the
data dependency (`dependency`) and the value-set analysis (`values`) are built on
these pieces.
"""

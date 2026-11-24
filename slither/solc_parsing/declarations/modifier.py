"""
Event module
"""

from typing import TYPE_CHECKING, Union

from slither.core.cfg.node import NodeType, link_nodes
from slither.core.cfg.scope import Scope
from slither.core.declarations.modifier import Modifier
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.cfg.node import NodeSolc
from slither.solc_parsing.declarations.function import FunctionSolc

if TYPE_CHECKING:
    from slither.core.declarations import Function
    from slither.solc_parsing.declarations.contract import ContractSolc
    from slither.solc_parsing.slither_compilation_unit_solc import SlitherCompilationUnitSolc


class ModifierSolc(FunctionSolc):
    def __init__(
        self,
        modifier: Modifier,
        function_data: n.ModifierDefinition,
        contract_parser: "ContractSolc",
        slither_parser: "SlitherCompilationUnitSolc",
    ) -> None:
        super().__init__(modifier, function_data, contract_parser, slither_parser)
        # _modifier is equal to _function, but keep it here to prevent
        # confusion for mypy in underlying_function
        self._modifier = modifier

    @property
    def underlying_function(self) -> Modifier:
        return self._modifier

    def analyze_content(self) -> None:
        if self._content_was_analyzed:
            return

        self._content_was_analyzed = True

        body = self._functionNotParsed.body
        self._function.is_implemented = body is not None
        if body is not None:
            self._parse_cfg(body)

        for local_var_parser in self._local_variables_parser:
            local_var_parser.analyze(self)

        for node in self._node_to_nodesolc.values():
            node.analyze_expressions(self)

        for yul_parser in self._node_to_yulobject.values():
            yul_parser.analyze_expressions()

        self._rewrite_ternary_as_if_else()

        self._remove_alone_endif()

        if self._function.entry_point:
            self._update_reachability(self._function.entry_point)

    def _parse_statement(
        self, statement: n.Statement, node: NodeSolc, scope: Union[Scope, "Function"]
    ) -> NodeSolc:
        if isinstance(statement, n.PlaceholderStatement):
            placeholder_node = self._new_node(NodeType.PLACEHOLDER, statement.src, scope)
            link_nodes(node.underlying_node, placeholder_node.underlying_node)
            return placeholder_node
        return super()._parse_statement(statement, node, scope)

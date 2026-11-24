from crytic_compile import CryticCompile

from slither.core.declarations import Contract
from slither.printers.abstract_printer import AbstractPrinter
from slither.utils.output import Output
from slither.utils.source_mapping import (
    get_definition,
    get_implementation,
    get_references,
    source_of,
)


def _variables_declarations(contract: Contract, crytic_compile: CryticCompile) -> str:
    txt = "\n\t## State variables\n"
    for var in contract.state_variables:
        txt += f"\t\t- {var.name}\n"
        txt += f"\t\t\t- Declaration: {get_definition(var, crytic_compile).to_detailed_str()}\n"
        txt += f"\t\t\t- Implementation: {get_implementation(var).to_detailed_str()}\n"
        txt += f"\t\t\t- References: {[x.to_detailed_str() for x in get_references(var)]}\n"
    return txt


def _structures_declarations(contract: Contract, crytic_compile: CryticCompile) -> str:
    txt = "\n\t## Structures\n"
    for st in contract.structures:
        txt += f"\t\t- {st.name}\n"
        txt += f"\t\t\t- Declaration: {get_definition(st, crytic_compile).to_detailed_str()}\n"
        txt += f"\t\t\t- Implementation: {get_implementation(st).to_detailed_str()}\n"
        txt += f"\t\t\t- References: {[x.to_detailed_str() for x in get_references(st)]}\n"
    return txt


class Declaration(AbstractPrinter):
    ARGUMENT = "declaration"
    HELP = "Prototype showing the source code declaration, implementation and references of the contracts objects"

    WIKI = "TODO"

    def _functions_declarations(self, contract: Contract, crytic_compile: CryticCompile) -> str:
        txt = "\n\t## Function\n"
        for func in contract.functions_declared:
            txt += f"\t\t- {func.canonical_name}\n"
            function_def = get_definition(func, crytic_compile)
            implementations = self.slither.offset_to_implementations(
                source_of(func).filename.absolute, function_def.start
            )
            txt += f"\t\t\t- Declaration: {function_def.to_detailed_str()}\n"
            txt += f"\t\t\t- Implementation(s): {[x.to_detailed_str() for x in implementations]}\n"
            txt += f"\t\t\t- References: {[x.to_detailed_str() for x in get_references(func)]}\n"
        return txt

    def output(self, filename: str) -> Output:
        """
        filename is not used
        Args:
            filename(string)
        """

        txt = ""
        for compilation_unit in self.slither.compilation_units:
            crytic_compile = compilation_unit.core.crytic_compile
            if not compilation_unit.has_crytic_compile or crytic_compile is None:
                # get_definition reads the source text through crytic-compile
                txt += "\nNo source declarations: the IR was loaded from SlithIR text\n"
                continue
            txt += "\n# Contracts\n"
            for contract in compilation_unit.contracts:
                txt += f"# {contract.name}\n"
                contract_def = get_definition(contract, crytic_compile)
                txt += f"\t- Declaration: {contract_def.to_detailed_str()}\n"
                txt += f"\t- Implementation(s): {[x.to_detailed_str() for x in list(self.slither.offset_to_implementations(source_of(contract).filename.absolute, contract_def.start))]}\n"
                txt += (
                    f"\t- References: {[x.to_detailed_str() for x in get_references(contract)]}\n"
                )

                txt += self._functions_declarations(contract, crytic_compile)
                txt += _variables_declarations(contract, crytic_compile)
                txt += _structures_declarations(contract, crytic_compile)

        self.info(txt)
        res = self.generate_output(txt)
        return res

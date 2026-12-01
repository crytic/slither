from slither.core.variables.local_variable import LocalVariable
from slither.slithir.variables.temporary import TemporaryVariable
from slither.slithir.variables.variable import SlithIRVariable

RefersTo = set[SlithIRVariable | TemporaryVariable] | list[SlithIRVariable | TemporaryVariable]


class LocalIRVariable(LocalVariable, SlithIRVariable):
    __slots__ = ("_index", "_is_storage", "_non_ssa_version", "_refers_to")

    def __init__(self, local_variable: LocalVariable) -> None:
        assert isinstance(local_variable, LocalVariable)

        super().__init__()

        # initiate ChildContract
        self.set_function(local_variable.function)

        # initiate Variable
        self._name = local_variable.name
        self._initial_expression = local_variable.expression
        self._type = local_variable.type
        self._initialized = local_variable.initialized
        self._visibility = local_variable.visibility
        self._is_constant = local_variable.is_constant

        # initiate LocalVariable
        self._location = local_variable.location
        self._is_storage = local_variable.is_storage

        self._index = 0

        # Additional field
        # What the function's own code makes the storage pointer refer to: state variables
        # (or local/temporary variables, see add_refers_to). What it refers to through the
        # storage its callers pass is the binding's (SSALinks.refers_to)
        self._refers_to: RefersTo = set()

        # keep un-ssa version
        self._non_ssa_version = local_variable.non_ssa_version

    @property
    def index(self) -> int:
        return self._index

    @index.setter
    def index(self, idx: int) -> None:
        self._index = idx

    @property
    def refers_to(self) -> RefersTo:
        """
        What a storage pointer refers to by its function's own code; the binding's
        `SSALinks.refers_to` adds what the callers pass.
        """
        if self.is_storage:
            return self._refers_to
        return set()

    @refers_to.setter
    def refers_to(self, variables: RefersTo) -> None:
        self._refers_to = variables

    @property
    def non_ssa_version(self) -> LocalVariable:
        return self._non_ssa_version

    def add_refers_to(self, variable: SlithIRVariable | TemporaryVariable) -> None:
        # It is a temporaryVariable if its the return of a new ..
        # ex: string[] memory dynargs = new string[](1);
        assert isinstance(variable, (SlithIRVariable, TemporaryVariable))
        if isinstance(self._refers_to, set):
            self._refers_to.add(variable)
        else:
            self._refers_to.append(variable)

    @property
    def ssa_name(self) -> str:
        if self.is_storage:
            from slither.slithir.utils.ssa_form import pointer_targets

            targets = sorted(str(v.name) for v in pointer_targets(self))
            return f"{self._name}_{self.index} (-> {targets})"
        return f"{self._name}_{self.index}"

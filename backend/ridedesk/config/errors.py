from pydantic import ValidationError

FieldPath = tuple[str | int, ...]


class ConfigError(ValueError):
    """A business config that failed validation, with every problem by path.

    `fields` keeps each problem's path apart from its message, so a form can
    put the message under the field. `problems` is the readable form of both.
    """

    def __init__(
        self, source: str, problems: list[str], fields: list[tuple[FieldPath, str]] | None = None
    ) -> None:
        self.source = source
        self.problems = problems
        self.fields = fields or []
        super().__init__(f"{source}: " + "; ".join(problems))

    @classmethod
    def from_validation(cls, source: str, error: ValidationError) -> "ConfigError":
        fields = [(tuple(item["loc"]), item["msg"]) for item in error.errors()]
        return cls(source, [format_problem(path, message) for path, message in fields], fields)


class StaleConfigError(Exception):
    """The overrides changed after the caller read them, so its save was refused."""


def format_problem(path: FieldPath, message: str) -> str:
    dotted = ".".join(str(part) for part in path)
    return f"{dotted}: {message}" if dotted else message

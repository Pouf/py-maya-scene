"""The part of MEL expression nodes are written in, read and run as Maya 2022
and 2025 do. A number is an integer or a float, and a division of integers
gives an integer. Attributes and what functions give are floats."""

from __future__ import annotations

import math
import re
from functools import lru_cache
from typing import Any, Callable, NamedTuple, Optional, Tuple, Union

_TOKENS = re.compile(
    r"""(?P<space>\s+)
    |(?P<comment>//[^\n]*|/\*.*?\*/)
    |(?P<string>"[^"\\]*(?:\\.[^"\\]*)*")
    |(?P<command>`[^`]*`)
    |(?P<variable>\$\w+(?:\[\d+\])?(?:\.[xyz])?)
    |(?P<slot>\.[IO]\[\d+\])
    |(?P<number>0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)
    |(?P<name>[|:]?[A-Za-z_]\w*(?:[|:][A-Za-z_]\w*)*(?:\.[A-Za-z_]\w*(?:\[\d+\])?)*)
    |(?P<operator><<|>>|\+\+|--|==|!=|<=|>=|&&|\|\||[-+*/%]=|.)""",
    re.VERBOSE | re.DOTALL,
)
ASSIGNMENTS = ("=", "+=", "-=", "*=", "/=", "%=")
STEPS = ("++", "--")
# How many times a loop may run
_TURNS = 100000
# What Maya's `deg_to_rad` and `rad_to_deg` multiply by
_RADIANS = 0.01745329
_DEGREES = 57.29578

Vector = Tuple[float, float, float]
Value = Union[int, float, Vector]


class Token(NamedTuple):
    kind: str
    text: str
    start: int
    end: int


def tokens(text: str) -> list[Token]:
    found = []
    for match in _TOKENS.finditer(text):
        kind = match.lastgroup
        assert kind is not None  # every alternative is named
        if kind not in ("space", "comment"):
            found.append(Token(kind, match.group(), match.start(), match.end()))
    return found


def _number(value: Value) -> float | int:
    """A value as a number, the length of a vector."""
    if isinstance(value, tuple):
        return math.sqrt(sum(part * part for part in value))
    return value


def _vector(value: Value) -> Vector:
    if isinstance(value, tuple):
        return value
    return float(value), float(value), float(value)


def _whole(value: int) -> int:
    if not -(2**53) <= value <= 2**53:
        raise NotImplementedError(f"an expression with the integer {value}")
    return value


def _taken(value: Value) -> bool:
    """Whether a condition or a loop goes on with a value, of which Maya
    takes the whole part, unlike `!`, `&&` and `||`."""
    return int(_number(value)) != 0


def _typed(kind: str, value: Value) -> Value:
    """A value as a variable of a type keeps it."""
    if kind == "vector":
        return _vector(value)
    if kind == "int":
        return _whole(int(_number(value)))
    return float(_number(value))


def _over(a: float | int, b: float | int) -> float | int:
    if isinstance(a, int) and isinstance(b, int):
        whole = abs(a) // abs(b)
        return whole if (a < 0) == (b < 0) else -whole
    return a / b


def _rest(a: float | int, b: float | int) -> float | int:
    left = math.fmod(a, b)
    return int(left) if isinstance(a, int) and isinstance(b, int) else left


_ARITHMETIC: dict[str, Callable[[Any, Any], Any]] = {
    "+": lambda a, b: a + b,
    "-": lambda a, b: a - b,
    "*": lambda a, b: a * b,
    "/": _over,
    "%": _rest,
}
_COMPARISONS: dict[str, Callable[[Any, Any], bool]] = {
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    "<": lambda a, b: a < b,
    ">": lambda a, b: a > b,
    "<=": lambda a, b: a <= b,
    ">=": lambda a, b: a >= b,
}


def _calculated(sign: str, a: Value, b: Value) -> Value:
    if isinstance(a, tuple) and isinstance(b, tuple) and sign == "*":
        return sum(x * y for x, y in zip(a, b))
    if sign == "^":
        if not isinstance(a, tuple) or not isinstance(b, tuple):
            raise NotImplementedError("an expression with ^ on numbers")
        return (
            a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0],
        )
    work = _ARITHMETIC[sign]
    if isinstance(a, tuple) or isinstance(b, tuple):
        first, second = _vector(a), _vector(b)
        return (
            work(first[0], second[0]),
            work(first[1], second[1]),
            work(first[2], second[2]),
        )
    given = work(a, b)
    return _whole(given) if isinstance(given, int) else given


def _compared(sign: str, a: Value, b: Value) -> int:
    if isinstance(a, tuple) != isinstance(b, tuple):
        raise NotImplementedError("an expression that compares a vector to a number")
    if sign not in ("==", "!="):
        a, b = _number(a), _number(b)
    return int(_COMPARISONS[sign](a, b))


def _clamp(low: float, high: float, value: float) -> float:
    if value > high:
        return high
    return low if value < low else value


def _linear(low: float, high: float, value: float) -> float:
    if low == high or value <= low:
        return 0.0
    if low > high:
        return 1.0
    return _clamp(0.0, 1.0, (value - low) / (high - low))


def _smooth(low: float, high: float, value: float) -> float:
    along = _linear(low, high, value)
    return along * along * (3.0 - 2.0 * along)


def _sign(value: float) -> float:
    return float((value > 0) - (value < 0))


def _in_degrees(work: Callable[[float], float]) -> Callable[[float], float]:
    return lambda angle: work(math.radians(angle))


def _to_degrees(work: Callable[..., float]) -> Callable[..., float]:
    return lambda *values: math.degrees(work(*values))


# What functions of numbers give, by name, and how many they take
_OF_NUMBERS: dict[str, tuple[int, Callable[..., float]]] = {
    "sin": (1, math.sin),
    "cos": (1, math.cos),
    "tan": (1, math.tan),
    "asin": (1, math.asin),
    "acos": (1, math.acos),
    "atan": (1, math.atan),
    "sinh": (1, math.sinh),
    "cosh": (1, math.cosh),
    "tanh": (1, math.tanh),
    "sind": (1, _in_degrees(math.sin)),
    "cosd": (1, _in_degrees(math.cos)),
    "tand": (1, _in_degrees(math.tan)),
    "asind": (1, _to_degrees(math.asin)),
    "acosd": (1, _to_degrees(math.acos)),
    "atand": (1, _to_degrees(math.atan)),
    "atan2d": (2, _to_degrees(math.atan2)),
    "sqrt": (1, math.sqrt),
    "floor": (1, math.floor),
    "ceil": (1, math.ceil),
    "exp": (1, math.exp),
    "log": (1, math.log),
    "log10": (1, math.log10),
    "gamma": (1, math.lgamma),
    "trunc": (1, math.trunc),
    "fmod": (2, math.fmod),
    "hypot": (2, math.hypot),
    "sign": (1, _sign),
    "deg_to_rad": (1, lambda angle: angle * _RADIANS),
    "rad_to_deg": (1, lambda angle: angle * _DEGREES),
    "pow": (2, math.pow),
    "atan2": (2, math.atan2),
    "min": (2, min),
    "max": (2, max),
    "clamp": (3, _clamp),
    "linstep": (3, _linear),
    "smoothstep": (3, _smooth),
}


_OF_VECTORS = ("mag", "unit", "dot", "cross")
# The functions this module gives
FUNCTIONS = frozenset((*_OF_NUMBERS, *_OF_VECTORS, "abs"))


def _unit(vector: Vector) -> Vector:
    length = _number(vector)
    if not length:
        return vector
    return vector[0] / length, vector[1] / length, vector[2] / length


def _called(name: str, given: list[Value]) -> Value:
    """What a function gives."""
    parts = [value for value in given if isinstance(value, tuple)]
    if name == "abs" and len(given) == 1:
        if parts:
            return abs(parts[0][0]), abs(parts[0][1]), abs(parts[0][2])
        return float(abs(_number(given[0])))
    if name in ("mag", "unit") and len(given) == len(parts) == 1:
        return _number(parts[0]) if name == "mag" else _unit(parts[0])
    if name in ("dot", "cross") and len(given) == len(parts) == 2:
        return _calculated("*" if name == "dot" else "^", parts[0], parts[1])
    count, work = _OF_NUMBERS.get(name, (None, None))
    if work is None or parts or len(given) != count:
        raise NotImplementedError(f"an expression calling {name}")
    return float(work(*[float(_number(value)) for value in given]))


class _Run:
    """What an expression reads and what it has set."""

    def __init__(
        self, take: Callable[[int], float], frame: Callable[[], float], rate: float
    ) -> None:
        self.take = take
        self.frame = frame
        self.rate = rate
        self.variables: dict[int, Value] = {}
        self.outputs: dict[int, float] = {}

    def variable(self, place: int) -> Value:
        if place not in self.variables:
            # Maya gives what the memory holds
            raise NotImplementedError("an expression that reads a variable not set")
        return self.variables[place]

    def output(self, index: int) -> float:
        if index not in self.outputs:
            raise NotImplementedError("an expression that reads what it gave last")
        return self.outputs[index]


Work = Callable[[_Run], Value]
# What a statement leaves to the loop around it, `break` or `continue`
Step = Callable[[_Run], Optional[str]]


class _Read(NamedTuple):
    """A part of an expression, the type it gives, None for a `? :`, and how
    it is worked out."""

    kind: str | None
    work: Work


def _joined(a: str | None, b: str | None, sign: str) -> str | None:
    """The type an operation on two types gives."""
    if a is None or b is None:
        return None
    if sign == "*" and a == b == "vector":
        return "float"
    for kind in ("vector", "float"):
        if kind in (a, b):
            return kind
    return "int"


_LEVELS = (
    ("||",),
    ("&&",),
    ("==", "!="),
    ("<", ">", "<=", ">="),
    ("+", "-"),
    ("*", "/", "%", "^"),
)
_CONSTANTS = {"true": 1, "on": 1, "yes": 1, "false": 0, "off": 0, "no": 0}


class _Broken(NotImplementedError):
    """A text that ends too soon or closes what it did not open, no MEL."""


# What ends a value or a statement, out of place where neither came before
_ENDS = (";", ",", ")", "]", "}")
# What goes between two values
_BETWEEN = ("*", "/", "%", "^", "==", "!=", "<", ">", "<=", ">=", "&&", "||")


class _Parser:
    def __init__(self, text: str) -> None:
        self.tokens = tokens(text)
        self.at = 0
        # The variables of each block around, their place and their type
        self.blocks: list[dict[str, tuple[int, str]]] = [{}]
        self.count = 0

    def refuse(self) -> NotImplementedError:
        if self.at >= len(self.tokens):
            return _Broken("an expression with its end")
        found = self.tokens[self.at].text
        kind = _Broken if found in _ENDS + _BETWEEN else NotImplementedError
        if self.at and self.tokens[self.at - 1].kind == "number":
            if self.tokens[self.at].kind == "number":
                kind = _Broken
        return kind(f"an expression with {found}")

    def ahead(self, offset: int = 0) -> str:
        place = self.at + offset
        return self.tokens[place].text if place < len(self.tokens) else ""

    def skip(self, text: str) -> bool:
        if self.ahead() != text:
            return False
        self.at += 1
        return True

    def expect(self, text: str) -> None:
        if not self.skip(text):
            raise self.refuse()

    # Statements

    def program(self) -> list[Step]:
        steps = []
        while self.at < len(self.tokens):
            steps.append(self.statement())
        return steps

    def statement(self) -> Step:
        word = self.ahead()
        if self.skip(";") or self.at >= len(self.tokens):
            # Maya takes a loop or a condition with nothing after it
            return lambda run: None
        if self.skip("{"):
            self.blocks.append({})
            steps = []
            while not self.skip("}"):
                if self.at >= len(self.tokens):
                    raise self.refuse()
                steps.append(self.statement())
            self.blocks.pop()
            return lambda run: _all(steps, run)
        if word in ("int", "float", "vector"):
            return self.declaration(word)
        if self.skip("if"):
            return self.condition()
        if self.skip("while"):
            self.expect("(")
            test = self.value()
            self.expect(")")
            return _loop(test.work, self.statement())
        if self.skip("do"):
            body = self.statement()
            self.expect("while")
            self.expect("(")
            test = self.value()
            self.expect(")")
            self.end()
            return _loop(test.work, body, after=True)
        if self.skip("for"):
            return self.count_loop()
        if word in ("break", "continue"):
            self.at += 1
            self.end()
            return lambda run: word
        if self.tokens[self.at].kind == "slot" and self.ahead(1) in (";", ""):
            # Maya makes it, and it gives nothing
            raise self.refuse()
        if word in ("(", "-") or self.tokens[self.at].kind in ("number", "string"):
            # No statement starts with a value
            raise _Broken(f"an expression with {word}")
        if word.startswith("$") and self.ahead(1) == ";":
            self.at += 1
            raise _Broken(f"an expression with {word} alone")
        done = self.value()
        self.end()
        return _worked([done.work])

    def end(self) -> None:
        if self.at < len(self.tokens):
            self.expect(";")

    def declaration(self, kind: str) -> Step:
        self.at += 1
        works = []
        while True:
            name = self.ahead()
            if self.tokens[self.at : self.at + 1] == [] or not name.startswith("$"):
                raise self.refuse()
            if not name[1:].isidentifier():
                raise self.refuse()
            self.at += 1
            given = self.value() if self.skip("=") else None
            self.count += 1
            self.blocks[-1][name] = (self.count, kind)
            works.append(_kept(self.count, kind, given.work if given else None))
            if not self.skip(","):
                break
        self.end()
        return _worked(works)

    def condition(self) -> Step:
        self.expect("(")
        test = self.value().work
        self.expect(")")
        then = self.statement()
        other = self.statement() if self.skip("else") else None

        def step(run: _Run) -> str | None:
            if _taken(test(run)):
                return then(run)
            return other(run) if other is not None else None

        return step

    def count_loop(self) -> Step:
        self.expect("(")
        first = self.several(";")
        test = self.value().work if self.ahead() != ";" else None
        self.expect(";")
        after = self.several(")")
        body = self.statement()
        if test is None:
            raise NotImplementedError("an expression with a loop with no end")
        turn = _loop(test, body, then=after)

        def step(run: _Run) -> str | None:
            for value in first:
                value.work(run)
            return turn(run)

        return step

    def several(self, last: str) -> list[_Read]:
        """The values between commas up to `last`."""
        found = []
        while not self.skip(last):
            found.append(self.value())
            if self.ahead() != last:
                self.expect(",")
        return found

    # Values

    def value(self) -> _Read:
        """A value, or an assignment, which gives what it assigns."""
        sign = self.ahead(1)
        if sign not in ASSIGNMENTS or self.tokens[self.at].kind not in (
            "variable",
            "slot",
        ):
            return self.choice()
        target = self.tokens[self.at]
        self.at += 2
        given = self.value()
        if target.kind == "slot":
            return self.assigned_output(target.text, sign, given)
        name = target.text
        known = self.known(name)
        if known is None:
            if sign != "=" or given.kind is None or not name[1:].isidentifier():
                raise NotImplementedError(f"an expression that sets {name}")
            self.count += 1
            known = (self.count, given.kind)
            self.blocks[-1][name] = known
        place, kind = known
        if sign == "=":
            return _Read(kind, _kept(place, kind, given.work))

        def work(run: _Run) -> Value:
            other = given.work(run)
            if kind != "vector":
                other = _typed(kind, other)
            changed = _calculated(sign[0], run.variable(place), other)
            run.variables[place] = _typed(kind, changed)
            return run.variables[place]

        return _Read(kind, work)

    def assigned_output(self, text: str, sign: str, given: _Read) -> _Read:
        if text[1] != "O":
            raise NotImplementedError("an expression that sets an input")
        index = int(text[3:-1])

        def work(run: _Run) -> Value:
            number = float(_number(given.work(run)))
            if sign != "=":
                changed = _calculated(sign[0], run.output(index), number)
                number = float(_number(changed))
            run.outputs[index] = number
            return number

        return _Read("float", work)

    def known(self, name: str) -> tuple[int, str] | None:
        for block in reversed(self.blocks):
            if name in block:
                return block[name]
        return None

    def choice(self) -> _Read:
        test = self.level(0)
        if not self.skip("?"):
            return test
        first = self.value()
        self.expect(":")
        second = self.value()

        def work(run: _Run) -> Value:
            return first.work(run) if _taken(test.work(run)) else second.work(run)

        return _Read(None, work)

    def level(self, depth: int) -> _Read:
        """The operations of a precedence, from the left."""
        if depth == len(_LEVELS):
            return self.single()
        left = self.level(depth + 1)
        while self.ahead() in _LEVELS[depth]:
            sign = self.ahead()
            self.at += 1
            right = self.level(depth + 1)
            left = _operation(sign, left, right)
        return left

    def single(self) -> _Read:
        if self.ahead() == "(" and self.ahead(2) == ")":
            kind = self.ahead(1)
            if kind in ("int", "float"):
                self.at += 3
                return _cast(kind, self.single())
        if self.skip("-"):
            other = self.single()
            return _Read(other.kind, lambda run: _opposite(other.work(run)))
        if self.skip("!"):
            other = self.single()
            return _Read("int", lambda run: int(not _number(other.work(run))))
        if self.ahead() in STEPS:
            sign = self.ahead()
            self.at += 1
            return self.stepped(sign, before=True)
        if self.ahead(1) in STEPS:
            return self.stepped(self.ahead(1), before=False)
        return self.part()

    def stepped(self, sign: str, before: bool) -> _Read:
        """A variable with one more or one less, before or after it is read."""
        name = self.ahead()
        known = self.known(name)
        if known is None or known[1] == "vector":
            raise self.refuse()
        self.at += 1 if before else 2
        place, kind = known

        def work(run: _Run) -> Value:
            was = run.variable(place)
            run.variables[place] = _calculated(sign[0], was, 1)
            return run.variables[place] if before else was

        return _Read(kind, work)

    def part(self) -> _Read:
        if self.at >= len(self.tokens):
            raise self.refuse()
        token = self.tokens[self.at]
        text = token.text
        if self.skip("("):
            inside = self.value()
            self.expect(")")
            return inside
        if self.skip("<<"):
            parts = []
            rows = 1
            while not self.skip(">>"):
                parts.append(self.value())
                if self.skip(";"):
                    rows += 1
                elif self.ahead() != ">>":
                    self.expect(",")
            if rows > 1 or len(parts) != 3:
                raise NotImplementedError("an expression with a matrix")
            return _Read("vector", lambda run: _gathered(parts, run))
        if token.kind == "number":
            self.at += 1
            if text.isdigit() or text[:2] in ("0x", "0X"):
                whole = _whole(int(text, 16 if text[1:2] in ("x", "X") else 10))
                return _Read("int", lambda run: whole)
            number = float(text)
            return _Read("float", lambda run: number)
        if token.kind == "slot":
            self.at += 1
            index = int(text[3:-1])
            if text[1] == "I":
                return _Read("float", lambda run: float(run.take(index)))
            return _Read("float", lambda run: run.output(index))
        if token.kind == "variable":
            return self.variable(text)
        if token.kind == "name" and self.ahead(1) == "(":
            self.at += 2
            given = self.several(")")
            if text in ("int", "float") and len(given) == 1:
                return _cast(text, given[0])
            if any(value.kind is None for value in given):
                return _Read("float", _fails)
            kind = "vector" if text in ("unit", "cross") else "float"
            if text == "abs" and given:
                kind = "vector" if given[0].kind == "vector" else "float"
            return _Read(
                kind, lambda run: _called(text, [value.work(run) for value in given])
            )
        if text in _CONSTANTS:
            self.at += 1
            constant = _CONSTANTS[text]
            return _Read("int", lambda run: constant)
        if text == "frame":
            self.at += 1
            return _Read("float", lambda run: run.frame())
        if text == "time":
            self.at += 1
            return _Read("float", lambda run: run.frame() / run.rate)
        raise self.refuse()

    def variable(self, text: str) -> _Read:
        name, _, axis = text.partition(".")
        known = self.known(name)
        if known is None or (axis and known[1] != "vector"):
            raise self.refuse()
        self.at += 1
        place, kind = known
        if axis:
            part = "xyz".index(axis)
            return _Read("float", lambda run: _vector(run.variable(place))[part])
        return _Read(kind, lambda run: run.variable(place))


def _kept(place: int, kind: str, given: Work | None) -> Work:
    """The work that gives a variable a value, 0 with none given."""

    def work(run: _Run) -> Value:
        run.variables[place] = _typed(kind, given(run) if given is not None else 0)
        return run.variables[place]

    return work


def _worked(works: list[Work]) -> Step:
    def step(run: _Run) -> str | None:
        for work in works:
            work(run)
        return None

    return step


def _all(steps: list[Step], run: _Run) -> str | None:
    for step in steps:
        left = step(run)
        if left is not None:
            return left
    return None


def _loop(
    test: Work, body: Step, then: list[_Read] | None = None, after: bool = False
) -> Step:
    """A loop, whose test comes `after` its body or before it, and what is
    worked out at the end of each turn."""

    def step(run: _Run) -> str | None:
        for turn in range(_TURNS):
            if (turn or not after) and not _taken(test(run)):
                return None
            if body(run) == "break":
                return None
            for value in then or ():
                value.work(run)
        raise NotImplementedError(f"an expression with a loop of {_TURNS} turns")

    return step


def _fails(run: _Run) -> Value:
    # Maya finds no function for what a `? :` gives
    raise ValueError


def _cast(kind: str, given: _Read) -> _Read:
    return _Read(kind, lambda run: _typed(kind, given.work(run)))


def _opposite(value: Value) -> Value:
    if isinstance(value, tuple):
        return -value[0], -value[1], -value[2]
    return -value


def _gathered(parts: list[_Read], run: _Run) -> Vector:
    found = [float(_number(part.work(run))) for part in parts]
    return found[0], found[1], found[2]


def _operation(sign: str, left: _Read, right: _Read) -> _Read:
    if sign == "&&":
        return _Read(
            "int",
            lambda run: int(
                bool(_number(left.work(run))) and bool(_number(right.work(run)))
            ),
        )
    if sign == "||":
        return _Read(
            "int",
            lambda run: int(
                bool(_number(left.work(run))) or bool(_number(right.work(run)))
            ),
        )
    if sign in _COMPARISONS:
        return _Read(
            "int", lambda run: _compared(sign, left.work(run), right.work(run))
        )
    return _Read(
        _joined(left.kind, right.kind, sign),
        lambda run: _calculated(sign, left.work(run), right.work(run)),
    )


@lru_cache(maxsize=256)
def _program(text: str) -> list[Step]:
    return _Parser(text).program()


def _wrapped(text: str) -> str:
    """The text as Maya reads it, in braces with its last statement ended."""
    if not text.rstrip().endswith(";"):
        text = f"{text.rstrip()};"
    return f"{{{text}\n}}"


def check_syntax(text: str, given: str) -> None:
    """Raise as Maya does for a text that is no MEL, with the place in the
    text `given` for it. What is only not evaluated here passes."""
    parser = _Parser(_wrapped(text))
    try:
        parser.program()
        return
    except _Broken:
        pass
    except NotImplementedError:
        return
    if len(tokens(_wrapped(given))) != len(parser.tokens):
        raise RuntimeError("Syntax error")
    raise RuntimeError(f"{_place(_wrapped(given), parser.at)}: Syntax error")


def place_in(text: str, index: int) -> str:
    """Where what follows the token of that index of an expression ends, as
    Maya tells it."""
    return _place(_wrapped(text), index + 2)


def _place(shown: str, index: int) -> str:
    words = tokens(shown)
    before = shown[: words[min(index, len(words) - 1)].end]
    line = before.count("\n")
    start = before.rfind("\n") + 1
    told = f"Line {line}.{len(before) - start}"
    if line:
        # Maya tells every line but the first
        told = f"{shown[start:].partition(chr(10))[0]}\n{told}"
    return told


def outputs(
    text: str, take: Callable[[int], float], frame: Callable[[], float], rate: float
) -> dict[int, float]:
    """What an expression gives its outputs, by index, without those it does
    not set. `text` is the one the node keeps, `take` gives an input by its
    index, `frame` the current time, and `rate` is the number of frames in a
    second."""
    run = _Run(take, frame, rate)
    try:
        left = _all(_program(text), run)
    except (ArithmeticError, ValueError):
        # Maya stops there and keeps what the expression gave last
        raise NotImplementedError("an expression that fails") from None
    if left is not None:
        raise NotImplementedError(f"an expression with {left} in no loop")
    return run.outputs

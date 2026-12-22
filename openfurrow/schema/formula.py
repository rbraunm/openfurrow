# SPDX-License-Identifier: Apache-2.0
"""Formulas over assessments: numbers, assessment codes in square brackets, + - * / ^, parentheses and a few functions."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from functools import lru_cache

longestFormula = 500
deepestNesting = 40

functions: dict[str, tuple[Callable[..., float], bool]] = {
  "sqrt": (math.sqrt, False), "ln": (math.log, False), "log10": (math.log10, False), "exp": (math.exp, False), "abs": (abs, False),
  "min": (min, True), "max": (max, True), "sum": (lambda *values: math.fsum(values), True), "mean": (lambda *values: math.fsum(values) / len(values), True),
}
_token = re.compile(r"\s*(?:(?P<number>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)|\[(?P<code>[^\[\]]+)\]|(?P<name>[A-Za-z]\w*)|(?P<sign>[-+*/^(),]))")
_operations: dict[str, Callable[[float, float], float]] = {
  "+": lambda one, other: one + other, "-": lambda one, other: one - other, "*": lambda one, other: one * other, "/": lambda one, other: one / other, "^": math.pow}


class FormulaError(ValueError):
  """A formula that cannot be read, or that has no value for the numbers it is given."""


class Formula:
  """A formula read once and worked out for as many plots as there are; `^` binds tighter than a sign before it, and to the right."""

  def __init__(self, text: str) -> None:
    if len(text) > longestFormula:
      raise FormulaError(f"a formula has at most {longestFormula} characters, got {len(text)}")
    self.text = text
    self.codes: list[str] = []
    self._tokens = self._read(text)
    self._place = 0
    self._depth = 0
    self._tree = self._sum()
    if self._place != len(self._tokens):
      raise FormulaError(f"the formula lacks an operation before '{self._tokens[self._place][1]}'")
    if not self.codes:
      raise FormulaError("a formula names at least one assessment, its code in square brackets such as [WEIGHT]")

  @staticmethod
  def _read(text: str) -> list[tuple[str, str]]:
    tokens, at = [], 0
    while text[at:].strip():
      found = _token.match(text, at)
      if found is None:
        raise FormulaError(f"the formula cannot be read from '{text[at:].strip()[:20]}' on")
      tokens.append((found.lastgroup, found[found.lastgroup].strip()))
      at = found.end()
    return tokens

  def _next(self) -> tuple[str, str]:
    return self._tokens[self._place] if self._place < len(self._tokens) else ("end", "")

  def _before(self) -> str:
    kind, token = self._next()
    return "at its end" if kind == "end" else f"before '{token}'"

  def _take(self, *signs: str) -> str | None:
    kind, token = self._next()
    if kind != "sign" or token not in signs:
      return None
    self._place += 1
    return token

  def _expect(self, sign: str) -> None:
    if self._take(sign) is None:
      raise FormulaError(f"the formula needs '{sign}' {self._before()}")

  def _chain(self, part: Callable[[], tuple], *signs: str) -> tuple:
    tree = part()
    while sign := self._take(*signs):
      tree = ("operation", sign, tree, part())
    return tree

  def _sum(self) -> tuple:
    self._depth += 1
    if self._depth > deepestNesting:
      raise FormulaError(f"a formula is nested at most {deepestNesting} deep")
    tree = self._chain(lambda: self._chain(self._signed, "*", "/"), "+", "-")
    self._depth -= 1
    return tree

  def _signed(self) -> tuple:
    negative = False
    while sign := self._take("+", "-"):
      negative ^= sign == "-"
    tree = self._power()
    return ("negative", tree) if negative else tree

  def _power(self) -> tuple:
    base = self._part()
    if self._take("^") is None:
      return base
    self._depth += 1
    if self._depth > deepestNesting:
      raise FormulaError(f"a formula is nested at most {deepestNesting} deep")
    tree = ("operation", "^", base, self._signed())
    self._depth -= 1
    return tree

  def _part(self) -> tuple:
    kind, token = self._next()
    if kind == "sign" and token == "(":
      self._place += 1
      tree = self._sum()
      self._expect(")")
      return tree
    if kind not in ("number", "code", "name"):
      raise FormulaError(f"the formula needs a number, an assessment in square brackets or a function {self._before()}")
    self._place += 1
    if kind == "number":
      return "number", float(token)
    if kind == "code":
      if token not in self.codes:
        self.codes.append(token)
      return "code", token
    if token not in functions:
      raise FormulaError(f"'{token}' is no function of a formula; there are {', '.join(functions)}, and an assessment's code stands in square brackets")
    self._expect("(")
    given = [self._sum()]
    while self._take(","):
      given.append(self._sum())
    self._expect(")")
    if len(given) > 1 and not functions[token][1]:
      raise FormulaError(f"'{token}' takes one value, got {len(given)}")
    return "function", token, given

  def valueFor(self, values: Mapping[str, float]) -> float:
    """The formula's value for one plot's values."""
    def worked(tree: tuple) -> float:
      kind = tree[0]
      if kind == "number":
        return tree[1]
      if kind == "code":
        return values[tree[1]]
      if kind == "negative":
        return -worked(tree[1])
      if kind == "function":
        return float(functions[tree[1]][0](*map(worked, tree[2])))
      return _operations[tree[1]](worked(tree[2]), worked(tree[3]))

    try:
      result = worked(self._tree)
    except ZeroDivisionError as error:
      raise FormulaError("it divides by zero") from error
    except (ValueError, OverflowError) as error:
      raise FormulaError("it has no finite value") from error
    if not math.isfinite(result):
      raise FormulaError("it has no finite value")
    return result


@lru_cache(maxsize=256)
def formulaOf(text: str) -> Formula:
  """The formula a text says; raises FormulaError where it cannot be read."""
  return Formula(text)

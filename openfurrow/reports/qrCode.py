# SPDX-License-Identifier: Apache-2.0
"""QR codes (ISO/IEC 18004) of short addresses: bytes at error correction level M, versions 1 to 10, drawn as SVG."""

from __future__ import annotations

import functools
import html

import numpy

quietZone = 4
# By version: error correction codewords of a block, and the blocks as (how many, data codewords of each).
_blocks = {
  1: (10, ((1, 16),)), 2: (16, ((1, 28),)), 3: (26, ((1, 44),)), 4: (18, ((2, 32),)), 5: (24, ((2, 43),)), 6: (16, ((4, 27),)),
  7: (18, ((4, 31),)), 8: (22, ((2, 38), (2, 39))), 9: (22, ((3, 36), (2, 37))), 10: (26, ((4, 43), (1, 44))),
}
_alignment = {1: (), 2: (6, 18), 3: (6, 22), 4: (6, 26), 5: (6, 30), 6: (6, 34), 7: (6, 22, 38), 8: (6, 24, 42), 9: (6, 26, 46), 10: (6, 28, 50)}
_powers = [1]
for _ in range(254):
  _powers.append(_powers[-1] * 2 ^ (0x11D if _powers[-1] >= 128 else 0))
_logs = {value: power for power, value in enumerate(_powers)}


def _times(a: int, b: int) -> int:
  return 0 if a == 0 or b == 0 else _powers[(_logs[a] + _logs[b]) % 255]


@functools.cache
def _generator(count: int) -> list[int]:
  """The powers of the generator polynomial's coefficients after the first."""
  generator = [1]
  for power in range(count):
    generator = [a ^ _times(b, _powers[power]) for a, b in zip([*generator, 0], [0, *generator])]
  return [_logs[coefficient] for coefficient in generator[1:]]


def _errorCorrection(data: list[int], count: int) -> list[int]:
  """The Reed-Solomon remainder of a block."""
  generator, rest = _generator(count), [0] * count
  for word in data:
    factor = word ^ rest[0]
    rest = [*rest[1:], 0]
    if factor:
      power = _logs[factor]
      rest = [value ^ _powers[(power + own) % 255] for value, own in zip(rest, generator)]
  return rest


def _codewords(content: bytes, version: int) -> list[int]:
  """The data in its blocks, padded, with their error correction, interleaved as they are placed."""
  correction, groups = _blocks[version]
  capacity = sum(count * size for count, size in groups)
  bits = f"0100{len(content):0{8 if version < 10 else 16}b}" + "".join(f"{byte:08b}" for byte in content)
  bits += "0" * min(4, capacity * 8 - len(bits))
  bits += "0" * (-len(bits) % 8)
  words = [int(bits[at:at + 8], 2) for at in range(0, len(bits), 8)]
  words += [(0xEC, 0x11)[index % 2] for index in range(capacity - len(words))]
  blocks, at = [], 0
  for count, size in groups:
    for _ in range(count):
      blocks.append(words[at:at + size])
      at += size
  corrections = [_errorCorrection(block, correction) for block in blocks]
  longest = max(map(len, blocks))
  return [block[index] for index in range(longest) for block in blocks if index < len(block)] + [
    block[index] for index in range(correction) for block in corrections]


def _remainder(value: int, generator: int, bits: int) -> int:
  rest = value << bits
  for shift in range(value.bit_length() + bits - 1, bits - 1, -1):
    if rest >> shift & 1:
      rest ^= generator << (shift - bits)
  return rest


class _Frame:
  """What every code of a version has: its patterns, and the order its bits are placed in."""

  def __init__(self, version: int) -> None:
    self.version, self.size = version, 17 + 4 * version
    self.dark = numpy.zeros((self.size, self.size), dtype=bool)
    self.fixed = numpy.zeros((self.size, self.size), dtype=bool)
    self._patterns()
    self.order = tuple(numpy.array(self._places()).T)
    self.masks = numpy.stack([self._withFormat(mask) for mask in range(8)])

  def set(self, row: int, column: int, dark: bool) -> None:
    self.dark[row, column] = dark
    self.fixed[row, column] = True

  def _patterns(self) -> None:
    last = self.size - 1
    for top, left in ((0, 0), (0, last - 6), (last - 6, 0)):
      for row in range(-1, 8):
        for column in range(-1, 8):
          if 0 <= top + row <= last and 0 <= left + column <= last:
            ring = max(abs(row - 3), abs(column - 3))
            self.set(top + row, left + column, ring in (0, 1, 3))
    for at in range(8, last - 7):
      self.set(6, at, at % 2 == 0)
      self.set(at, 6, at % 2 == 0)
    places = _alignment[self.version]
    for row in places:
      for column in places:
        if (row, column) in ((6, 6), (6, last - 6), (last - 6, 6)):
          continue
        for down in range(-2, 3):
          for along in range(-2, 3):
            self.set(row + down, column + along, max(abs(down), abs(along)) != 1)
    self.writeFormat(0)
    if self.version >= 7:
      code = self.version << 12 | _remainder(self.version, 0x1F25, 12)
      for bit in range(18):
        row, column = last - 10 + bit % 3, bit // 3
        self.set(row, column, bool(code >> bit & 1))
        self.set(column, row, bool(code >> bit & 1))

  def writeFormat(self, mask: int) -> None:
    """The error correction level (M is 00) and the mask, twice."""
    code = (mask << 10 | _remainder(mask, 0x537, 10)) ^ 0x5412 if mask else 0x5412
    last = self.size - 1
    first = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8), (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
    second = [(last - at, 8) for at in range(7)] + [(8, last - 7 + at) for at in range(8)]
    for bit, places in enumerate(zip(first, second)):
      for row, column in places:
        self.set(row, column, bool(code >> (14 - bit) & 1))
    self.set(last - 7, 8, True)

  def _places(self) -> list[tuple[int, int]]:
    """The free squares in the two-wide columns from the right, up and down in turn."""
    places, up, column = [], True, self.size - 1
    while column > 0:
      if column == 6:
        column -= 1
      for row in (range(self.size - 1, -1, -1) if up else range(self.size)):
        places += [(row, own) for own in (column, column - 1) if not self.fixed[row, own]]
      up = not up
      column -= 2
    return places

  def _withFormat(self, mask: int) -> numpy.ndarray:
    """The patterns with a mask's own format, and what the mask turns."""
    self.writeFormat(mask)
    return self.dark ^ (_masksOf(self.version)[mask] & ~self.fixed)

  def codes(self, words: list[int]) -> numpy.ndarray:
    """The words placed, under each of the eight masks."""
    bits = numpy.unpackbits(numpy.array(words, dtype=numpy.uint8)).astype(bool)
    data = numpy.zeros((self.size, self.size), dtype=bool)
    rows, columns = self.order
    data[rows[:len(bits)], columns[:len(bits)]] = bits
    return self.masks ^ data


_frame = functools.cache(_Frame)


@functools.cache
def _masksOf(version: int) -> numpy.ndarray:
  size = 17 + 4 * version
  r, c = numpy.indices((size, size))
  return numpy.stack([
    (r + c) % 2 == 0, r % 2 == 0, c % 3 == 0, (r + c) % 3 == 0, (r // 2 + c // 3) % 2 == 0, r * c % 2 + r * c % 3 == 0,
    (r * c % 2 + r * c % 3) % 2 == 0, ((r + c) % 2 + r * c % 3) % 2 == 0])


_finder = numpy.array([1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0], dtype=bool)


def _penalties(codes: numpy.ndarray) -> numpy.ndarray:
  """The standard's penalty of each code: long runs, squares of four, what looks like a finder pattern, and too much dark or light."""
  count, size, _ = codes.shape
  total = numpy.zeros(count, dtype=int)
  for lines in (codes, codes.transpose(0, 2, 1)):
    same = lines[:, :, 1:] == lines[:, :, :-1]
    five = same[:, :, :-3] & same[:, :, 1:-2] & same[:, :, 2:-1] & same[:, :, 3:]
    begins = five.copy()
    begins[:, :, 1:] &= ~same[:, :, :-4]
    total += five.sum(axis=(1, 2)) + 2 * begins.sum(axis=(1, 2))
    windows = numpy.lib.stride_tricks.sliding_window_view(lines, 11, axis=2)
    for pattern in (_finder, _finder[::-1]):
      total += 40 * (windows == pattern).all(axis=3).sum(axis=(1, 2))
  corner = codes[:, :-1, :-1]
  total += 3 * ((corner == codes[:, :-1, 1:]) & (corner == codes[:, 1:, :-1]) & (corner == codes[:, 1:, 1:])).sum(axis=(1, 2))
  darkShare = 100 * codes.sum(axis=(1, 2)) / size ** 2
  return total + 10 * (numpy.abs(darkShare - 50) // 5).astype(int)


def qrMatrix(text: str) -> list[list[bool]]:
  """The code of a text as rows of dark and light squares, without its quiet zone."""
  content = text.encode("utf-8")
  version = next((version for version, (_, groups) in _blocks.items()
                  if len(content) * 8 + 4 + (8 if version < 10 else 16) <= 8 * sum(count * size for count, size in groups)), None)
  if version is None:
    raise ValueError(f"{len(content)} bytes are more than a label's code holds (213)")
  codes = _frame(version).codes(_codewords(content, version))
  return codes[int(numpy.argmin(_penalties(codes)))].tolist()


def qrSVG(text: str, label: str) -> str:
  """The code as an inline SVG element that scales to the box it is put in."""
  matrix = qrMatrix(text)
  size = len(matrix) + 2 * quietZone
  runs = []
  for row, line in enumerate(matrix):
    edges = [column for column, (before, now) in enumerate(zip([False, *line], [*line, False])) if before != now]
    runs += [f"M{start + quietZone} {row + quietZone}h{end - start}v1h{start - end}z" for start, end in zip(edges[::2], edges[1::2])]
  return (f'<svg class="qr-code" role="img" aria-label="{html.escape(label)}" viewBox="0 0 {size} {size}" xmlns="http://www.w3.org/2000/svg" '
          f'shape-rendering="crispEdges"><path fill="#fff" d="M0 0h{size}v{size}H0z"/><path fill="#000" d="{"".join(runs)}"/></svg>')

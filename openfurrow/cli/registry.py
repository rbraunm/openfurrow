# SPDX-License-Identifier: Apache-2.0
"""The commands for protocols, the product catalog, and a trial's photographs and documents."""

from __future__ import annotations

import datetime
import json
from pathlib import Path

from openfurrow.identity import Actor
from openfurrow.schema.product import Product
from openfurrow.schema.protocol import Protocol
from openfurrow.schema.trialPackage import TrialMetadata
from openfurrow.schema.wordList import ListedField
from openfurrow.store.registry import productsAsJSON
from openfurrow.workspace import Workspace


def _with(parser, handler, *positional: tuple[str, str]):
  parser.add_argument("database")
  for name, said in positional:
    parser.add_argument(name, help=said)
  parser.set_defaults(handler=handler)
  return parser


def addRegistryCommands(sub) -> None:
  protocol = sub.add_parser("protocol", help="protocols: what trials that are to be compared have in common")
  commands = protocol.add_subparsers(dest="protocolCommand", required=True)
  _with(commands.add_parser("list", help="every protocol, its latest version and how many trials it has"), _protocolList)
  _with(commands.add_parser("show", help="print a protocol's latest version, or one of them, as JSON"), _protocolShow,
        ("protocolCode", "")).add_argument("--version", type=int)
  for name, handler, what in (("from-trial", _protocolFromTrial, ("trialCode", "the trial whose plan is kept")),
                              ("add", _protocolAdd, ("file", "a protocol's JSON file, as 'show' prints it"))):
    parser = _with(commands.add_parser(name, help="add a protocol, or the next version of one"), handler, what)
    if name == "from-trial":
      parser.add_argument("protocolCode")
    parser.add_argument("--note", default="", help="what this version is for")
  trial = _with(commands.add_parser("new-trial", help="make a trial from a protocol"), _protocolNewTrial, ("protocolCode", ""), ("trialCode", ""))
  trial.add_argument("--version", type=int, help="the version; the latest unless given")
  trial.add_argument("--season", required=True)
  trial.add_argument("--site", required=True)
  trial.add_argument("--year", type=int)
  trial.add_argument("--title", help="the protocol's title unless given")
  trial.add_argument("--place", help="the place the trial goes in")
  trial.add_argument("--seed", type=int, help="the seed its layout is drawn from; a random one unless given")
  _with(commands.add_parser("differences", help="where a trial's plan is not its protocol's any more"), _protocolDifferences, ("trialCode", ""))

  product = sub.add_parser("product", help="the product catalog")
  commands = product.add_subparsers(dest="productCommand", required=True)
  _with(commands.add_parser("list", help="every product, its registration and active substances"), _productList)
  _with(commands.add_parser("export", help="write the catalog to a JSON file"), _productExport, ("file", ""))
  _with(commands.add_parser("import", help="add or change the products of a JSON file 'export' wrote"), _productImport, ("file", ""))
  _with(commands.add_parser("delete", help="take a product out of the catalog"), _productDelete, ("name", ""))
  _with(commands.add_parser("check", help="hold a trial's planned rates against the catalog's labels"), _productCheck, ("trialCode", ""))

  words = sub.add_parser("words", help="the words a field of the trial record may hold, where an institution says what they are")
  commands = words.add_subparsers(dest="wordsCommand", required=True)
  _with(commands.add_parser("list", help="every field that has a list, with its words"), _wordsList)
  _with(commands.add_parser("set", help="make a file's lines the words a field may hold"), _wordsSet,
        ("field", "such as trial.crop"), ("file", "a text file, one word to a line"))
  _with(commands.add_parser("remove", help="let a field hold again whatever anybody types"), _wordsRemove,
        ("field", "such as trial.crop"))
  commands.add_parser("fields", help="the fields a list may be made for").set_defaults(handler=_wordsFields)

  attachment = sub.add_parser("attachment", help="photographs and documents kept with a trial")
  commands = attachment.add_subparsers(dest="attachmentCommand", required=True)
  _with(commands.add_parser("list", help="a trial's attachments"), _attachmentList, ("trialCode", ""))
  add = _with(commands.add_parser("add", help="keep a file with a trial"), _attachmentAdd, ("trialCode", ""), ("file", ""))
  add.add_argument("--caption", default="")
  add.add_argument("--taken-on", dest="takenOn", type=datetime.date.fromisoformat, help="the day, YYYY-MM-DD")
  add.add_argument("--plot", type=int)
  add.add_argument("--assessment")
  save = _with(commands.add_parser("download", help="write an attachment's bytes to a file"), _attachmentDownload, ("trialCode", ""))
  save.add_argument("attachmentID", type=int)
  save.add_argument("output")
  remove = _with(commands.add_parser("remove", help="take an attachment out"), _attachmentRemove, ("trialCode", ""))
  remove.add_argument("attachmentID", type=int)
  remove.add_argument("reason")


def _wordsList(args) -> int:
  held = _operator(args).wordLists()
  for field, words in held.items():
    print(f"{field.value}	{len(words)}	{', '.join(words)}")
  if not held:
    print("(no lists; every field holds whatever anybody types)")
  return 0


def _wordsSet(args) -> int:
  words = [line.strip() for line in Path(args.file).read_text(encoding="utf-8").splitlines() if line.strip()]
  print(f"{args.field}: {_operator(args).setWordList(args.field, words)} words")
  return 0


def _wordsRemove(args) -> int:
  _operator(args).removeWordList(args.field)
  print(f"{args.field} holds again whatever anybody types")
  return 0


def _wordsFields(args) -> int:
  for field in ListedField:
    print(field.value)
  return 0


def _operator(args) -> Workspace:
  return Workspace.open(args.database, Actor.operator("cli"))


def _protocolList(args) -> int:
  found = _operator(args).protocols()
  for one in found:
    print(f"{one.protocolCode}\tversion {one.latestVersion}\t{one.trialCount} trials\t{one.crop}\t{one.title}")
  if not found:
    print("(no protocols)")
  return 0


def _protocolShow(args) -> int:
  versions = {one.version: one for one in _operator(args).protocolVersions(args.protocolCode)}
  chosen = args.version or max(versions)
  if chosen not in versions:
    print(f"error: protocol '{args.protocolCode}' has no version {chosen}")
    return 1
  print(versions[chosen].protocol.model_dump_json(indent=2))
  return 0


def _added(held) -> int:
  print(f"Added protocol '{held.protocol.protocolCode}' version {held.version}")
  return 0


def _protocolFromTrial(args) -> int:
  return _added(_operator(args).protocolFromTrial(args.trialCode, args.protocolCode, args.note))


def _protocolAdd(args) -> int:
  return _added(_operator(args).addProtocol(Protocol.model_validate_json(Path(args.file).read_bytes()), args.note))


def _protocolNewTrial(args) -> int:
  workspace = _operator(args)
  version = args.version or workspace.protocolVersions(args.protocolCode)[0].version
  held = workspace.protocolVersion(args.protocolCode, version).protocol
  package = workspace.addTrialFromProtocol(args.protocolCode, version, TrialMetadata(
    trialCode=args.trialCode, title=args.title or held.title, crop=held.crop, objective=held.objective, season=args.season, site=args.site,
    year=args.year), args.place, args.seed)
  print(f"Added trial '{args.trialCode}' from protocol '{args.protocolCode}' version {version}, seed {package.design.randomizationSeed}")
  return 0


def _protocolDifferences(args) -> int:
  found = _operator(args).protocolDifferences(args.trialCode)
  print("(the trial names no protocol this store has)" if found is None else "\n".join(found) or "(none)")
  return 0


def _productList(args) -> int:
  found = _operator(args).products()
  for one in found:
    print(f"{one.name}\t{one.registrationNumber or '-'}\t{', '.join(substance.name for substance in one.activeSubstances) or '-'}")
  if not found:
    print("(no products)")
  return 0


def _productExport(args) -> int:
  Path(args.file).write_text(productsAsJSON(_operator(args).products()), encoding="utf-8", newline="\n")
  print(f"Wrote {args.file}")
  return 0


def _productImport(args) -> int:
  workspace = _operator(args)
  held = {product.name.casefold() for product in workspace.products()}
  products = [Product.model_validate(entry) for entry in json.loads(Path(args.file).read_text(encoding="utf-8"))]
  for product in products:
    workspace.saveProduct(product, product.name if product.name.casefold() in held else None)
  print(f"Saved {len(products)} products")
  return 0


def _productDelete(args) -> int:
  _operator(args).deleteProduct(args.name)
  print(f"Deleted '{args.name}' from the catalog")
  return 0


def _productCheck(args) -> int:
  found = _operator(args).labelFindings(args.trialCode)
  print("\n".join(found) or "(no planned rate is above a label in the catalog)")
  return 1 if found else 0


def _attachmentList(args) -> int:
  found = _operator(args).attachments(args.trialCode)
  for one in found:
    print(f"{one.attachmentID}\t{one.fileName}\t{one.sizeBytes} bytes\t{one.sha256}\t{one.caption}")
  if not found:
    print("(no attachments)")
  return 0


def _attachmentAdd(args) -> int:
  path = Path(args.file)
  added = _operator(args).addAttachment(args.trialCode, path.name, path.read_bytes(), args.caption, args.takenOn, args.plot, args.assessment)
  print(f"Kept '{added.fileName}' as attachment {added.attachmentID}, SHA-256 {added.sha256}")
  return 0


def _attachmentDownload(args) -> int:
  _, content = _operator(args).attachment(args.trialCode, args.attachmentID)
  Path(args.output).write_bytes(content)
  print(f"Wrote {args.output}")
  return 0


def _attachmentRemove(args) -> int:
  _operator(args).removeAttachment(args.trialCode, args.attachmentID, args.reason)
  print(f"Removed attachment {args.attachmentID}")
  return 0
